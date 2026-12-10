"""Command line entry point: ``heatzie run|collect|probe|check-profiles|ui``."""

from __future__ import annotations

import argparse
import contextlib
import logging
import os
import signal
import subprocess
import sys
from pathlib import Path

from heatzie import version
from heatzie.config import ConfigError, Settings
from heatzie.profiles.model import ProfileError, load_profiles

UI_APP = Path(__file__).parent / "ui" / "app.py"


def log_level(text: str | None) -> int:
    """HEATZIE_LOG_LEVEL as a logging level: debug, info (the default), warning or error."""
    level = logging.getLevelName((text or "info").strip().upper())
    return level if isinstance(level, int) else logging.INFO


def _streamlit_cmd(port: int) -> list[str]:
    return [
        sys.executable,
        "-m",
        "heatzie.ui.serve",  # streamlit, minus the public IP lookup
        "run",
        str(UI_APP),
        "--server.port",
        str(port),
        "--server.headless",
        "true",
        "--browser.gatherUsageStats",
        "false",
    ]


def cmd_check_profiles(settings: Settings, _args: argparse.Namespace) -> int:
    profile = load_profiles(settings.profiles, settings.profile_dir)
    unverified = sum(not r.verified for r in profile.registers)
    print(f"OK: {' + '.join(profile.profile_ids)} -> {len(profile.registers)} registers ({unverified} unverified)")
    return 0


def cmd_probe(settings: Settings, _args: argparse.Namespace) -> int:
    from heatzie.collector.probe import probe
    from heatzie.collector.service import make_driver

    profile = load_profiles(settings.profiles, settings.profile_dir)
    driver = make_driver(settings, profile)
    driver.connect()
    try:
        rows = probe(driver, profile)
    finally:
        driver.close()
    for r in rows:
        value = "" if r.value is None else f"{r.value:g} {r.unit}".strip()
        print(f"{r.status:<10} {r.function:<8} {r.address:>5}  {r.id:<32} {value:<14} {r.raw or ''} {r.error or ''}")
    found = sum(r.status == "found" for r in rows)
    print(f"\n{found} of {len(rows)} registers answered (source: {driver.name})")
    return 0


def cmd_collect(settings: Settings, _args: argparse.Namespace) -> int:
    from heatzie.collector.service import build

    collector = build(settings)  # without a source it waits for the settings page
    signal.signal(signal.SIGTERM, lambda *_: collector.stop())
    try:
        collector.run()
    except KeyboardInterrupt:
        collector.stop()
    return 0


def cmd_simulate_history(settings: Settings, args: argparse.Namespace) -> int:
    from heatzie.collector.service import backfill_simulation

    if settings.db_path.exists() and not args.force:
        print(
            f"heatzie: {settings.db_path} already exists; use --force to add simulated history to it", file=sys.stderr
        )
        return 2
    polls = backfill_simulation(settings, args.days)
    print(f"Wrote {polls} simulated polls ({args.days:g} days) to {settings.db_path}")
    return 0


def cmd_compare_export(settings: Settings, args: argparse.Namespace) -> int:
    from heatzie.profiles.export import ExportError, compare, override_yaml, parse_export, write_override

    try:
        rows = parse_export(Path(args.file).read_bytes())
    except (OSError, ExportError) as exc:
        print(f"heatzie: {exc}", file=sys.stderr)
        return 2
    profile = load_profiles(settings.profiles, settings.profile_dir, include_user=False)
    comparisons = compare(profile, rows)
    for comp in sorted(comparisons, key=lambda x: (x.status, x.register.id)):
        change = ", ".join(f"{k}={v}" for k, v in comp.changes.items())
        print(f"{comp.status:<18} {comp.register.id:<32} {change:<28} {'; '.join(comp.reasons)}")
    proposed = [x for x in comparisons if x.proposed]
    print(f"\n{len(rows)} registers in export; {len(proposed)} of {len(comparisons)} profile registers can be applied.")
    if args.write:
        target = settings.profile_dir / "user" / "register_export.yaml"
        write_override(target, override_yaml(proposed), settings.profiles, settings.profile_dir)
        print(f"Wrote {target}")
    return 0


