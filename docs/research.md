# Research and implementation plan

Evidence gathered 2026-12-23. The objective is prompt notification for new relevant vacancies while keeping all recurring monetary costs at zero.

## Selected approach

Use employer-operated public APIs first. Reuse the earlier scraper's lightweight `urllib`/robots-aware HTTP, ATS pagination and source-specific parsing, optional constrained Playwright renderer, and publication evidence extraction. The existing scraper was inspected at revision `3c3ee1685b4ecd39291db1d0a66994c2e8d6c063`. Its paid LinkedIn provider, daily email workflow, aggregation fallback and salary exception are unsuitable for this project.

GitHub Actions standard runners are free for public repositories. The owner approved public code and employer list on 2026-12-23. Five-minute cron is best effort, and GitHub documents scheduler delays and suspension following 60 days without repository activity. Standard private runners would be metered; five-minute scheduling at one rounded minute per run would amount to 8,640 minutes in a 30-day month, before any work. The free private allocation is 2,000 minutes. Cloudflare Workers' free plan has 10 ms CPU per invocation, which is a difficult fit for existing Python adapters and browser fallback. Supabase Free has a generous edge-function invocation quota and 2 s CPU limit, but would require a TypeScript rewrite and separate project credentials. GitHub allows reuse and testing of the actual adapters while the PC is offline.

- [GitHub schedule behavior](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows)
- [GitHub Actions billing](https://docs.github.com/en/billing/concepts/product-billing/github-actions)
- [Cloudflare Workers pricing](https://developers.cloudflare.com/workers/platform/pricing/)
- [Supabase limits](https://supabase.com/docs/guides/functions/limits)

## Pilot source audit

The initial 13-employer local run independently checked SmartRecruiters, Ashby, Greenhouse, Lever, Teamtailor, Workable, Personio and Revolut's first-party endpoint. The exact results are retained in `initial-source-audit.json`. Twelve source scopes completed and Revolut returned HTTP 403. The result measures single-run availability, not sustained coverage. Healthy zero-job scopes are retained. Greenhouse returned `first_published` and `requisition_id` in a direct canonical-board query. Ashby exposes the most recent publication date, and SmartRecruiters exposes release date. Lever creation timestamp and Greenhouse update timestamp are insufficient alone. The scanner preserves those distinctions.

The lastminute.com Portugal filter returned zero, and its unfiltered board returned eight current jobs outside Portugal. The historical Portugal Data Engineer listing found through web indexing is not current board evidence and required five years of experience. Continue monitoring the existing scope and audit its official careers links.

Representative measured source fetch times in the first concurrent run were 0.28 s for lastminute.com, 1.12 s for Camunda, 1.19 s for Typeform, 1.72 s for Zartis, 2.19 s for Paddle, 3.02 s for Teya, 13.25 s for Mindera, 15.11 s for Equal Experts, 31.12 s for Devoteam and 63.19 s for Canonical. These are elapsed source times, not publication-to-detection latencies. Later optimization avoids detail lookups when Greenhouse publication and update are both older than 48 hours and for SmartRecruiters releases older than the window.

## Social channel

The former scraper relies on a paid external LinkedIn API. LinkedIn member-post retrieval requires restricted approved access and can read on behalf of the authorized member. A public recruiter activity feed probe returned 404/999, while an unauthenticated company Jobs tab returned HTTP 200 without proving accessible job inventory. LinkedIn explicitly prohibits unauthorized automated scraping. Consequently, this channel is unresolved for a reliable, permitted free automated monitor. Public search results can identify potential authors for review but cannot establish timely, continuous access or current affiliation. Native LinkedIn job alerts are daily or weekly, limited to 20 alerts. An authorized/manual social-post import adapter accepts verified timestamp and affiliation and reconciles exact vacancy identities with the official board. Coverage is separately reported.

- [LinkedIn Posts API permissions](https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/posts-api)
- [LinkedIn prohibited automation](https://www.linkedin.com/help/linkedin/answer/a1341387)
- [LinkedIn jobs alerts](https://www.linkedin.com/help/billing/answer/a511279)

Potential authors identified for verification are Michael Lynch (Typeform) and Owen Schofield (Paddle). Eva Slager's Typeform profile and recent open-to-work announcement conflict; mark uncertain until affiliation is clarified. These are indexed sources and not a verified live feed.

## Notification transport

ntfy supports free HTTP publication and phone/browser subscriptions. Its hosted free tier is limited to 250 messages/day and best-effort uptime. A randomly generated ephemeral pilot topic returned a matching event ID at 0.601 s from request start, with publish confirmation at 0.298 s. This verifies server delivery and read-back; handset push receipt is a separate measurement. The live personal topic is configured as a secret. The SQLite outbox records detection and delivery times independently.

- [ntfy API and limits](https://docs.ntfy.sh/publish/)

## Expansion and maintenance

Give the most weight in employer ranking to two kinds of evidence:

- **Work-life balance.** Look for flexible hours, manageable workload, and limited routine overtime, on-call, travel and compulsory office attendance. Use specific employer policies and corroborated employee reports. Record sparse or conflicting evidence as uncertain.
- **Portugal-compatible remote data hiring.** Prefer recent official data engineering vacancies that explicitly allow employees to work remotely from Portugal. A general remote policy leaves Portugal eligibility uncertain unless the employer or a vacancy confirms it.

Use the strongest dated evidence on both priorities for ranking. For a remote-fit replacement, require evidence that a foreign employer is unlikely to hire fully remote anywhere **and** unlikely to hire fully remote outside its home country. For an employer based in Portugal, evaluate fully remote hiring anywhere because the cross-border test does not apply. Keep employers under review when the evidence is missing or mixed. Put a verified stronger employer into the vacated rank. Apply tool requirements and the salary floor to individual vacancies. Track source health separately and use it to prioritize coverage repairs.

Use the [remote employer fit audit](remote-employer-fit-audit.md) as the current evidence register for the 200-company pool. Record the date, country scope, type of remote arrangement, and official source for each positive review. Recheck earlier listings and investigate employers with incomplete evidence in batches. A Portugal office, a hybrid role, or a broad remote label alone is insufficient to confirm Portugal-compatible remote data hiring.

Store each new employer's official logo or branded site icon as `assets/company-logos/<employer-id>.png`, with the source in the asset catalog. Use the same ID as `config/employers.json`. Keep historical assets available for older alerts.

1. Rebenchmark the priority sources in the cloud. Measure scheduled/start/end times and determine achieved intervals by source.
2. Expand the initial 176-company watchlist toward 200 with evidence-backed candidates, excluding previously removed companies unless new evidence justifies reconsideration.
3. Audit every employer's official board mapping, source health, date evidence, LinkedIn jobs and possible hiring authors. Preserve gaps, schedule fixes and separate coverage from fit.
4. Test recent publication, identical vacancy from a second source, stale/future/unknown dates and source failure isolation. Validate encrypted state recovery and real ntfy receipt.
5. Reevaluate employers monthly and source/people health weekly. Log dated evidence and replacement decisions.
