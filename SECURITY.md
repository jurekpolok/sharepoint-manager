# Security

SharePoint Manager's scanner holds read access to every SharePoint site in the tenant it runs in. A flaw in it can matter a great deal, so reports are welcome.

## Report a vulnerability

Report it privately, not in a public issue:

1. Open this repository's **Security** tab on GitHub.
2. Choose **Report a vulnerability** and fill in the form.

Only the maintainers see the report. Please include:

- what an attacker could do, and what they need first (a role, a file in a site, network access);
- the file and line, or the steps, that show it;
- the commit you looked at.

**Leave your organisation's data out of the report:** no tenant names, site names, file names, ids or screenshots of real content. A made-up example is enough.

A fix is published together with a short description once it is ready, and reporters are credited if they want to be.

## What counts

Reports about any of these are in scope:

- a way for the scanner to send anything but an allow-listed GET, to download file content, or to read OneDrive (`scanner/spm/http.py`);
- a way for the scanner's identity, or the dashboard's, to get more access than the templates in `infra/` give it;
- a way to see the dashboard, or to move a file, without the `SPM.Reader` or `SPM.Operator` role;
- a way to make an operator action do anything other than move a flagged file to its site's recycle bin;
- file names or user names reaching a place the design says they never reach ([docs/architecture.md, section 6](docs/architecture.md#6-gdpr-data-inventory));
- a vulnerable dependency that the pinned versions in this repository pull in.

Out of scope: findings that need a role which already has full control of the deployment (for example Owner on its resource group), and generic platform recommendations with no path to the data.

## Known limits of the design

These are documented trade-offs, not vulnerabilities:

- Microsoft Graph has no metadata-only permission. `Sites.Read.All` technically allows reading file content, and the scanner's own code is what stops it ([section 8.1](docs/architecture.md#81-scanner-identity-id-spm-scanner-user-assigned-managed-identity)).
- Whoever can deploy code to the Function App, or change its managed identity, has the scanner's access. The deployment guide lists the checks and alerts for this ([docs/deployment.md](docs/deployment.md)).

## Supported versions

Only the latest commit on `main` gets fixes.
