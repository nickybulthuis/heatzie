# Contributing to HeatZIE

Thanks for helping! HeatZIE supports one setup: a **NIBE SMO S40 with an S2060
heat pump** (see [Supported hardware](README.md#supported-hardware)). The most
valuable contributions are **corrections to the SMO S40 / S2060 profiles** from
people who checked them on a real installation. Code, bug reports and ideas for
that setup are welcome too. Profiles or features for other heat pumps are out of
scope and will not be merged.

## Development setup

HeatZIE uses [uv](https://docs.astral.sh/uv/) and Python 3.12+.

```bash
git clone https://github.com/nickybulthuis/heatzie.git
cd heatzie
uv sync
uv run pre-commit install
```

Run the app against the built-in simulator, no heat pump needed:

```bash
uv run heatzie simulate-history --days 14   # optional: fill the database with history
HEATZIE_SIMULATE=true uv run heatzie run     # http://localhost:8501
```

Checks (the same ones CI runs):

```bash
uv run ruff check src tests
uv run ruff format src tests
uv run pytest
uv run heatzie check-profiles
```

`pre-commit` runs ruff, the profile validation and a few file checks on every
commit. Run everything at once with `uv run pre-commit run --all-files`.

## Fixing a profile

The profiles are `profiles/nibe/smo_s40.yaml` and `profiles/nibe/s2060_6.yaml`;
[`docs/profile-template.yaml`](docs/profile-template.yaml) documents every
field.

- **Never invent a register address.** Take it from the manufacturer's Modbus
  documentation or from the pump's own register export, and say where it came
  from in `source`.
- Keep `verified: false` until the register was read on a real installation and
  the value made sense. When you verified registers, mention the pump,
  accessories and firmware version in the pull request.
- Registers differ per firmware and accessories, even on the same SMO S40 /
  S2060 combination. If a register only holds for one firmware version, say so
  in its `note`.
- The UI asks for **roles**, not addresses. Reuse a role from
  `src/heatzie/profiles/roles.py` where possible; a new role needs a Dutch label
  there and usually a place in the UI.
- HeatZIE is read-only towards the heat pump. Pull requests that write to a
  pump need a discussion in an issue first.

For your own installation you don't need a pull request: put overrides in
`profiles/user/` (see its README), or use the register export import on the
Registers page.

## Code

- UI texts are Dutch; code, comments, docs and commit messages are English.
- Keep the collector and the UI separate: the collector writes to SQLite, the
  Streamlit UI only reads (and asks the collector for actions through the
  `meta` table).
- Add tests for analysis and profile logic; UI pages have smoke tests in
  `tests/test_ui_pages.py`.
- Small, focused pull requests are easiest to review.

## Reporting bugs

Use the issue templates. Include the HeatZIE version, how you run it (Docker or
uv), your profile combination and, if relevant, the output of
`heatzie probe`. **Remove IP addresses and anything else private** before
posting logs.

## Releases (maintainers)

1. Update `CHANGELOG.md` and merge to `main`.
2. On GitHub: **Releases → Draft a new release → Choose a tag**, type a new tag
   `vX.Y.Z` (semantic versioning, e.g. `v0.2.0`) on `main`, and publish.
3. The *Release* workflow builds the Docker image for amd64 and arm64 and pushes
   `ghcr.io/nickybulthuis/heatzie:X.Y.Z`, `X.Y` and `latest`, and attaches the
   wheel and sdist to the release. The app shows the version from the tag.

A tag that is not `vX.Y.Z` fails the workflow. A release marked as a
pre-release (e.g. `v0.2.0-rc.1`) gets only its own version tag, not `latest`.
Every push to `main` publishes `edge`.
