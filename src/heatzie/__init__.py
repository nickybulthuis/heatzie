"""HeatZIE: a local dashboard that shows what your heat pump is doing."""

__version__ = "0.1.0"


def main() -> None:
    from heatzie.cli import main as cli_main

    raise SystemExit(cli_main())
