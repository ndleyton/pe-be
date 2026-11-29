# Development Guidelines

These instructions are for this repository.

- The Python backend lives in `backend/`.
- The React frontend lives in `pe-be-tracker-frontend/`.
- Run commands from the relevant subdirectory unless noted otherwise.

## Backend Commands

### Tests

- Full test suite: `cd backend && uv run pytest`
- Single test file during iteration: `cd backend && uv run pytest --no-cov tests/test_file.py`

Notes:
- `backend/pytest.ini` enforces coverage for the full suite with `--cov=src` and `--cov-fail-under=80`.
- Focused runs against a single file should usually use `--no-cov`, otherwise the global 80% coverage gate will still apply.
- Tests load `ENV_FILE` if set, otherwise `backend/.env.test`.
- Test safety checks require `DATABASE_URL` to point to a dedicated test database whose name contains `test`.
- Do not call the real `asyncio.run(...)` from tests. This repo uses session-scoped pytest-asyncio event loops, and a real `asyncio.run(...)` inside a test can close the current loop and break later async tests with `RuntimeError: There is no current event loop in thread 'MainThread'`.
- For CLI `main()` wrappers that use `asyncio.run(...)`, test the async `run(...)` function directly for behavior. When testing `main()`, monkeypatch the module-local `asyncio.run` and return a fake result after closing the passed coroutine.
- If you add a new sync wrapper around async backend code, follow the existing job-wrapper test pattern instead of exercising the real event-loop boundary inside pytest.
- When renaming or replacing CRUD/service helpers, update import/smoke tests in the same change so the suite does not fail during collection on stale symbols.

### Linting

- Run linting: `cd backend && uv run ruff check .`
- Auto-fix linting issues: `cd backend && uv run ruff check . --fix`

### Type Checking

- There is no repo-standard mypy setup wired into `backend/pyproject.toml` yet.
- Do not treat `uvx mypy src` as a required pre-PR gate unless the typing setup is intentionally being worked on.

### Database / Alembic

- Run migrations: `cd backend && uv run alembic upgrade head`
- Create new migration: `cd backend && uv run alembic revision --autogenerate -m "description"`
- Downgrade one revision: `cd backend && uv run alembic downgrade -1`
- Check migration status: `cd backend && uv run alembic current`

Notes:
- Alembic commands require `DATABASE_URL` to be set, or a populated `backend/.env`.
- Alembic loads models from `backend/src` via `backend/alembic/env.py`.

## Frontend Commands

- Install dependencies: `cd pe-be-tracker-frontend && corepack enable && pnpm install`
- Start dev server: `cd pe-be-tracker-frontend && pnpm run dev`
- Run linting: `cd pe-be-tracker-frontend && pnpm run lint`
- Run type checking: `cd pe-be-tracker-frontend && pnpm run typecheck`
- Run unit tests: `cd pe-be-tracker-frontend && pnpm test`
- Run coverage: `cd pe-be-tracker-frontend && pnpm run test:coverage`
- Run Playwright E2E: `cd pe-be-tracker-frontend && pnpm run test:e2e`

Notes:
- Frontend scripts assume `node_modules` is installed first.
- `VITE_API_BASE_URL` is required.
- PostHog is optional: analytics are off unless both `VITE_PUBLIC_POSTHOG_KEY` and `VITE_PUBLIC_POSTHOG_HOST` are set.

## Architecture Notes

### Deployment

- The frontend auto-deploys through Render's git integration when changes merge to `main`.
- Backend releases use the manually dispatched `.github/workflows/deploy-vps.yml` during supervised maintenance windows. The runner remains active while the remote deployment runs.
- Backend deploys are blue-green on the single VPS (RFC 0011): `docker-compose.prod.yml` has `backend-blue` and `backend-green` (no `backend` service), and Caddy (`deploy/caddy/Caddyfile`, env from the filtered `backend/.env.caddy`; Postgres likewise reads `backend/.env.db`) proxies to `{$ACTIVE_BACKEND}:8000`. The active color lives in the deploy-managed `config/active-backend.env`; use `backend/deploy/blue-green.sh` (`active`, `idle`, `wait-ready COLOR`, `switch COLOR`, `rollback`, `stop-inactive`, `run ARGS...`) instead of hardcoding a color. The deploy starts the idle color, migrates, waits for `/health/ready`, switches Caddy, verifies ingress, then stops the old color. A build that never becomes ready fails the deploy without touching the live color.
- Migrations run while the old color still serves, so schema changes must work with both the old and the new code.
- One-off backend commands and systemd jobs go through `backend/deploy/blue-green.sh run ...` (it runs `docker compose run --rm -T <active color> ...`).
- Both colors run at once during a deploy, so `2 × (DATABASE_POOL_SIZE + DATABASE_MAX_OVERFLOW)` plus any concurrent job containers must stay under ~45 (Postgres `max_connections=50`). Defaults are 5 + 10, i.e. 30 during the overlap.
- Deploy additive backend/API/schema changes before frontend changes that depend on them. Remove obsolete behavior only after callers have migrated; frontend and backend releases are independent.
- Deployment must pass database readiness at `/health/ready` through origin HTTPS and `/api/v1/health/ready` through the frontend proxy. `/health` remains a database-independent liveness probe.

