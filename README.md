# GitHub Repository Analytics Platform

A batch data pipeline that incrementally ingests GitHub repository data, keeps a daily-snapshot history in a PostgreSQL warehouse, validates every run before it commits, and archives old snapshots to cold storage as Parquet.

![Tests](https://github.com/Chandan22805/github-repo-analytics-platform/actions/workflows/tests.yml/badge.svg)

**[Live dashboard](https://repo-analytics-platform.streamlit.app/)** · Updated daily · Includes a read-only SQL explorer

---

## What it does

- Pulls repository metadata and language statistics for a list of GitHub organisations from the REST API.
- Only fetches repositories that changed since the last successful run.
- Writes one snapshot per repository per day, including repositories that didn't change, so every time series is continuous.
- Runs data-quality checks inside the load transaction. A bad run rolls back and never reaches the warehouse or the archive.
- Moves snapshots older than 30 days from PostgreSQL to Parquet files in object storage.
- Serves analytical SQL views and a Streamlit dashboard on top of the warehouse.

## Architecture

```text
GitHub REST API
      │  incremental fetch (only repos updated since last run)
      ▼
 extract ──► transform ──► carry_forward
 (API I/O)   (pure)        (pure: unchanged repos inherit yesterday's numbers)
                │
                ▼
  ┌──────────────── one DB transaction ────────────────┐
  │ load ► validate ► archive to S3 (Parquet) ► cleanup │──► commit
  └──────────────────────────────────────────────────────┘
                │
                ▼
      PostgreSQL warehouse (Neon) ──► SQL views ──► Streamlit dashboard
```

Scheduling is a GitHub Actions cron job (daily, 02:00 UTC). Tests run on every push and pull request.

### Why the code is split this way

| Module         | Responsibility                                                                   | Touches                         |
| -------------- | -------------------------------------------------------------------------------- | ------------------------------- |
| `extract.py`   | Calls the GitHub API, returns raw repo dicts with languages attached             | API only                        |
| `transform.py` | Validates and reshapes raw data into table rows; carries unchanged repos forward | Nothing (pure functions)        |
| `load.py`      | Writes everything, resolves language names to ids                                | Database                        |
| `validate.py`  | Data-quality gate between load and commit                                        | Nothing (pure)                  |
| `archive.py`   | Exports expiring snapshots to Parquet in object storage                          | Database + storage              |
| `main.py`      | Orchestration: connection lifecycle, order of steps, rollback                    | Everything, but decides nothing |

Keeping `transform`, `carry_forward` and `validate` pure means the business logic is tested with plain Python data and no mocks.

## Design decisions

**Hybrid historization.** Changed repos get fresh data from the API. Unchanged repos are copied forward from their last snapshot. This gives a complete daily history while keeping API calls low.

**Two-phase connections.** The pipeline reads its state from the database, closes the connection, does the slow API work, then opens a new connection for writing. Managed databases such as Neon suspend idle connections, so a connection held open across API calls would die.

**Everything in Phase II is one transaction.** Load, validation, archiving and cleanup commit together or not at all. Archiving runs before cleanup, so rows are never deleted without first being written to the archive.

**Validation before commit.** Hard failures abort the run: fewer snapshots than known repos, unusually low snapshot counts, wrong snapshot dates, negative metrics. Soft checks log warnings: large star jumps (>50%) and shrinking language row counts. All failures from one run are reported together.

**GitHub Actions as the scheduler.** This is a single daily job with a short, sequential set of steps. A workflow orchestrator would need a server running around the clock for a job that takes a few minutes, so a scheduled GitHub Actions workflow is the simpler and cheaper fit.

## Data model

| Table                | Grain                    | Purpose                                       |
| -------------------- | ------------------------ | --------------------------------------------- |
| `companies`          | one row per organisation | dimension                                     |
| `repos`              | one row per repository   | dimension                                     |
| `languages`          | one row per language     | dimension                                     |
| `repo_snapshots`     | repo × day               | stars, forks, open issues                     |
| `language_snapshots` | repo × language × day    | bytes of code                                 |
| `ingestion_state`    | one row per organisation | last successful run, drives incremental fetch |

Analytical views in `sql/views.sql` cover daily star growth, company totals, top repos, language popularity, activity score and language diversity.

## Tech stack

Python 3.11 · PostgreSQL (Neon) · psycopg2 · PyArrow / Parquet · Amazon S3 · GitHub Actions · pytest · Streamlit, Plotly and SQLAlchemy (dashboard)

## Running it

### Environment variables

| Variable                                                        | Used for                     |
| --------------------------------------------------------------- | ---------------------------- |
| `DB_URL`                                                        | PostgreSQL connection string |
| `GITHUB_TOKEN`                                                  | GitHub API authentication    |
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_BUCKET_NAME` | Parquet archive              |

Put them in a `.env` file (gitignored) or export them.

### Pipeline

```bash
pip install -r requirements.txt
psql "$DB_URL" -f sql/schema.sql
psql "$DB_URL" -f sql/views.sql

python src/main.py              # all tracked companies
python src/main.py google       # tracked companies plus "google"
```

### Tests

```bash
pytest --cov=src --cov-report=term-missing
```

### Dashboard

```bash
cd dashboard
pip install -r requirements.txt
streamlit run app.py            # needs DB_URL in .streamlit/secrets.toml
```

The dashboard's SQL explorer accepts a single `SELECT` / `WITH` statement and caps results at 1,000 rows. It connects through a read-only database role, so a query can't modify data even if the keyword filter is bypassed.

## Project structure

```text
.
├── .github/workflows/   # daily ingestion + test workflows
├── dashboard/           # Streamlit app
├── sql/                 # schema.sql, views.sql
├── src/                 # main, extract, transform, load, validate, archive, db, github_client, config
├── tests/               # one test module per source module
├── requirements.txt
└── README.md
```

## Known limitations

- **`last_run` advances for every company, even ones whose fetch failed**, so a failed company's missed updates won't be picked up incrementally on the next run. Fix planned: only advance successfully fetched companies and fail the job if any company failed.
- **A repo fetched in a run but returning no languages** gets no language snapshot for that day, leaving a gap in its language history.
- **Scheduled GitHub Actions runs are best-effort.** They can start late, and GitHub disables schedules on repos with no activity for 60 days.
- Deletions are not tracked: a repository removed from GitHub keeps its last known numbers.

## Roadmap

- [x] Unit tests with CI on every push
- [x] Data-quality validation gate
- [x] Hosted dashboard with SQL explorer
- [ ] Fix `last_run` handling for failed companies
- [ ] Indexes for the dashboard's heaviest views, with before/after timings
- [ ] Move the Parquet archive to Cloudflare R2
- [ ] Pipeline run metrics and failure alerting
- [ ] Additional entities: pull requests, releases, contributors
