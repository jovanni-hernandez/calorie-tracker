---
name: Calorie Tracker Release
description: Prepare, publish, and deploy a Calorie Tracker add-on release using the repository's existing scripts and Home Assistant tools.
---

# Calorie Tracker release

Use this skill only when the user asks to release or deploy this repository. A previous session's approval is not approval for a new release.

## Preflight

1. Inspect `git status`, the current branch, and the intended diff. Preserve unrelated work.
2. Load `calorie-tracker-development` and run its backend checks, migration smoke test, and frontend build.
3. Review generated files and the target add-on version in `addon/config.yaml`. Update the API version in `addon/src/calorie_tracker/main.py` and the panel stylesheet cache version in `frontend/src/panel.tsx` when appropriate.
4. Confirm the release scope and version with the user before changing release metadata, committing, or pushing.

## Publish

- Review staged paths and the commit message before committing.
- Use `hacks/push-github.sh origin <branch>` for GitHub pushes. It uses the managed credential path without printing the token. Do not replace it with ad-hoc token handling or ask the user to paste a token into chat.
- If the push fails, leave the local commit intact and report the authentication blocker.

## Home Assistant catalog and add-on

- Discover the exact installed app slug and current version through Home Assistant tools; do not infer the prefixed Supervisor slug from `addon/config.yaml`.
- After pushing, force-refresh the **Supervisor app store** with HAB:

  ```sh
  hab app refresh --plan
  hab app refresh --timeout 10m
  ```

  Use `homeassistant_hab_run(args=[...])`, not shell HAB. `--plan` is only a static preview; it does not confirm that the store refreshed.
- Verify the refreshed catalog with `homeassistant_get_store_audit` or `hab app get <exact-slug> --available --json`, then check `homeassistant_get_available_updates`. Refreshing `update.<app>_update` state alone may be stale.
- Do not confuse this with `hab marketplace refresh`, which refreshes HACS Marketplace repositories, not Supervisor apps. If `hab app refresh` returns an authorization error, verify the store state, report the permission blocker, and do not bypass it with raw Supervisor APIs or shell credentials.
- Check the store and available updates before requesting an update. Do not apply an update until the user has approved deployment.
- Deploy the Calorie Tracker add-on with a backup by default. Monitor the update job, then read back the installed version and running state. Do not blindly retry an uncertain update.

## Separate panel assets

The add-on update does not install the custom integration's static frontend files. A frontend release may require copying only the generated assets from `custom_components/calorie_tracker/www/` to `/homeassistant/custom_components/calorie_tracker/www/`.

- Obtain explicit approval before writing any files under `/homeassistant`.
- Copy only the required generated files; do not delete unrelated assets.
- The current integration serves that directory through its registered static path. Do not restart Home Assistant Core for static asset changes. Verify the panel after a browser reload.
- If the release changes Python integration code rather than only static assets, stop and explain the activation/restart requirement before proceeding.

## Safety and completion

- Never change add-on options, expose secrets, or restart Home Assistant Core as part of a release unless separately requested and approved.
- Load `calorie-tracker-ui-certification` for the mobile browser and screenshot loop.
- Report commit/push, catalog refresh, add-on update, panel asset copy, and UI verification as separate outcomes.
