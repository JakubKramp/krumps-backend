# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

An async FastAPI "online cookbook" app. Users manage a fridge of products, recipes ("dishes") with
ingredients (auto-populated with nutritional data from an external API), tags, images, favorites,
one-level threaded comments, PDF exports, and profiles with DRI (Dietary Reference Intake)
calculations scraped via Playwright. Runs on Postgres, with Celery (broker: Redis) for scheduled
background jobs.

## Commands

Everything runs through `docker compose`; there is no supported bare-metal workflow.
The container entrypoint (`entrypoint.sh`) automatically runs `alembic upgrade head` on startup.

```sh
# Build and run the stack (api, postgres, redis, celery-worker, celery-beat)
docker compose up --build

# Build with Playwright/Chromium installed (disabled by default in Dockerfile)
docker compose build --build-arg PLAYWRIGHT_ENABLED=true

# Run the full test suite
docker compose run api pytest .

# Run a single test file / test
docker compose run api pytest recipes/tests/test_recipes.py
docker compose run api pytest recipes/tests/test_recipes.py::test_name

# Run tests with coverage (matches CI: --cov-fail-under=85)
docker compose -f docker-compose-ci.yml run api pytest --cov=. --cov-fail-under=85

# Run tests with missing-line report against the running stack
docker compose exec api pytest --cov=. --cov-report=term-missing -s

# Lint / type check (matches CI jobs `ruff-lint` and `type-check`)
uv run ruff check .
uv run ty check

# Migrations (Alembic)
docker compose exec api alembic revision --autogenerate -m "<MESSAGE>"
docker compose exec api alembic upgrade head
docker compose exec api alembic downgrade -1
```

Notes on checks and tooling:
- `pyproject.toml` configures Ruff with `line-length = 110`, `select = ["I"]` (import sorting), and
  excludes `migrations/`.
- `[tool.ty.src]` excludes `migrations/`, `.venv/`, and `recipes/`.
- Environment config lives in `config/.env` (see `config/env.example` for required vars). CI copies
  `config/env.example` to `config/.env` before running tests.
- `Dockerfile` installs `libpango-1.0-0` and `libpangoft2-1.0-0` for WeasyPrint PDF rendering across
  all services sharing the image.

## Scaffolding a new module

A custom Typer CLI generates new domain modules:

```sh
python -m core.cli startapp {app_name}
```

This creates `{app_name}/{__init__.py, routes.py, schemas.py, models.py, tests/}`, prompts whether
to wire the new router into `settings.APP_LOCATION` (`app/main.py`'s `routers` list, formatted via
Ruff), and adds `{app_name}` to the coverage `source` list in `pyproject.toml`. See `core/cli.py`
and `core/constants.py` for the generated boilerplate.

## Architecture

The codebase is organized as domain modules, each following the same internal shape:
`models.py` (SQLAlchemy), `routes.py` (FastAPI `APIRouter`), `schemas.py` (Pydantic),
`constants.py` (optional), and `tests/`. The three domain modules are:

- **`auth/`** — `User` and `Profile` models, JWT login/register/profile routes (`/user`), and DRI
  scraping (`auth/dri_scraper.py`, Playwright-based, triggered in `BackgroundTasks` only when
  `settings.PLAYWRIGHT_ENABLED` is `True`).
- **`recipes/`** — `Ingredient`, `Dish`, `IngredientItem`, `Product`, `Tag`, `Image`, and `Comment`
  models (plus `dish_tag` and `user_dish` association tables). Router `ingredient_router` is mounted
  at `/ingredients` (dish routes live under `/ingredients/dish/...`).
  - Ingredient nutritional values are fetched from an external API in a background task on creation
    (`recipes/nutritional_data.py`).
  - `dish_nutrition()` in `recipes/routes.py` is shared between `dish_detail` and `dish_pdf` so
    nutrition totals stay in sync.
  - `Image` enforces at most one main image per dish via a partial unique index
    (`unique_dish_main_picture`) and removes the stored object in an `after_delete` event listener.
  - `Dish` exports PDFs inline at `GET /ingredients/dish/{dish_id}/pdf` via `recipes/pdf.py`
    (Jinja2 with `StrictUndefined` rendering `templates/pdf_template.html` through WeasyPrint).
    Its `storage_url_fetcher` resolves `s3://` URLs straight to bytes via
    `FILE_UPLOADER_CLASS.read_file()`.
  - `Comment` is self-referential and capped at one level of nesting in `create_comment` (replying
    to a reply attaches to the root parent).
- **`fridge/`** — `Fridge` model (one per user, auto-created via the SQLAlchemy `init` event
  listener on `User` in `auth/models.py`), routes at `/fridge`, and a Celery task
  (`fridge/tasks.py`: `mark_expired_products`) scheduled daily at 00:00 UTC via `celery-beat`.