def cmd_ui(_settings: Settings, args: argparse.Namespace) -> int:
    return subprocess.call(_streamlit_cmd(args.port))


def cmd_run(settings: Settings, args: argparse.Namespace) -> int:
    """Collector in a child process, Streamlit in the foreground; stop both together."""
    load_profiles(settings.profiles, settings.profile_dir)  # fail fast on a broken profile
    if settings.simulate and settings.sim_history_days > 0 and not settings.db_path.exists():
        # Demo mode: start with graphs already filled (only into a new, empty database).
        from heatzie.collector.service import backfill_simulation

        print(f"heatzie: filling {settings.sim_history_days:g} days of simulated history...", flush=True)
        backfill_simulation(settings, settings.sim_history_days)
    collector = subprocess.Popen([sys.executable, "-m", "heatzie", "collect"])
    ui = subprocess.Popen(_streamlit_cmd(args.port))

    stopping: set[int] = set()  # children we sent SIGTERM; each gets it once

    def shutdown(*_: object) -> None:
        # A second SIGTERM while Streamlit is already shutting down kills it outright (exit -15), so never repeat it.
        for proc in (ui, collector):
            if proc.pid not in stopping and proc.poll() is None:
                stopping.add(proc.pid)
                proc.terminate()

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    try:
        while ui.poll() is None and collector.poll() is None:
            with contextlib.suppress(subprocess.TimeoutExpired):
                ui.wait(timeout=1)
    finally:
        shutdown()
        for proc in (ui, collector):
            proc.wait(timeout=10)
    stopped = {name for name, proc in (("collector", collector), ("ui", ui)) if proc.pid in stopping}
    return exit_code({"collector": collector.returncode, "ui": ui.returncode}, stopped)


def exit_code(returncodes: dict[str, int | None], stopped: set[str] | frozenset[str] = frozenset()) -> int:
    """The first non-zero child exit code, after reporting every child that did not exit cleanly.

    A negative code means the child was killed by that signal number. A child in ``stopped`` was sent SIGTERM by
    us, so ending on that signal is a clean stop, not a failure."""
    returncodes = {
        name: 0 if name in stopped and code == -signal.SIGTERM else code for name, code in returncodes.items()
    }
    for name, code in returncodes.items():
        if code:
            print(f"heatzie: {name} exited with code {code}", file=sys.stderr, flush=True)
    return next((code for code in returncodes.values() if code), 0)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="heatzie", description="Local heat pump dashboard")
    parser.add_argument("-v", "--verbose", action="store_true")
    parser.add_argument("--version", action="version", version=f"%(prog)s {version()}")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check-profiles", help="validate the selected profiles").set_defaults(fn=cmd_check_profiles)
    sub.add_parser("probe", help="read every profile register once and print the result").set_defaults(fn=cmd_probe)
    sub.add_parser("collect", help="run the collector loop").set_defaults(fn=cmd_collect)
    p = sub.add_parser("compare-export", help="compare the pump's USB register export with the profiles")
    p.add_argument("file")
    p.add_argument("--write", action="store_true", help="write profiles/user/register_export.yaml")
    p.set_defaults(fn=cmd_compare_export)
    p = sub.add_parser("simulate-history", help="fill an empty database with simulated history (for trying the UI)")
    p.add_argument("--days", type=float, default=7)
    p.add_argument("--force", action="store_true", help="also write into an existing database")
    p.set_defaults(fn=cmd_simulate_history)
    for name, fn, text in (("ui", cmd_ui, "run only the Streamlit UI"), ("run", cmd_run, "run collector and UI")):
        p = sub.add_parser(name, help=text)
        p.add_argument("--port", type=int, default=8501)
        p.set_defaults(fn=fn)
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else log_level(os.environ.get("HEATZIE_LOG_LEVEL")),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    for noisy in ("pymodbus", "paho"):  # their own chatter; HeatZIE logs what matters
        logging.getLogger(noisy).setLevel(logging.WARNING)
    try:
        return args.fn(Settings.from_env(), args)
    except (ConfigError, ProfileError) as exc:
        print(f"heatzie: {exc}", file=sys.stderr)
        return 2
