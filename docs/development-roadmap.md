# Data Job Hunter development roadmap

Last updated 2026-12-26 UTC. The completion gate is a newly retrieved genuine vacancy, screened under the existing rules, acknowledged once by ntfy, and restored from the subsequent durable snapshot. Keep the 48-hour verified publication window and approximately one-hour retrieval target. Skip the 39 previously identified potential matches.

## P0 · Live operation and first delivery

- [x] Run the isolated ntfy smoke workflow once. On revision `4751aae`, GitHub Actions skipped the scan and ntfy returned a message ID. Phone receipt requires confirmation on the subscribed phone. [Smoke run](https://github.com/corrida-repos/data-job-hunter/actions/runs/52016706199)
- [x] Verify a normal send-enabled scan on revision `4751aae`. The run restored the previous durable snapshot, attempted 192 distinct sources including all 40 primary priority sources, and confirmed the new encrypted asset. Of the 40 priority sources, 36 completed successfully. The recorded delivery sample count remained four. [Normal scan](https://github.com/corrida-repos/data-job-hunter/actions/runs/52016769901)
- [x] Verify successive restore and persistence on updated main. Revision `28a95ae` successfully restored the snapshot from run 52016769901 and confirmed its own encrypted upload. The immediate follow-up primarily tested continuity and cannot establish sustained coverage. [Follow-up scan](https://github.com/corrida-repos/data-job-hunter/actions/runs/52017041314)
- [ ] Record attempted and complete priority sources across recurring runs and measure maximum gaps between complete successes. Exclude smoke-only runs from scan cadence.
- [x] Verify publication evidence with controlled fixtures and an official sample. Fixtures reject update times and another requisition's structured data. Canonical's current Accountant listing has separate original publication and update timestamps. The listing is outside the monitored role criteria and was used solely to verify the API fields. [Official ATS response](https://boards-api.greenhouse.io/v1/boards/canonical/jobs/5569916)
- [x] Exercise retry, encrypted snapshot round-trip, acknowledgement reconciliation and deduplication with an offline vacancy fixture. On a history poll failure the outbox defers publishing, then reconciles against retained ntfy history when service returns. The server cache has a finite retention period, so replay after extended outages remains a limitation.
- [ ] Verify the first newly qualifying ntfy acknowledgement and persisted delivery. Before the updated scan, the public coverage report already showed four historical delivery timing samples. Treat those as the baseline, without reopening prior matches. Use subsequent runner acknowledgement counts, the release report and the next successful snapshot restore to verify a new delivery. Keep alert content on ntfy. The existing hourly recovery automation checks this gate silently and records the evidence here when verified.

## P1 · Coverage and reliability

- [x] Recheck the careers URLs that failed DNS in Copilot's environment. All four responded with HTTP 200 from the Codex workspace.
- [x] Repair Siemens discovery of numeric `JobDetail` links and `Next >>` pagination. The official next page returned different requisitions and the offline regression checks navigation, deduplication and missing dates. The robots-aware observation run followed eight pagination links and discovered 58 vacancy URLs, compared with four in the earlier Actions scan. The bounded crawl remains partial. [Official board](https://jobs.siemens.com/en_US/externaljobs/SearchJobs)
- [ ] Xpand IT is the next adapter candidate. Its linked second page returned eight distinct vacancy links absent on the first page. Verify the grid's last-page signal, vacancy-link scope and detail extraction before changing completeness reporting. [Official board](https://xpand-it.com/pt-pt/carreiras/oportunidades-emprego/)
- [ ] Verify SAP's authorized vacancy inventory and pagination. The public SmartRecruiters `SAP` company slug returned zero postings and did not verify a usable mapping. [Official board](https://jobs.sap.com/en/jobs/)
- [ ] Aubay embeds a listing inventory in its careers page. Its public robots policy disallows the separate detail API path. Keep detail coverage incomplete unless a permitted source is verified, and treat listing `startDate` as unverified publication evidence. [Official careers page](https://www.aubay.pt/carreira) · [Robots policy](https://www.aubay.pt/robots.txt)
- [ ] Measure successful source-to-source intervals across consecutive live runs. The pre-update release report showed a median scheduled interval of 359.9 minutes over 14 scheduled runs. The independent hourly recovery automation is enabled and has triggered successful scans. Measure both triggers and keep the automation silent. [Last successful recovery before validation](https://github.com/corrida-repos/data-job-hunter/actions/runs/52010639642)
- [ ] Prioritize transient failures, provider cooldowns and sources that repeatedly exhaust detail budgets. Preserve robots rules and source-specific intervals. Extend authoritative date extraction without accepting index, update or discovery times.

## P2 · Retrieval quality

- [ ] Review publicly verifiable in-house recruiting authors and employer-mapped LinkedIn Jobs sources. Use permitted public search and reviewed ingestion.
- [ ] Audit screening accuracy with controlled cases against the existing eligibility rules.
- [ ] Review employer fit and effective coverage before changing the watchlist.

See [the repair brief](copilot-repair-plan.md) for historical evidence, [the first-alert guide](phone-and-first-pick.md) for phone verification, and [the research notes](research.md) for channel constraints.
