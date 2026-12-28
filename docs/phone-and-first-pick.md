# First alert setup and first-pick procedure

## 1. Subscribe on your phone

1. Install ntfy for Android or iOS.
2. Add a topic subscription on `ntfy.sh`.
3. Enter the exact private topic stored in the GitHub secret `NTFY_TOPIC`.
4. Use the topic name only in ntfy and this private repository configuration. Do not publish it in issues, screenshots or source files.
5. On iPhone, enable Allow Notifications and Banners in Settings → Notifications → ntfy. On Android, enable notifications and check battery optimization if alerts are delayed.

The ntfy topic is already configured in the GitHub Actions runner as a repository secret. No topic value is stored in this repository.

### iPhone Home Screen web app

If alerts appear inside the native ntfy app but iOS does not show banners, use the Home Screen web app. It can receive notifications from the existing vacancy topic through Safari Web Push.

1. Open [ntfy.sh/app](https://ntfy.sh/app) in Safari. Use Share → Add to Home Screen. Leave Open as Web App enabled if shown.
2. Open ntfy from the new Home Screen icon. Subscribe to the existing vacancy topic with the same private value used by the native app and GitHub Actions. Allow notifications when prompted.
3. Return to the Home Screen and run the test below. A banner from the web app confirms the phone can display notifications from that topic.

Open the web app periodically. ntfy pauses background notifications after a week without opening it. [ntfy web app guide](https://docs.ntfy.sh/subscribe/web/)

## 2. Trigger a test alert

The safest end-to-end cloud test is a workflow dispatch:

```powershell
gh workflow run hunter.yml --repo corrida-repos/data-job-hunter -f test_notification=true
```

Add `-f test_logo_employer=data-canonical` to attach the repository logo for that employer to the test.

Wait for the run to finish:

```powershell
gh run list --repo corrida-repos/data-job-hunter --workflow hunter.yml --limit 1
```

This dedicated test sends one labeled alert without scanning or changing vacancy state. To test phone delivery locally, configure `NTFY_TOPIC` locally and run:

```powershell
$env:NTFY_TOPIC='your-private-topic'
$env:PYTHONPATH='src'
python -m job_hunter --test-notification
```

Look for `Data Job Hunter test` both in the ntfy subscription’s message list and as a phone notification. A successful Actions run confirms that ntfy accepted the publish. If the test appears in the list without a banner, review notification permissions, muted alerts, and Focus. If it is absent from the list, compare the server and topic privately with the values used to configure the workflow. The test does not create a vacancy.

## 3. Verify the GitHub secrets

```powershell
gh secret list --repo corrida-repos/data-job-hunter
```

The required secrets are:

- `NTFY_TOPIC`: private ntfy subscription topic.
- `HUNTER_STATE_KEY`: Fernet key used for encrypted runtime state.
- `HUNTER_ALLOWED_RESIDENCE`: additional confirmed Portugal-compatible residence locations, if any.

Do not print or copy secret values into chat, documentation or source files.

## 4. Start the priority watch

The active watchlist already contains 200 employers. The first pass should cover ranks 1–40:

```powershell
$env:PYTHONPATH='src'
python -m job_hunter --force --rank 1 --rank 2 --rank 3 --rank 4 --rank 5 --rank 6 --rank 7 --rank 8 --rank 9 --rank 10
```

This is a local observation run and does not send unless `--send` is added. First run without `--send` to verify source behavior.

The GitHub workflow requests a ten-minute schedule and scans every due source. Normal cloud delivery uses `--send` automatically for scheduled and ordinary dispatched runs. Actual intervals depend on GitHub runner availability.

## 5. Approve a reviewed LinkedIn hiring post

LinkedIn personal timelines require reviewed or authorized evidence. Do not attempt to scrape LinkedIn without approval.

Add one JSON file under `inbox/` using the format documented in `inbox/README.md`. The file must identify:

- the employer in `company_id`;
- a direct public post URL;
- the verified watched author and LinkedIn profile;
- the exact role;
- verified publication evidence when available.

The inbox run reconciles the post against official listing identity, such as a requisition ID or canonical application link, and deduplicates confirmed vacancies.

## 6. Validate the first real pick

The ntfy app shows the send time and notification title. The body shows the role and employer, source, first discovery time, publication date, assessment, location, and Portugal base pay, in that order. The link comes last. Publication date reads `unverified` when unknown. Location and pay read `unconfirmed` when unavailable.

For an official listing, confirm that the URL is the employer or official ATS board, not an aggregator. For a social post, keep the original post link and reconcile it to the official listing when available.

## 7. Confirm deduplication

Observe the same vacancy through:

1. a recruiter or hiring-manager post;
2. the employer listing or ATS.

The system should preserve both source links while sending one vacancy identity and one alert. Repeat observations must not send another pending alert.

## 8. Monitor coverage

Generate the coverage report locally:

```powershell
$env:PYTHONPATH='src'
python -m job_hunter.coverage --output state/coverage.md
```

Interpret the results separately:

- **Covered**: at least two successful recent checks for one source.
- **Untracked, with a path to coverage**: the employer remains ranked, but the official board or recruiter channel needs follow-up.
- **No viable coverage**: replacement requires documented evidence across official listings, LinkedIn Jobs, people timelines and credible third-party fallback.

LinkedIn personal timelines remain unresolved until a permitted feed, approved API access or reviewed manual ingestion is available.
