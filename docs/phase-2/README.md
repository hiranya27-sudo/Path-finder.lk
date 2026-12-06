# Phase 2 - Data Ingestion and Extraction Foundation

## In scope

- Celery and Redis vacancy-ingestion tasks
- Fixture-backed ingestion and approved live vacancy-source adapters
- spaCy extraction for vacancy and transient CV text
- Opt-in PyGithub repository evidence
- Staging unknown skill terms in `skill_candidates`
- Human-in-the-loop skill review
- 0-5 candidate proficiency calibration
- Minimal APIs and interfaces for review and calibration

## Out of scope

- Dynamic role discovery
- Hybrid recommendation engine
- SHAP or RAG explanations
- Public production deployment
- Live collection without an approved source
- Durable resume storage
- GitHub credentials or access-token persistence

## Current implementation boundary

Fixture postings are synthetic test data and are excluded from market-demand
calculations. Live vacancy collection remains disabled until a source has been
approved through the [live-source approval gate](live-source-approval.md).

Resume files are to be processed transiently and not retained. GitHub evidence
requires explicit opt-in and must be stored with provenance; credentials must
never be written to the database or source code.

Unknown technical terms must go through human review. An approved review action
must not silently alter a taxonomy snapshot used in later evaluation.