- Production frontend traffic is served from a static host at `app.example.com`.
- Production backend and PostgreSQL run on a VPS behind that public host.
- The public browser-facing API remains `https://app.example.com/api/...` via a frontend-side rewrite/proxy to the VPS origin.
- The current backend origin hostname is `origin-api.example.com`.
- When changing backend config, auth redirects, cookie behavior, or API routing, preserve the `app.example.com/api/...` public contract unless the task explicitly changes the deployment model.
- Production recurring jobs are scheduled outside Docker Compose via host `systemd` timers, not by the FastAPI app and not by `docker compose up`.
- A manual VPS redeploy such as `git pull` plus `docker compose -f docker-compose.prod.yml ...` does not install, reload, or enable `systemd` units. If a task changes scheduled jobs or depends on them existing, update `/etc/systemd/system/`, run `systemctl daemon-reload`, and verify the timer/service on the host.

### Backend

- The backend uses feature slices under `backend/src`, including `users`, `workouts`, `exercises`, `exercise_sets`, `routines`, `chat`, `admin`, and `health`.
- The API mounts under `/api/v1` by default.
- User-facing routines are implemented with the `Routine`, `ExerciseTemplate`, and `SetTemplate` models. The legacy backing table remains `recipes`, and `exercise_templates.recipe_id` remains a legacy column name.
- AI-related backend code calls Gemini directly through the `google-genai` SDK (chat, workout parsing, recap, exercise images) and traces chat with `langfuse`. LangChain is not used; `openai` is a dependency but currently unused.
- **Post-Workout AI Recap**: The backend features an automated, evidence-based coaching recap triggered asynchronously upon workout completion.
  - **Service**: `src/workouts/recap.py` (WorkoutRecapService) handles metric gathering and Gemini generation.
  - **Data Grounding**: The recap is grounded in deterministic metrics (sets, volume, PR detection) and incorporates qualitative feedback from workout/exercise/set notes.
  - **Trigger**: Triggered via `POST /api/v1/workouts/{workout_id}/recap` from the `FinishWorkoutModal` in the frontend.
- Standalone backend CLIs and scheduled jobs do not get FastAPI app startup imports for free. Before the first ORM query, ensure the SQLAlchemy model registry is loaded so string-based relationships like `"User"` and `"Workout"` resolve correctly.

### Frontend

- The frontend uses React 19, TypeScript, Vite, React Router v7, TanStack Query, Tailwind CSS v4, and Zustand.
- Guest/local-first state is managed by a persisted Zustand store in `pe-be-tracker-frontend/src/stores/useGuestStore.ts`, not a React context.
- That guest-store persistence uses IndexedDB first, with localStorage fallback, via `pe-be-tracker-frontend/src/stores/indexedDBStorage.ts`.
- Guest-to-authenticated sync logic lives in `pe-be-tracker-frontend/src/utils/syncGuestData.ts`.
- App-wide providers are configured in `pe-be-tracker-frontend/src/app/providers/AppProviders.tsx`.
- Prefer thin route/page components. Move feature-specific behavior into feature hooks under `src/features/<feature>/hooks`, keep API calls in `api`, pure mapping/state helpers in `lib`, and rendering-heavy sections in smaller components.
- When a component mixes rendering with guest/auth branching, optimistic writes, debounced persistence, or nested editor state, treat that as a refactor signal. Split transport/workflow concerns from JSX instead of growing the component further.
- For guest vs authenticated flows, prefer a single hook or adapter boundary that hides the branching from the presentational component.
- If a hook or helper depends on nested server shapes, prefer shared fixtures in `pe-be-tracker-frontend/src/test/fixtures/` over large inline objects. Use server-style fixtures for authenticated flows and guest fixtures for local-first flows.
- For debounced hook tests, be careful combining fake timers with `waitFor`; prefer advancing timers inside `act(...)` and asserting directly on the resulting state or mock calls.
- Preserve progressive rendering. Thin pages should still render stable shells and section-level placeholders/skeletons when possible; avoid replacing an otherwise usable screen with a single full-page "Loading..." state unless the entire route is blocked on first load.

#### Query transitions and result interaction

