"""Start Streamlit without looking up the machine's public IP address.

Streamlit asks an external service for the public IP when it runs headless,
only to print an "External URL" line. HeatZIE is a local app: that request is
unnecessary and would put the user's public IP in logs that people share in
issues. Usage: ``python -m heatzie.ui.serve run <app.py> [streamlit options]``.
"""

from __future__ import annotations

import sys

from streamlit import net_util
from streamlit.web import cli


def main() -> None:
    net_util.get_external_ip = lambda: None
    sys.argv = ["streamlit", *sys.argv[1:]]
    cli.main()


if __name__ == "__main__":
    main()
