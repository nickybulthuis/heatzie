"""HeatZIE: a local dashboard that shows what your heat pump is doing."""

from __future__ import annotations

import os
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _dist_version


def version() -> str:
    """The running version.

    Release images get it from the git tag at build time (HEATZIE_VERSION, e.g.
    "1.2.3", or "edge" for builds of main). Otherwise the installed package
    version, which a release build also sets from the tag."""
    built = (os.environ.get("HEATZIE_VERSION") or "").strip()
    if built and built != "dev":
        revision = (os.environ.get("HEATZIE_REVISION") or "").strip()[:7]
        return f"{built} ({revision})" if revision and not built[:1].isdigit() else built
    try:
        return _dist_version("heatzie")
    except PackageNotFoundError:
        return "dev"


__version__ = version()


def main() -> None:
    from heatzie.cli import main as cli_main

    raise SystemExit(cli_main())