- Derive loading and placeholder state from the active browse/search query. With `keepPreviousData`, a disabled query can retain `isPlaceholderData: true`; its state must not disable results from another mode.
- Separate content loading from background activity. `isFetching` includes refetches and pagination; preserve settled content, including empty results, during those requests. For retained search results, use `isPending || isPlaceholderData` for content transitions and `isFetching` for the small activity indicator.
- If placeholder results must be unselectable, disable result buttons and guard keyboard shortcuts such as Enter. CSS `pointer-events-none` does not block keyboard selection.
- Scope browse empty states to browse mode so an active search with zero matches reaches its search-specific empty state.
- Test transitions, not just settled screens: search then clear and select, change filters while loading, and refetch a settled empty search. In query tests, wait for observer notifications to reach React before asserting unchanged UI; a request starting does not prove the component has rerendered. DOM tests may not load Tailwind CSS, so also assert disabled semantics or blocking classes where relevant.

## API Conventions

- Prefer frontend endpoint constants in `pe-be-tracker-frontend/src/shared/api/endpoints.ts` instead of hardcoding paths.
- Preserve trailing slashes on collection endpoints used by the frontend client to avoid FastAPI `307` redirects on `POST`.
- Do not expose new user-facing API/UI copy as "recipes" unless you are intentionally referring to the backend model/table names. Use "routines" in the product surface.

## Backend Performance

- For detail endpoints that return a single entity plus a small fixed relationship graph, prefer `joinedload` over nested `selectinload` to avoid N+1-style multi-query fetches.
- For collection endpoints, choose `selectinload` vs `joinedload` deliberately based on expected row fanout; do not default blindly to one strategy.
- When investigating latency, instrument handler-local phases explicitly, especially DB fetch, schema serialization, and any ORM-to-response mapping that would otherwise be hidden inside framework overhead.
- Backend database pooling is configurable through `DATABASE_POOL_PRE_PING`, `DATABASE_POOL_USE_LIFO`, `DATABASE_POOL_SIZE`, `DATABASE_MAX_OVERFLOW`, `DATABASE_POOL_TIMEOUT`, and `DATABASE_POOL_RECYCLE`; check those settings before assuming per-request connection setup is an application bug.

Useful current route examples:
- Routines API: `/api/v1/routines/`
- Workouts list API: `/api/v1/workouts/mine`
- Workout types API: `/api/v1/workouts/workout-types/`
- Exercise types API: `/api/v1/exercises/exercise-types/`
- Exercise sets for an exercise: `/api/v1/exercise-sets/exercise/{exercise_id}`
- Auth session probe: `/api/v1/auth/session`

## Migration Guidance

Prefer defensive migrations for schema changes that may hit drifted environments, especially when altering or dropping existing objects.

### Preferred Patterns

1. Guard column adds and drops with schema inspection.
   ```python
   connection = op.get_bind()
   inspector = sa.inspect(connection)
   columns = [col["name"] for col in inspector.get_columns("table_name")]

   if "column_name" not in columns:
       op.add_column("table_name", sa.Column("column_name", sa.String(255)))

   if "column_name" in columns:
       op.drop_column("table_name", "column_name")
   ```

2. Guard table drops and creates with inspector checks.
   ```python
   connection = op.get_bind()
   inspector = sa.inspect(connection)

   if "table_name" in inspector.get_table_names():
       op.drop_table("table_name")
   ```

3. For Postgres-specific index operations, `IF EXISTS` / `IF NOT EXISTS` via `op.execute(...)` is acceptable.
   ```python
   op.execute("CREATE INDEX IF NOT EXISTS idx_name ON table_name (column_name)")
   op.execute("DROP INDEX IF EXISTS idx_name")
   ```

### Avoid

- Blind destructive operations against existing tables or columns when a simple existence check would make the migration safer.
- Raw SQL for everything by default when Alembic operations plus a guard are clearer.

### Validation

- Test migrations against a realistic copy of data when the change is non-trivial.
- Verify both upgrade and downgrade paths when a downgrade is expected to remain usable.

## Workflow

1. Run `ruff` and the relevant backend tests before handoff.
2. Use focused tests during iteration, then run broader coverage before finalizing backend changes.
3. For frontend work, run the relevant pnpm checks from `pe-be-tracker-frontend/`.
4. When extracting significant frontend logic into custom hooks, add dedicated hook tests for the new behavior instead of relying only on page/component tests.
5. If a refactor introduces new reusable frontend test data shapes, add them to `pe-be-tracker-frontend/src/test/fixtures/` and reuse them instead of copying nested objects between tests.
6. When refactoring frontend pages, preserve or improve partial rendering behavior. Prefer section loading states and skeletons over coarse route-level loading gates.
7. Before merging a feature branch, rebase it onto the current `origin/main` instead of merging `main` into the branch:
   ```bash
   git fetch origin
   git switch my-branch
   git rebase origin/main
   ```
8. Keep database migrations defensive and easy to reason about.
9. Keep changes focused; avoid mixing unrelated work in one PR.
10. For backend jobs, scripts, or one-off CLIs, verify the real entrypoint path and not just mocked unit tests. Prefer at least one manual `python -m ...` or `docker compose -f docker-compose.prod.yml run --rm ...` validation when the change affects standalone execution.
