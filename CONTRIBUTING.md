# Contributing

## Development setup

Python 3.14 is required (same as current Home Assistant).

```bash
python3.14 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements_test.txt
pre-commit install
```

Home Assistant does not run on native Windows (it needs `fcntl`). On Windows,
run only the protocol tests natively with
`pytest tests/protocol -p no:homeassistant`, and run the
Home Assistant tests in WSL, a dev container or CI.

## Checks

```bash
ruff check . && ruff format --check .
python script/typecheck.py   # mypy strict, two passes (see the script)
pytest --cov
coverage report --include="custom_components/iec104/iec104proto/*" --fail-under=85
```

## Local Home Assistant

`dev/docker-compose.yml` starts Home Assistant with the integration
mounted from the working tree (UI on port 8123, IEC 104 on port 2404) and
test entities from `dev/config/configuration.yaml`. Example data points are
in `dev/config/iec104/datapoints.yaml`; import them in the options flow
(path `iec104/datapoints.yaml`). Restart the container after code changes:

```bash
docker compose -f dev/docker-compose.yml up -d
docker restart ha-iec104-dev
```

## Workflow

- Branch from `main` using `feat/…`, `fix/…`, `docs/…` or `chore/…`.
- Use [Conventional Commits](https://www.conventionalcommits.org/) for
  commit messages and PR titles.
- Open a pull request to `main`. CI must pass, and a maintainer merges.
  `main` is never force-pushed.
- Add an entry to `CHANGELOG.md` under *Unreleased*.
- Versions follow [SemVer](https://semver.org/). The version in
  `manifest.json` is bumped in the release PR.

## Architecture rules

- `custom_components/iec104/iec104proto/` is independent of Home Assistant.
  It must not import `homeassistant`, `probatio` or the parent package.
  `tests/protocol/test_isolation.py` enforces this.
- No blocking I/O in the event loop. Everything is asyncio.
- Decoders must never raise anything other than the protocol's own error
  types on malformed input.
- Do not copy code from GPL-licensed implementations (for example lib60870
  or `c104`). See `docs/DECISIONS.md`, ADR-001.
- Protocol details that are not verified against the standard are marked
  `# VERIFY:` with a short description, and listed in `docs/DECISIONS.md`.
- Code, comments and commits are in English.
