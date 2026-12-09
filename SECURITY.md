# Security

HeatZIE is meant to run **on your own local network**.

- The web UI has **no login**. Do not expose port 8501 to the internet; use a
  VPN or a reverse proxy with authentication if you need remote access.
- Modbus TCP has no authentication or encryption either. Restrict Modbus access
  on the controller to the IP address of the machine that runs HeatZIE (NIBE:
  menu 7.5.9) and keep the heat pump off the internet.
- HeatZIE only reads from the heat pump. It never writes registers.
- Keep `.env` (your heat pump's address) out of git; it is in `.gitignore`.

## Reporting a vulnerability

Please do not open a public issue for security problems. Use GitHub's
[private vulnerability reporting](https://github.com/nickybulthuis/heatzie/security/advisories/new)
instead. You can expect a first reply within a week.
