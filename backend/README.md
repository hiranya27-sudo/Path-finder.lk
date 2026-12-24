# Backend

The backend is a local FastAPI service for Phase 2 skill-candidate review.

## Required local configuration

Set `REVIEW_API_KEY` to a key of at least 16 characters and `REVIEWER_REF` to
a local reviewer identity in `.env`. Never commit real credentials.

## Run locally

The repository Compose file starts PostgreSQL and the API. Apply migrations and
the taxonomy seed before opening the review API.

```powershell
docker compose up -d --build api
```

Open `http://127.0.0.1:8000/docs`.

List candidates:

```powershell
curl.exe -H "X-API-Key: YOUR_LOCAL_KEY" `
  "http://127.0.0.1:8000/admin/skill-candidates?status=pending&limit=25"
```

List canonical skills:

```powershell
curl.exe -H "X-API-Key: YOUR_LOCAL_KEY" `
  "http://127.0.0.1:8000/admin/skills"
```

Review decisions are audit-logged and processed transactionally. This local API
does not provide production authentication or public deployment. It is not
implemented for candidate profile, CV/GitHub, recommendation, or live-vacancy
endpoints.
