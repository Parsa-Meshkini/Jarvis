# Jarvis logos

- `jarvis-logo.svg` (one level up) is the live logo. Everything else (favicons, app icons, share banner) is generated from it.
- `v1-signal-j/` — the previous "signal j" logo and all its generated files, unchanged. Also tagged in git as `logo-v1`.
- `concepts/` — the options: `a-orbit.svg` (current), `b-monogram.svg`, `c-halo.svg`. `logo-options.png` compares them.

Switch back to the previous logo:

    cp frontend/public/brand/v1-signal-j/* frontend/public/

Switch to another concept: copy it over `frontend/public/jarvis-logo.svg` and regenerate the PNG icons.
