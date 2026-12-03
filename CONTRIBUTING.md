# Contributing

Thanks for wanting to help. This page covers what you need to change the code and get it merged.

For a security problem, don't open an issue or a pull request: follow [SECURITY.md](SECURITY.md).

## Three rules that are not negotiable

1. **Keep your organisation's data out.** No tenant name, site name, file name, id, figure or screenshot of real content in code, tests, docs, commit messages or pull requests. Use `contoso` and made-up values. [tools/check-terms.sh](tools/check-terms.sh) can stop a commit that holds a term from your own private list; its header shows how to install it as a git hook.
2. **The scanner stays read-only.** It never gets a write permission, and its HTTP client sends only allow-listed GETs. A change that needs a new endpoint adds it to the allow-list in `scanner/spm/http.py`, with the fields it reads, and adds tests that prove the guard still refuses everything else.
3. **No new personal data without saying so.** File names and user names are kept only where [the data inventory](docs/architecture.md#6-gdpr-data-inventory) says. A change that stores or logs more updates that table in the same pull request.

## Set up and run the tests

You need Python 3.12 or later and Node.js 22. Nothing below needs an Azure subscription or a Microsoft 365 tenant.

**Scanner**

```bash
cd scanner
python3 -m venv ../.venv && ../.venv/bin/pip install --require-hashes -r requirements-dev.txt
../.venv/bin/python -m pytest --cov=spm
```

**Dashboard backend**

```bash
cd dashboard/backend
python3 -m venv .venv && .venv/bin/pip install --require-hashes -r requirements-dev.txt
.venv/bin/python -m pytest
```

**Dashboard frontend**

```bash
cd dashboard/prototype
npm ci
npm test
npm run dev      # http://localhost:4174, with sample data
```

**Infrastructure**

```bash
az bicep build --file infra/main.bicep --stdout > /dev/null
```

Every pull request runs these four checks ([.github/workflows/tests.yml](.github/workflows/tests.yml)).

## Things that trip people up

- **Table schemas.** `schemas/tables.json` is the source. `scanner/spm/tables.json` is a copy, and a test fails when they differ: after a change run `cp schemas/tables.json scanner/spm/tables.json`. The Bicep template reads the same file, so a new column also changes the deployment.
- **Dependencies.** Versions are pinned in the `requirements*.in` files, and the `.txt` files are generated from them with hashes. Change a pin in the `.in` file, then regenerate; the commands are at the top of `scanner/requirements.in`. Dependabot proposes weekly updates for the GitHub Actions and the frontend's npm packages; for Python it opens security updates only, so routine Python updates are a regeneration with `uv pip compile`.
- **Settings.** A new scanner setting goes into `scanner/spm/config.py`, [schemas/settings.md](schemas/settings.md) and, when the deployment sets it, `infra/main.bicep`.
- **Microsoft behaviour that isn't documented.** Mark it "⚠ pilot" in the docs, add it to the list in [docs/api-verification.md](docs/api-verification.md), and don't rely on it until it has been measured.

## Pull requests

- One change per pull request, with tests for it.
- Say what changed and why in plain words, and how you checked it.
- Update the docs the change touches: [docs/architecture.md](docs/architecture.md) for design, [docs/deployment.md](docs/deployment.md) for anything an admin does differently.
- A change to who can read or write what (permissions, roles, identities, the guard) gets a second reviewer.

## Licence

The project is licensed under the [Apache License 2.0](LICENSE). By opening a pull request you agree that your contribution is licensed under the same terms.
