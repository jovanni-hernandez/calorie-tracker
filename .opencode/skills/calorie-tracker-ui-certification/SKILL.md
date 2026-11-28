---
name: Calorie Tracker UI Certification
description: Validate the live Calorie Tracker panel on a phone-sized viewport and review a screenshot after UI changes.
---

# Calorie Tracker UI certification

Use this skill after a Calorie Tracker frontend change has been deployed, and before calling UI work complete.

## Browser validation

Run from the repository root:

```sh
./hacks/validate-ui-selenium.sh
```

The script reads its Home Assistant URL and access token from the configured environment file (by default `/data/.env_vars`), runs headless Chromium at 390×844, and checks panel rendering, stylesheet application, horizontal overflow, the HA menu, and camera flows. It saves a screenshot under `/data/v2/cache/opencode/`.

- Do not read or print the environment file, token, browser local storage, or credential-bearing process output.
- If the script reports a transient browser or connectivity failure, retry with backoff; do not weaken its assertions to get a pass.
- Review the script's screenshot artifact; do not claim a visual pass from the script's exit status alone.

## Home Assistant screenshot review

After the browser check, capture the live panel at `/calorie-tracker` with the Home Assistant screenshot tool, using an iPhone-sized viewport first (about 390×844). Review the actual layout and verify the new UI is present. If the screenshot tool cannot return an inspectable image, say so plainly and do not claim screenshot verification.

Do not modify the live Home Assistant configuration or restart Core as part of validation. If the panel has not been deployed, report browser and screenshot verification as pending.
