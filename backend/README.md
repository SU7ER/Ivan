# Magnapak Backend (FastAPI + PostgreSQL)

## Quick Start

1. Create venv and install deps:

```bash
cd backend
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

2. Configure env:

- `.env.example` has template
- `.env` already created for current Beget DB
- for Google Sheets export set:
  - `GSHEET_ENABLED=true`
  - `GSHEET_ID=...`
  - `GSHEET_TAB_NAME=сбор данных`
  - `GSHEET_SERVICE_ACCOUNT_FILE=...` or `GSHEET_SERVICE_ACCOUNT_JSON=...`
  - `GSHEET_AUTO_EXPORT=true` (optional)
- grant edit access in Google Sheets to the service account email
- for news scheduler:
  - `NEWS_SCHEDULER_ENABLED=true`
  - `NEWS_SCHEDULER_TIMEZONE=Europe/Moscow`
- for GPT integration:
  - `OPENAI_API_KEY=...`
  - `OPENAI_BASE_URL=https://api.openai.com/v1`
  - `OPENAI_MODEL_DEFAULT=gpt-5.4-mini`
  - `OPENAI_MODEL_COMPLEX=gpt-5.4`
  - `OPENAI_TIMEOUT_SEC=45`
  - `OPENAI_TEMPERATURE=0.1`
- for browser-assisted parsing fallback (JS-heavy websites):
  - `PARSER_BROWSER_ENABLED=true`
  - `PARSER_BROWSER_TIMEOUT_SEC=35`
  - install browser runtime once:
    - `python -m playwright install chromium`

3. Run API:

```bash
uvicorn app.main:app --reload --port 8000
```

4. Open docs:

- http://127.0.0.1:8000/docs

## Demo Users

- admin / admin123
- vadim / vadim123

## Main Endpoints

- `POST /auth/login`
- `GET /auth/me`
- `GET /dashboard/summary`
- `GET /tasks`
- `POST /tasks/filter`
- `POST /tasks`
- `POST /parsing/run`
- `GET /parsing/results/{task_id}`
- `POST /parsing/export/{task_id}/google-sheet`
- `GET /news/feed`
- `GET /news/sources`
- `POST /news/sources`
- `GET /news/filter-presets`
- `GET /news/jobs`
- `POST /news/jobs`
- `POST /news/jobs/{job_id}/run-now`
- `GET /news/jobs/{job_id}/runs`
- `GET /finance/summary` (admin only)
- `GET /finance/rows` (admin only)
- `GET /users`
- `GET /users/{login}/profile`
- `POST /users/me/password`
- `GET /parsers/sites` (admin only)
- `GET /parsers/sites/{domain}` (admin only)
- `POST /parsers/sites/upsert` (admin only)
- `POST /parsers/sites/generate-draft` (admin only)
