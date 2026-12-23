# Pilot results — 23 December 2026

The full local audit completed 200 employer scans. 149 returned complete scope, 21 partial, 12 blocked, 11 network errors, 2 robots-denied, and one each limited, schema-changed, budget-exceeded, not-found, and general error. These are one-time scope results, not a sustained availability promise. See `full-source-audit.json` for each checked scope and URLs. The verified official source recoveries were Swiss Post, from unavailable Personio XML to the employer's three-job HTML inventory (1.26 s), and Swisscom, from blocked Recruitee API to the employer's six-job HTML inventory (2.28 s). Aubay's browser-rendered listing was reachable but its inventory remained unverified. We Are META's previous cloud JSON failure was followed by a successful local check of 111 jobs; cloud stability still requires testing.

The first public GitHub Actions run (workflow dispatch 51313822465) checked 30 employers in 82 seconds. Canonical and Devoteam's ATS scans improved from approximately 63/31 s to 5.17/4.26 s after avoiding clearly stale detail requests. The encrypted state snapshot was successfully downloaded, decrypted and integrity-checked. The first schedule registrations were still pending when this observation was made, so cloud scheduling frequency remains unverified.

## Vacancy and notification pilot

A synthetic verified social hiring announcement created a single detection and real ntfy notification to a temporary test topic. The linked official job arrived next and was reconciled to the same vacancy. The ntfy readback contained one unique message, and the database preserved two source observations. Measured from the synthetic publication timestamp: 0.005 seconds to detection, 0.696 seconds detection to ntfy acceptance, and 2.139 seconds to subscriber readback. This is a controlled end-to-end pipe test, separate from employer publication visibility.

The first real live detection was a Portugal Data Engineer vacancy from Indra Group, with employer `JobPosting.datePosted` evidence for 02:00 UTC on 23 December 2026. A second official recheck confirmed the same vacancy and ntfy accepted the notification at 11:10:57 UTC, 0.65 seconds after the production state detection. Publication-to-detection in that bootstrap run was approximately 9 h 11 min. The direct role was still open and had substantive data engineering responsibilities, while salary, remote work and experience minimum remained unconfirmed. This proves detection-to-server delivery, not the desired steady-state freshness. The encrypted state records the delivered message identity to prevent duplicate alerts.

- [Official Indra job](https://careers.indragroup.com/job/Data-Engineer/1359225755)
- [Cloud pilot run](https://github.com/corrida-repos/data-job-hunter/actions/runs/51313822465)

## Employer and people changes

The active pool now has 200 distinct ranked companies: 175 retained from the starting list and 25 additions. A shortlist of five potential replacements is stored separately. JetBrains was removed after its corporate statement verified the ineligible Czech origin; the first high-fit addition is Jimdo, whose official mid-level data-engineering advertisement included remote Portugal. Sword Health was considered but excluded based on the published 30% recommendation across 83 reviews. A controlled maintenance test also verifies that a coverage-based replacement requires documented no-viable status for all four channels and retains the removed company outside the active pool.

- [JetBrains origin](https://blog.jetbrains.com/blog/2022/03/11/jetbrains-statement-on-ukraine/)
- [Jimdo hiring evidence](https://jobs.ashbyhq.com/jimdo.com/19955aa3-0b86-4a62-9062-57cdcaf3b6f4)
- [Sword Health feedback](https://pt.teamlyzer.com/companies/sword-health)

For the people list, Keyrus publicly names Marlene Semedo as a current talent acquisition specialist. Her exact personal LinkedIn profile was mapped, but the activity feed was inaccessible to the public web tool. The same issue was observed for Ana Lopes and Owen Schofield. Corinna Catalano's indexed profile names eyeo after earlier Paddle hiring activity, so she is retired from the Paddle watch. A separate controlled review test demonstrates recording a verified recruiter departure. These sources identify author candidates but do not prove continuous access to recruiter posts.

- [Marlene Semedo employer page](https://jobs.keyrus.pt/people/1447514-marlene-semedo)
- [Corinna Catalano current indexed profile](https://www.linkedin.com/in/corinna-catalano)

A weekly cloud research automation is configured for source/recruiter checks and a monthly reranking and market-discovery pass. First run is scheduled for 28 December. Its results require verification after execution.

## Freshness evidence and operating limits

Ashby explicitly documents `publishedAt` as last public publication; SmartRecruiters documents release date and re-publication when changing a posting; Greenhouse documents `first_published` separately from `updated_at`. Lever's creation field alone does not establish public publication. The 48-hour rule rejects future and unverifiable dates, stores older/undated candidates only for review, and deduplicates verified reposts by strong vacancy identity.

- [Ashby posting API](https://developers.ashbyhq.com/docs/public-job-posting-api)
- [SmartRecruiters posting objects](https://developers.smartrecruiters.com/docs/objects)
- [Greenhouse job board](https://docs.greenhouse.io/job-board.html)
- [Lever posting API](https://github.com/lever/postings-api)
