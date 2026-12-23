# Data Job Hunter

A public-employer vacancy monitor with immediate ntfy notifications, a rolling 48-hour publication window and a ranked employer watchlist. Runtime state and messaging credentials are encrypted or stored as repository secrets.

## Run locally

Python 3.11+.

```bash
pip install -r requirements.txt
PYTHONPATH=src python -m job_hunter --force --rank 3 --rank 4
PYTHONPATH=src python -m unittest discover -s tests -v
```

The `--send` flag enables delivery to `NTFY_TOPIC`. A run without this flag records observations without sending anything. All sources write their individual status, elapsed time and coverage evidence, including zero-vacancy successful checks. State lives in `state/hunter.sqlite3`.

## Cloud runner

GitHub Actions runs on standard public-repository Linux runners, scheduled every five minutes. Run durations and any scheduling delays are observed independently of source publication dates. The scheduler selects due employers by overdue duration, limiting each pass to 30. The current cadence targets vary by employer; the open coverage audit identifies gaps.

The encrypted SQLite snapshot is uploaded to the `hunter-state` release after each run. Three generations are retained. The encryption key and ntfy topic are repository secrets. Do not commit credentials, private user settings or plaintext state.

## Development status

The initial version reuses proven public board adapters from the existing scraper and replaces its high-salary screening exception and daily email batch. The active pool, source audit and recruiter watch remain under expansion. Review [the research and implementation plan](docs/research.md) for measured coverage and unresolved sources.
