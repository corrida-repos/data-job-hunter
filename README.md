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

A currently observed vacancy can qualify for its first ntfy alert if it passes screening and its identity has no recorded ntfy acknowledgement. Previous sightings alone do not rule it out. Closed and future-dated vacancies, and vacancies verifiably published more than 48 hours ago, are excluded. Unverified publication dates can qualify, with first discovery shown separately. The scanner reconciles the current run's observations before sending its picks.

Vacancy alerts show the role and employer, source, first discovery time, publication date, assessment, location, and Portugal base pay, followed by the source link. Date, location, and pay use a short status when evidence is unavailable.

Company logo assets are stored in [assets/company-logos](assets/company-logos). ntfy shows the logo as an image in the web feed and can use it as an icon on supported clients. The iPhone system banner can retain the ntfy icon.

The pay screen excludes an explicit Portugal annual salary below €50,000 when the entire stated range falls below that amount. Missing salary and ranges that reach €50,000 can qualify. Staff and Principal titles can qualify under the same vacancy criteria. Adjacent roles such as Cloud or Solution Architect need evidence of hands-on data delivery.

The tool screen excludes vacancies that clearly require or center on at least two unfamiliar tool families. These include Databricks, Snowflake, Kafka, dbt, Google Cloud, Azure, Kubernetes, Ansible, Docker, Prometheus, and Informatica PowerCenter. Services in the same cloud family and aliases such as Kubernetes and K8s count once. Optional mentions and a choice between tools do not count as simultaneous requirements.

Required French, German, or Dutch proficiency excludes a vacancy. The screen also recognizes French speaker and French-speaking labels in role titles and requirements. Optional French and roles that accept English or Portuguese as an alternative can qualify.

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

Employer ranking prioritizes evidence of work-life balance and remote data hiring open to people based in Portugal. Source coverage is tracked separately. `config/employers.json` holds active employers and review dates, `config/excluded.json` preserves exclusions, `config/shortlist.json` stores replacements, and `config/changes.json` logs decisions. The weekly research automation checks source health and author affiliation and reviews employer rankings monthly. Apply a dated maintenance decision locally with `python -m job_hunter.maintenance --event path.json`.

Verified hiring announcements can be entered via the [reviewed inbox](inbox/README.md) using the same assessment and durable outbox. Automated personal LinkedIn feed access remains unresolved. Source-specific failures and missing evidence are visible in the coverage report.
