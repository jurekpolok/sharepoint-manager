## What and why

<!-- What changes, and why, in plain words. -->

## How I checked it

<!-- Tests added or run, and anything checked by hand. -->

## Checklist

- [ ] No organisation data: no tenant, site, file or user names, ids, real figures or screenshots, in the code, tests, docs or commit messages (`tools/check-terms.sh` can check this for your own terms).
- [ ] The scanner stays read-only, and any new endpoint is in the allow-list in `scanner/spm/http.py`, with tests.
- [ ] New personal data is in the data inventory (`docs/architecture.md`, section 6), or there is none.
- [ ] The docs this touches are updated (`docs/architecture.md`, `docs/deployment.md`, `schemas/settings.md`).
