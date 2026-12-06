# Live Vacancy Source Approval Gate

No live vacancy connector may be enabled until all blocking items below are
reviewed and recorded. Public availability alone does not imply permission.

## Required source record

Create one record per source:

```text
source_key:
display_name:
official_url:
terms_url:
access_method:
approval_status: pending
approved_by:
approval_date:
external_job_id_field:
pagination:
rate_limit:
authentication:
timezone:
retained_fields:
attribution_rule:
retention_rule:
removal_rule:
collection_scope:
retry_policy:
schedule:
notes:
```

## Blocking questions

1. Is the source authorized through an official API, approved feed, or written
   permission for the intended use?
2. Is every collection and retained field permitted by the terms and applicable
   privacy/data rules?
3. Is there a stable external job ID that remains unique within this source?
4. How are pagination, HTTP limits, retry backoff, and timeouts handled?
5. How are posting dates, expiry dates, time zones, and missing values mapped?
6. What attribution, source URL, or provenance must be displayed?
7. How are removed, deleted, duplicated, or expired postings handled?
8. What is the crawl scope, batch size, collection schedule, and failure policy?

## Operational requirements

- Parameterize source identity; never concatenate source values into SQL.
- Use `(source, source_job_id)` as the ingestion identity.
- Mark synthetic fixtures with `is_fixture = true`.
- Refresh demand only after a successful or explicitly accepted partial batch.
- Store run status, job counts, timestamps, and error codes.
- Keep credentials in environment variables or a secret store, never in source
  code or database records.

Only change the approval status to `approved` after the source terms and access
method have been reviewed.
