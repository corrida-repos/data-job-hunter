# Data Job Hunter

A public-employer vacancy monitor that reports newly discovered qualifying roles once through ntfy and uses a ranked 200-employer watchlist. Runtime state and messaging credentials are encrypted or stored as repository secrets.

## Run locally

Python 3.11+.

```bash
pip install -r requirements.txt
PYTHONPATH=src python -m job_hunter --force --rank 3 --rank 4
PYTHONPATH=src python -m unittest discover -s tests -v
PYTHONPATH=src python -m job_hunter.coverage
```

A qualifying vacancy can be picked when its identity is first discovered, including when its publication date is unverified. Known closed vacancies and vacancies verifiably published more than 48 hours ago are excluded. Alerts label first discovery separately from publication. Existing vacancy history is the baseline, so the policy does not backfill previously observed records. The scanner reconciles the current run's observations before sending its picks.

The `--send` flag enables delivery to `NTFY_TOPIC`. A run without this flag records observations without sending anything. All sources write their individual status, elapsed time and coverage evidence, including zero-vacancy successful checks. State lives in `state/hunter.sqlite3`. To enable the limited browser renderer, install Playwright and use a local Chrome/Chromium executable.

### Test notification in GitHub Actions

Open the Job hunter workflow and choose Run workflow with `test_notification=true`, or run `gh workflow run hunter.yml -f test_notification=true`. The dedicated job uses the configured secret, sends one labeled test notification and skips scanning and state changes. A successful result confirms ntfy accepted the message. Confirm receipt on the subscribed phone separately.

### Test notification locally

Set `NTFY_TOPIC` in the local terminal, then publish one test alert:

```powershell
$env:NTFY_TOPIC='your-private-topic'
$env:PYTHONPATH='src'
python -m job_hunter --test-notification
```

The command prints a JSON status and message ID. It does not create or modify a vacancy.

## Cloud runner

GitHub Actions runs on standard public-repository Linux runners, requesting a ten-minute schedule. Trigger on demand from the Actions page. An updated inbox file or recovery heartbeat also triggers execution. The scheduler scans every due source with 32 workers. Fast priority boards have a five-minute configured target, other priority boards 15 minutes, and remaining primary sources hourly. Cloud hourly sources become due after 50 minutes to allow scheduler headroom. Blocked sources retain at least a 60-minute backoff. GitHub may delay scheduled runs, and actual intervals are measured separately.

The encrypted SQLite snapshot is uploaded to the `hunter-state` release after each run. Three generations are retained. The encryption key, notification topic and personal location preferences are repository secrets. Do not commit credentials, private user settings or plaintext state.

## Live status and maintenance

- [Latest source coverage report](https://github.com/corrida-repos/data-job-hunter/releases/download/hunter-state/coverage.md)
- [Workflow runs](https://github.com/corrida-repos/data-job-hunter/actions/workflows/hunter.yml)
- [Pilot outcomes](docs/pilot-results.md)
- [Research and implementation plan](docs/research.md)

The watchlist is ranked independently from source coverage. `config/employers.json` holds active employers and review dates; `config/excluded.json` preserves exclusions, `config/shortlist.json` stores replacements, and `config/changes.json` logs decisions. The weekly research automation checks source health and author affiliation and conducts wider market ranking review monthly. An evidence-based maintenance decision can also be applied locally with `python -m job_hunter.maintenance --event path.json`.

Verified hiring announcements can be entered via the [reviewed inbox](inbox/README.md) using the same assessment and durable outbox. Automated personal LinkedIn feed access remains unresolved. Source-specific failures and missing evidence are visible in the coverage report.