Cross-module relationships are real FK relationships (e.g. `User.fridge`, `Fridge.products` →
`Product`, `Product.ingredient` → `Ingredient`, `Dish.author` / `User.recipes`, `Dish.favorite_of` /
`User.favorites`, `Comment.author` / `User.comments`), so model files import across module
boundaries; `TYPE_CHECKING`-only imports are used to avoid circular imports where needed.

Shared infrastructure lives outside the domain modules:

- **`app/`** — `main.py` assembles the `FastAPI` app, exposes `/health-check`, adds CORS
  middleware, and registers `fridge_router`, `user_router`, and `ingredient_router`;
  `security.py` holds password hashing, JWT creation/verification, `get_current_user`, and
  `get_current_user_optional`; `celery_app.py` configures the Celery app and beat schedule;
  `utils/db.py` defines the async engine, `Base`, and `get_session` dependency.
- **`core/`** — the `startapp` CLI (`cli.py`, `constants.py`) and file upload abstraction
  (`files/file_upload_client.py`: `FileUploader` base class with `GcloudFileUploader`,
  `S3FileUploader`, and `TestFileUploader` — which returns a 1x1 `BLANK_JPEG` from `read_file()`
  for PDF tests). Providers are selected via `FILE_UPLOADER_CLASSES` (`google`, `aws`, `test`)
  based on `CLOUD_PROVIDER`.
- **`config/settings.py`** — all environment-driven settings (DB URLs, JWT secret/algorithm,
  external API keys, Celery broker, Playwright toggle, cloud storage, upload limits), loaded via
  `django-environ`. Validates `CLOUD_PROVIDER` and required provider vars at import time. (Note:
  `CLOUD_PROVIDER` defaults to `"local"`, which is not in `FILE_UPLOADER_CLASSES`, so it must be
  set explicitly to `google`, `aws`, or `test`.)
- **`templates/`** — Jinja2 templates (`pdf_template.html` for dish PDF export).
- **`migrations/`** — Alembic async migrations against SQLAlchemy `Base.metadata`.

### Async SQLAlchemy patterns & gotchas

- All DB access is async (`AsyncSession`, `asyncpg`). Most relationships use `lazy="selectin"` to
  avoid N+1s and `MissingGreenlet` errors in the async context.
- Deliberate exceptions to `lazy="selectin"`:
  - `Dish.all_comments` uses `lazy="raise"` and `passive_deletes=True` (not named `comments` to
    avoid colliding with `DishDetail.comments`, which holds nested top-level threads).
  - `User.comments` uses `lazy="raise"` so `get_current_user` doesn't eagerly load a user's comments
    on every authenticated request.
  - `Comment.replies` is lazy by default (with `passive_deletes=True` and `ON DELETE CASCADE`) to
    avoid recursive tree loads; routes load it explicitly via `dish_comments()` using
    `selectinload(Comment.replies)`.
  - `Comment.author` is lazy to avoid a mutual eager-load cycle with `User.comments`.
- When returning a newly created record whose relationships aren't `selectin` (see
  `create_comment`), read its `id` after `flush()` before `commit()`, then re-select with explicit
  `selectinload()` instead of calling `refresh()`.

## Testing

- `conftest.py` at the repo root provides the core async fixtures (`engine`, `db`, `client`,
  `session`); it creates `test_db` on Postgres if missing, runs `Base.metadata.create_all` /
  `drop_all` per test, and deletes rows from all tables after each test rather than mocking the DB.
  `auth/tests/conftest.py` is re-exported via `from auth.tests.conftest import *` in the root
  conftest; `recipes/tests/conftest.py` and `fridge/tests/conftest.py` hold module-specific
  fixtures.
- `pytest-asyncio` is configured with `asyncio_mode = "auto"` (see `pyproject.toml`), so async test
  functions don't need an explicit `@pytest.mark.asyncio` marker.
- Coverage source is limited to `fridge`, `recipes`, `auth` (see `[tool.coverage.run]` in
  `pyproject.toml`); `*/tests/*`, `*/test_*.py`, `auth/dri_scraper.py`,
  `recipes/nutritional_data.py`, and `*/core/*` are omitted, with
  `concurrency = ["greenlet", "thread"]`.
- `recipes/tests/test_comments.py` covers comment/reply threading and async loading;
  `recipes/tests/test_pdf.py` exercises PDF rendering using `TestFileUploader.read_file()`.

## CI/CD pipelines

- **`.github/workflows/ci.yml`** (on push) — `ruff-lint`, `type-check` (`ty`), and `bandit-check`
  (`severity: high`) run in parallel, then `tests` (via `docker-compose-ci.yml`, requiring 85%
  coverage). On `master`, `push-to-ecr` builds with `PLAYWRIGHT_ENABLED=true`, pushes to Amazon ECR
  using AWS OIDC, and deploys `docker-compose-prod.yml` to EC2 via AWS SSM.
- **`.github/workflows/pr-linear-sync.yml`** (on push to non-`master` branches) — extracts a Linear
  issue key (e.g. `JKR-127`) from the branch name, auto-creates a draft PR if needed, and syncs the
  issue via `.github/scripts/sync_linear.py`.
