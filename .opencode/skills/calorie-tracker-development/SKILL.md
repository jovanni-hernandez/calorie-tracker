---
name: Calorie Tracker Development
description: Develop the Calorie Tracker backend or frontend and run its tests, builds, and migration checks.
---

# Calorie Tracker development

Use this skill for code changes in this repository. Work from the repository root and inspect `git status` before editing so existing work is preserved.

## Backend checks

Run from `addon/`:

```sh
.venv/bin/pytest
.venv/bin/ruff check src tests migrations
.venv/bin/mypy src/calorie_tracker
```

For an Alembic migration smoke test, use a temporary in-memory SQLite database:

```sh
CALORIE_DATABASE_URL=sqlite:// .venv/bin/alembic upgrade head
```

Never run migration checks against a configured or live database. Add a new numbered migration for persistent schema changes; do not rely on `create_all` to update existing installations.

## Frontend checks

Run from `frontend/`:

```sh
npm run typecheck
npm run build
```

The build writes generated panel assets to `custom_components/calorie_tracker/www/`. Review those generated changes and retain the expected assets. They are not copied into `/homeassistant` by the build.

For UI changes, load `calorie-tracker-ui-certification` and validate the live UI only after deployment has been approved.

## Boundaries

- Keep changes limited to the requested scope; do not refactor unrelated code.
- Do not change Home Assistant files, deploy, commit, push, or restart Home Assistant Core unless the user explicitly approves that action.
- Never print, inspect, or copy credential files or tokens into logs or skill content.
- Do not edit generated frontend bundles by hand; change `frontend/src/` and rebuild.
