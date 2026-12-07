# Database

- TODO: `init_db()` currently runs `create_all` (SQLite for laptops and tests, Postgres in docker compose).
- TODO before production: add Alembic migrations (`alembic init`, autogenerate from `db/models.py`),
  apply `rls.sql`, and add `operator_id` to child tables for full row-level security.
- Money is integer paise; JSON columns are reassigned, never mutated in place
  (`repositories.append_history`).
