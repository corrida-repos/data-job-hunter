# Data Job Hunter repair brief for GitHub Copilot

Audit date 2026-12-26 UTC · [Reviewed revision](https://github.com/corrida-repos/data-job-hunter/tree/15b9acd7a4a14e5d5a39ff23adafb623ec5ff3b8)

## Assignment

For an owner-reported bug, follow the [reported-error procedure in the development roadmap](development-roadmap.md#responding-to-reported-errors). Check whether the root cause affects other employers or ATS feeds and add a regression for a second layout or source when it does.

Owner update: **up to 60 minutes from publication to retrieval is acceptable.** Earlier retrieval is fine. Prefer broad hourly coverage over repeated five-minute polling of a few boards. Keep the 48-hour eligibility window for catch-up and alert immediately on confirmed detection. Do not hold results for an hour. Measure retrieval separately from delivery. This is a target for observable public vacancies, not a guarantee for blocked, delayed-index or undated sources. Work through the numbered tasks in order, one reviewable change at a time. Recheck current code before editing. For each task add a failing offline regression test, fix it, run the suite, and report test names and residual limitations. File names below refer to `src/job_hunter/` unless a repository path is given. Use function names if line numbers move.

Keep the existing 200-employer watchlist, screening rules, 48-hour window, encrypted snapshots, and single screened ntfy outbox. Preserve exclusions and per-host access controls. No paid services, account automation, access-control bypasses, secret values, plaintext databases in Git, or visibility changes. Never test with real notifications. Any new external scheduler, new credential, policy change or destructive production migration requires owner approval.

## Evidence and limits

Six consecutive successful Actions runs produced **240 checks across just 110 of 202 configured source IDs**. Only 87 distinct IDs had a complete OK result. None of the 92 primary employers ranked 109–200 appeared in this sample. That is a measured gap over this period, not proof they have never run. Every sampled job logged a restore from the preceding snapshot. There is no evidence here of a state reset.

| Dec 26 UTC, run created | Trigger | Complete OK / 40 | Candidates | Passed role screen |
|---|---|---:|---:|---:|
| [09:23](https://github.com/corrida-repos/data-job-hunter/actions/runs/51927690298) | push | 36 | 35 | 8 |
| [10:23](https://github.com/corrida-repos/data-job-hunter/actions/runs/51934182967) | push | 31 | 84 | 9 |
| [11:24](https://github.com/corrida-repos/data-job-hunter/actions/runs/51940729199) | push | 32 | 96 | 14 |
| [12:23](https://github.com/corrida-repos/data-job-hunter/actions/runs/51947178270) | push | 34 | 34 | 7 |
| [13:23](https://github.com/corrida-repos/data-job-hunter/actions/runs/51953861608) | push | 31 | 83 | 10 |
| [13:44](https://github.com/corrida-repos/data-job-hunter/actions/runs/51956232762) | schedule | 32 | 97 | 13 |

Reproduce by parsing the JSON objects containing `source_id` and `matched_conditions` in “Check due sources”. Count distinct source_id, then filter status=ok AND complete=true. Compare with primary company IDs plus company ID + '#' + additional source ID. Counts are observations, potentially repeated. The 61 screen passes do not establish publication, uniqueness, or delivery. The logs lack those per-stage totals. This is a source and log review. No access to decrypted production state or recipient devices, no local test execution. Risks below are code findings unless tied to observed logs.

## 1. P0 — Make scheduling fair and measure actual capacity

Files: `.github/workflows/hunter.yml`, `__main__.py:41–70`, `store.py:94–109`, `coverage.py`, `config/employers.json`.

- The workflow is active on main. Scheduled runs started at [06:41:51](https://github.com/corrida-repos/data-job-hunter/actions/runs/51910692410) and 13:44:32, over seven hours apart. Push recoveries succeeded. GitHub [documents delayed or dropped schedules](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule). The precise cause here is unknown. A Python fix cannot start a missing Actions run.
- Healthy nominal demand per hour is 18×12 + 9×4 + 173×1 + 2×0.5 = **426** checks. 12 runs × 40 = **480** slots/hour. Nominal capacity suffices with perfect dispatch. Five-minute checks scheduled from the last finish can still skip the next tick. At one recovery per hour the ceiling is 40. Distinguish scheduler delay, insufficient real slots and source failures.
- In run(), never-checked sources always score 3600 minus rank. Previously checked sources keep aging past that score. With large gaps the same subset can crowd out newcomers indefinitely. Reproduce with 202 targets, empty state, one invocation per hour, 40 slots, deterministic finish times. Check the attempted IDs across 12 invocations.
- Extract a pure selection function. Persist first-due or first-eligible time for new sources, keyed by source and environment. Reserve a bounded share for never-attempted sources until bootstrap completes, then allocate unused slots by overdue time with deterministic ties. Preserve cooldowns, --force, --rank, extra sources and one state writer. Version schema changes additively. Track intended due slots to avoid finish-time drift and collapse missed intervals to one attempt. Bound work by remaining workflow time and reserve time for persistence.
- Test bootstrap with 10 guaranteed new slots per 40 while backlog exists (all 202 by 21 invocations at worst), steady-state fairness, an irregular seven-hour gap, and a five-minute cadence with 30-second execution. Report oldest overdue, never attempted, due, deferred, checks per hour and last successful scan by event. For the revised target, rebalance the 5/15/60-minute primary schedules toward a common interval with headroom (e.g. 50 minutes where permitted). Review the two 120-minute extras individually and retain necessary access limits. At 202 targets hourly, at least six 40-slot batches are needed within an hour. A single hourly invocation must drain multiple bounded batches or carry a measured deficit. Prioritize a first pass over all eligible sources before repeating any. Simulate 5-, 15-, and 60-minute dispatch and outages. With 40 checks every 15 minutes only 160 slots/hour exist. Size batches from measured durations, never simply raise worker count. For a strict 60-minute goal an hourly trigger alone leaves no margin for runtime or jitter. Report p50/p95/max publication-to-first-retrieval and share within 60 minutes for exact timestamps, plus unknown-date counts and source gaps. Retain the existing recovery rule of no active run and last success older than 45 minutes. Keep recovery independent of the delayed workflow. Never create a heartbeat loop. Record unmet cadence when dispatch is too sparse.

## 2. P0 — Prevent silent state reset and unsafe rotation

Files: workflow steps Restore/Persist encrypted state, `snapshot.py:18–28`, `store.py`.

- Bash process substitution hides the exit status of `gh release view` from mapfile. An API error can look like zero assets. A new database could then supersede valid history. Capture the listing with a checked assignment or temporary file first. Validate release identity and asset array. Fail closed on list failure, malformed output, unexpected empty history or all-invalid generations. Provide an explicit, separate first-run bootstrap. Never bootstrap automatically on this established deployment.
- Try snapshots newest first, decrypt into a temporary file, validate SQLite integrity **and expected application tables**, then atomically replace the working DB. SQLite integrity alone can accept an empty database. Flag fallback to an older generation and reconcile possible prior sends before replay.
- Gate always() persistence on a validated restore/bootstrap and a safe database. Validate a consistent SQLite backup before encryption. Confirm uploaded generation exists before pruning. Keep three known-good generations and protect the restored fallback. Avoid deleting valid history after a failed upload.
- Stub gh to return nonzero with empty stdout, empty list, corrupt newest with valid prior, missing tables, all corrupt, upload failure. Assert no scan/send/prune on failed restore, valid fallback preserves delivered IDs, failed upload retains prior generations. Use disposable keys and temporary directories only.

## 3. P0 — Make the outbox safe during outages

Files: `notify.py:52–75`, `store.py:38–83`, `__main__.py:71–89,117–141`.

- pending() only checks detected/delivered flags. A row detected at age 47h can be sent after an outage at age 50h. A later observation cannot refresh the pending payload because the update requires detected_at IS NULL. Save current validity and trusted publication evidence separately from immutable first detection. Before every new publish recheck the 48h window, future dates, known closure/expiry and any newer authoritative disqualification. Reconcile already-sent IDs first. Make expired and superseded rows terminal, keep an audit trail. Avoid replacing a known exact timestamp with weaker evidence. A failed fetch alone does not prove closure.
- Missing topic silently returns success with --send. Fail configuration checks explicitly, including manual sends, without printing secrets. A first publish failure breaks the loop and the next matched row retries the entire pending queue. Isolate permanent per-item errors, use bounded attempts and next_retry_at for transient failures, and pause globally on service-wide failures. Keep immediate dispatch for new matches. Expose sanitized backlog age, failures and confirmations.
- The 12h poll falls back to an empty history on errors. A crash after publish but before state upload can replay a message. Preserve stable IDs, distinguish an unavailable history from a verified miss, reconcile over the supported history period and mark uncertain sends for bounded reconciliation. Do not promise exactly-once delivery across independent services.
- Test with mocked publish/history: 47h→50h, known closure, missing topic, one bad item followed by a good item, 429, prior acknowledgement, ambiguous timeout, restart from prior snapshot and repeat detection. Verify zero real HTTP calls and no topic in logs. Keep observation-only runs send-free.

## 4. P1 — Repair actual source failures, one adapter at a time

Of 240 checks, 44 were incomplete or failed. Use the linked jobs above as the baseline. These are sample counts, not permanent employer classifications.

| Outcomes | Examples | Repair and regression fixture |
|---|---|---|
| 19 partial | Aubay, Siemens, SAP, Reply, YellowIpe, Visma, Decskill, Xpand IT | Separate incomplete inventory from failed detail extraction. Inspect permitted official listings for count, pagination, stable job IDs and detail fields. Test two pages, repeats, missing details, explicit empty and unexpected markup. |
| 6 rate limited | Unit4, SUSE, Zühlke | Preserve Retry-After even when immediate retries are disabled. Persist host cooldown across runs, cap jittered retry, test two sources on one host. |
| 4 blocked, 2 robots denied | Revolut, T-Systems, DEUS | Respect denials. Verify a separate permitted official ATS or employer-operated feed before mapping. Otherwise record uncovered and queue manual review. |
| 4 errors, 2 network errors | Capgemini 502, BearingPoint 503, SoftwareOne timeout | Test transient responses then success. Retry safe reads within a deadline. Record failure separately from an empty board. |
| 3 budget exceeded | Infineon, We Are META | Measure listing vs detail time, checkpoint pagination safely or rotate bounded detail work. Verify resumed inventory and deduplication. |
| 2 schema changed, 2 limited | BI4ALL, DareData | Verify BI4ALL listing structure with an allowed fixture. A spontaneous application page alone cannot establish inventory. Keep limited unless a viable listing is verified. |

Start in `http.py`, `fetchers.py:37–73`, `data_boards.py`, `data_render.py` and the matching config IDs. run() sets retries=0, so retry handling inside the retry branch cannot honor long Retry-After values there. Separate the retry decision from recording the next safe request time. Check browser availability before using rendered sources. Avoid relabeling partial as complete. Keep genuine explicit zero inventories successful.

## 5. P1 — Fix publication evidence and missing-date starvation

Files: `__main__.py:19–38`, `data_boards.py:30–47`, `posting_dates.py:180–189`, `models.py:9–24`, `store.py:48–55`, `notify.py:9–22`.

- Both scan and observe opt into the newest accepted date. A recent last_published can outrank an old original_posted. A date-only value becomes midnight UTC and notification() prints it as an exact timestamp. Preserve evidence kind, source, precision and timezone. Prefer reliable original publication for the same vacancy. Define separate handling for genuine reposts with distinct requisitions. Require trustworthy timestamp evidence for exact latency or verified social freshness. Preserve the project's explicit employer-date policy separately, label calendar dates accurately and quarantine ambiguous boundaries. Never substitute first seen, update time, snippet age or crawl time.
- lookup_date stops after eight attempts, shares the detail budget, and swallows FetchError. The same ordered list can repeatedly skip later candidates. Persist a bounded per-source cursor or queue by stable vacancy identity, prioritize new undated candidates and count deferred, attempted, failed and resolved lookups. Keep inventory completeness separate from freshness verification.
- Test old original plus recent republication, future, exactly 48h, 48h plus one second, timezone offsets, date-only, update-only, and 12 stable undated jobs across two scans. Confirm the last four receive a turn and blocked hosts stay on cooldown.

## 6. P1 — Make reviewed imports robust and prevent incorrect merging

Files: `inbox/README.md`, `social.py:12–57`, `__main__.py:117–130`, `store.py:38–76`, `tests/test_pilot.py`.

- A valid JSON array raises AttributeError at post.get before normal scanning. Validate object shape, strings, arrays of HTTPS links, booleans and kind-specific evidence before ingestion. Isolate invalid records by digest and reason. Keep database and service errors retryable. Test malformed JSON, array, null, bad links and a valid record in one batch, followed by a normal scan.
- A truthy string such as "false" passes verification checks. Missing evidence gets a synthetic label. Require literal true, a source-provided timezone-aware timestamp and nonblank evidence for a verified alert. Keep unverified observations review-only per inbox policy. Update the social-first test fixture to include actual fixture evidence. Match configured author/profile and employer, reject bare URL prefixes, and require reviewed proof connecting the named author to the direct post. Keep job-tab and trusted recruiter rules distinct. Test Portuguese “estamos a recrutar” and English referrals with concrete roles, plus job seekers and unsupported authors.
- Every application link becomes an identity alias. Two different requisitions linking a shared careers homepage can collapse into one vacancy. Only use vacancy-specific links and scoped IDs as strong aliases. Conflicting authoritative requisitions require review. Preserve existing delivered history during migration. Test different roles sharing a landing page, same role with tracking parameters, official-first and social-first, and two independent employers.
- Public search and reviewed submissions are supplemental. A mapped Jobs tab alone does not perform retrieval. Report this channel separately and preserve the public evidence and privacy requirements.

## 7. P1 — Correct screening and expose why a vacancy disappears

Files: `data_roles.py:60–78,85–161`, `__main__.py:19–38,78–90`, `coverage.py:21–90`.

- Preserve the current €55,000 Portugal base threshold, four-year maximum required experience, permitted origins, residence and other conditions. A higher salary cannot override exclusions. Keep unknown conditions visible as potential. Add stable reason codes for early returns while preserving evaluate() callers.
- The employment regex rejects “permanent contract” via the bare word contract. Distinguish indefinite employment from contracting. The office/on-call regex shares one negation guard across two rules. “No mandatory office attendance. Mandatory on-call rotation.” can escape rejection. Evaluate independent clauses and localized negations. The travel percentage pattern covers 10–99% but misses “100% travel required”. Test “100% travel required”, “20% travel required”, optional travel, permanent contract, contractor, mandatory office plus no on-call, and the inverse. Check English and Portuguese variants and optional experience sections.
- One evaluation exception can discard an entire source result. Isolate per-vacancy parse errors with sanitized reason counts, preserve other valid rows, mark affected processing incomplete. Distinguish database or delivery failure from a source parser failure.
- Record per-run inventory, candidates, rejected by reason, potential/confirmed, missing/old/future publication, deduplicated, newly detected, pending and acknowledged. Record actual first retrieval before screening, even if date evidence is obtained later. Avoid storing full descriptions or personal details. A successful process can contain failed sources. Expose degraded health and flag systemic failure after safely saving state.
- coverage.report mixes local and cloud successes for the seven-day coverage label, uses all-time delivery metrics and the latest 100 runner rows. Label periods and environments explicitly. Separate historical success from current overdue or failing status. Test two old OK checks followed by failure, local-only checks, empty samples and overdue sources. Keep public output free of private settings, sensitive URLs and raw exceptions.

## Verification and release gate

1. Use Python 3.12 in a clean environment. Run the existing suite before changes and after each task. Add tests under tests/ using temporary SQLite, frozen clocks, recorded public fixtures and stubbed network calls. Add a PR test workflow with read-only permissions, no secrets and no production scan.
2. Run these commands from repository root:

```bash
python -m pip install -r requirements.txt
PYTHONPATH=src python -m unittest discover -s tests -v
PYTHONPATH=src python -m compileall -q src tests
```

3. Run a synthetic end-to-end fixture from board and reviewed post through one identity, one mocked acknowledgement, encrypted backup, restore and repeat scan. Assert no duplicate, no stale alerts and no lost pending items. Inject restore/list/upload failures. Test with both new and pre-migration databases.
4. Simulate 24 hours with 202 sources and known posting times, including publication immediately after a poll. Report distinct attempted and complete sources, worst gap, missed 60-minute targets, unknown dates, endpoint cooldowns and deferred queue depth. Verify first retrieval within one hour for healthy fixtures under sufficient dispatch. Under sparse dispatch prove honest degradation and eventual rotation.
5. After approved deployment compare a full day of actual measurements with this baseline. Report unavailable sources separately and link evidence. Never infer notification receipt from an Actions success or infer full coverage from a small latency sample. Leave unresolved external constraints open.

**Copilot completion response:** list each task, changed paths, tests actually run and outcomes, remaining blocked sources, measured latency and any owner decision needed. Do not mark an untested hypothesis fixed.
