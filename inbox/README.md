# Reviewed announcements

One JSON file per public vacancy announcement. Use a unique filename derived from the source URL. Only an authenticated repository maintainer or authorized research automation may add a record.

Required fields for a hiring post are `company_id`, `kind` (`social`), `author`, `profile` (matching a verified watched author), `url` (direct post), `role`, and a brief factual `text` describing concrete hiring. Optional relevant fields include `location`, `workplace`, `employment_type`, `application_links` and `requisition_id`. Use `published_at` with the exact source timestamp and `publication_verified: true` only when the source provides reliable publication evidence. Include `publication_evidence` identifying the observed date source. A search snippet's crawl timestamp or the detection date cannot establish publication.

Company LinkedIn Jobs records use `kind: official_linkedin_job`, a direct listing URL, and `target_company_verified: true`. Third-party recruiter records use `kind: third_party`, require an explicitly configured reputable recruiter source after documented primary-source gaps, and require verifiable employer evidence. Do not copy entire descriptions, personal contact details, account identifiers or credentials into the public inbox.

The shared screening and durable outbox run immediately on repository inbox changes and deduplicate matching official and social identities. An unverified publication date can appear in a first alert. Known stale or closed vacancies are excluded. When reviewing an undated announcement, confirm that it points to an active opening before adding it. A previously observed identity can qualify when seen again if it has no recorded ntfy acknowledgement. Keep archived inbox entries out of replay.
