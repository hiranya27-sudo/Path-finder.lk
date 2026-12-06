# Candidate Data Governance

This policy is a Phase 2 requirement baseline. Values marked as placeholders
require approval before real candidate extraction is enabled.

## Resume handling

- Use `consent_version: pending-review` as the placeholder policy version.
- Accept a CV only after resume-consent text is approved and recorded.
- Process PDF/DOCX text transiently.
- Do not persist raw CV contents or uploaded files unless a retention policy is
  explicitly approved.
- Keep `cv_storage_key` unset until a storage provider and deletion policy exist.

## GitHub evidence

- GitHub collection requires separate opt-in consent.
- Store repository metadata, language signals, topic evidence, and provenance,
  not credentials or access tokens.
- Use `consent_version: pending-review` until approved GitHub consent text exists.
- GitHub evidence supports a skill hypothesis; it must not be treated as direct
  proof of calibrated proficiency.

## Revocation and deletion

- Revocation stops future resume/GitHub collection.
- Existing derived evidence and raw data are removed or retained according to
  the approved retention policy, with no silent exceptions.
- Consent events should remain append-only and reference a policy version.

## Access and logging

- Candidate profiles require profile-owner or explicitly authorized counselor
  access.
- Taxonomy review access must be limited to authorized reviewers.
- Logs retain source identity and timestamps, but must omit secrets, tokens,
  raw CV text, and unnecessary personal fields.
