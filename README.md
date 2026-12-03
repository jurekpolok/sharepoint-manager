# SharePoint Manager

![SharePoint Manager: the dashboard's overview on a laptop and a phone.](docs/images/screenshots/cover.webp)

An insight tool for one Microsoft 365 tenant's SharePoint: where the storage goes, flagged and duplicate files, version history, recycle bins, growth and governance checks.

The scanner only reads. The dashboard is read-only too, unless you turn on its operator action: an operator can then move flagged files to their site's recycle bin, with their own SharePoint rights. Nothing is ever deleted permanently, and no app identity gets write access to SharePoint.

| Part | Where |
|---|---|
| Scanner: Azure Functions, Python 3.12 | [scanner/](scanner/) |
| Infrastructure (Bicep) and admin scripts | [infra/](infra/) |
| Dashboard backend: Flask on App Service, a JSON API over the scanner's tables | [dashboard/backend/](dashboard/backend/) |
| Dashboard frontend: React and HeroUI; shows sample data unless its `config.json` sets `"dataSource": "api"` | [dashboard/prototype/](dashboard/prototype/) |
| Settings and table schemas | [schemas/](schemas/) |
| Design, deployment, pilot, tests and decisions | [docs/](docs/) |

## Status

Early. The parts below work and have tests, but few tenants have run them, so expect rough edges and read the docs before you deploy.

| Part | State |
|---|---|
| Scanner, infrastructure template, deployment guide, pilot plan | built |
| Dashboard: storage, flagged files, duplicates, changes, recycle bins, governance | built |
| Operator action: move flagged files to the recycle bin | built, off until you turn it on |
| Alerts by email: scanner unhealthy, unusual growth, code change, identity change | built |
| Alerts to Teams (Logic App, webhook in Key Vault) | designed, not built |
| Merge duplicates into one | designed, not built |
| Version trimming and archiving inactive sites | proposed; an admin runs the scripts in `infra/` by hand |

Three things to know before you start:

- **"⚠ pilot" in the docs** marks behaviour Microsoft doesn't document. Measure it on 3 to 5 sites in your own tenant first; [docs/pilot.md](docs/pilot.md) says how.
- **What you need:** an Azure subscription, a Microsoft 365 tenant, and admins who can deploy to a resource group and grant two read-only application permissions ([roles](docs/deployment.md#roles)). Before the grant, the guide also asks for Microsoft Sentinel detection rules on the scanner's identity, fed by Entra's Graph activity logs, which need Entra ID P1 or P2 ([pre-consent conditions](docs/deployment.md#pre-consent-conditions)). The tools are listed in the [deployment guide](docs/deployment.md#tools).
- **Cost:** the design estimate is under €50 a month for a tenant of about 250 sites and 10 TB, at list prices ([details](docs/architecture.md#10-cost-estimate)). Your figure depends on tenant size and region.

The API claims in the docs were checked against Microsoft Learn with AI assistance. Re-read the linked pages before you rely on one.

SharePoint Manager comes with no warranty and no support: it is provided as is, under the [Apache License 2.0](LICENSE). Each organisation that deploys it is responsible for its own deployment, including its change approval, its security review and its data protection obligations.

## How it works

![The scanner reads Microsoft Graph and SharePoint REST with read-only rights and writes to state tables and a Log Analytics workspace. The dashboard reads both. Only an operator action, with the operator's own rights, changes SharePoint.](docs/images/system-overview.png)

The scanner only reads. It keeps its state in Table Storage and its history in a Log Analytics workspace, and the dashboard reads both. The one path that changes SharePoint is the optional operator action, which moves flagged files to the recycle bin with the operator's own rights.

[docs/system-diagrams.html](docs/system-diagrams.html) has the full set on one page: this overview, the scan states of a library, the checks, the data model, the operator action step by step, and the deployment steps. GitHub shows the source of an HTML file, so download it and open it in a browser. The diagrams were drawn from the code of the first public version; regenerate them when the design changes.

## Screenshots

All screenshots show the dashboard's built-in sample data for a made-up tenant.

**Overview.** Tenant storage split into current files, version history and recycle bins against the quota, what needs attention, and storage over 90 days.

![The overview: a ring of tenant storage at 91% of the quota, a needs-attention list with flagged files, duplicates, old versions and stale sites, and a 90-day storage chart.](docs/images/screenshots/overview.webp)

**Sites.** Every site with its storage, 7-day growth, share of old versions, last change and flags.

![The list of sites with storage bars, 7-day growth sparklines, version share, last change and flags such as fast growth, stale and versions.](docs/images/screenshots/sites.webp)

**Flagged files.** Very large files, files untouched for two years, files with many old versions and likely duplicates, filtered by type and site, each with a link to open it in SharePoint.

![Flagged files: a table of large video and project files with their site and library, size, last change, first seen and flags.](docs/images/screenshots/files.webp)

**Likely duplicates.** Groups of identical files, how many copies there are, where they are and the space the extra copies take.

![Likely duplicates: totals for groups, files and extra space, and a table of duplicate groups with their copies and the sites they are in.](docs/images/screenshots/duplicates.webp)

**Governance.** Sites unchanged for six months, libraries off the version standard, empty sites and very large libraries.

![Governance: tabs for stale sites, version standard, empty sites and very large libraries, with a table of stale sites and their last content change.](docs/images/screenshots/governance.webp)

## Run it for your organisation

Each organisation runs its own copy in its own Azure subscription. You work with two repositories: this one, which holds the code and is the same for everyone, and a private one of your own, which holds your organisation's values and records.

![Four files in your private deployment repository feed this repository's template, scanner package, dashboard package and commit hooks, which are deployed to a resource group, a Function App and a web app in your Azure subscription.](docs/images/two-repositories.png)

**Start with one command.** Clone this repository, then create your private repository next to it:

```bash
tools/new-deployment.sh ../contoso-spm contoso     # a new folder, and your tenant's name
```

It creates the folder as a git repository with these files, filled with placeholders, and installs the commit hooks that keep your terms out of this repository:

| File in your private repository | What it is | Where it goes |
|---|---|---|
| `infra/main.bicepparam` | your tenant, organisation name, sites, quota and alert mailbox | the parameters of [infra/main.bicep](infra/main.bicep) |
| `scanner/exceptions.json` | approved exceptions, empty to start with ([format](schemas/settings.md)) | copied into the scanner package before you publish |
| `dashboard/config.json` | locale, time zone and an optional theme ([keys](dashboard/prototype/README.md#configuration)) | added to the dashboard package by [dashboard/package.sh](dashboard/package.sh) |
| `docs/` | blank records: change request, risk register, privacy statement, local-run record, deploy checklist | your own change process |
| `internal-terms.txt` | your site names, domains and figures | read by the commit hooks in your clone of this repository |
| `README.md` | what to fill in, and the deploy commands with the right paths | for you and your colleagues |

Fill in the parameter file, then follow [docs/deployment.md](docs/deployment.md). Keep the private repository private, and push it somewhere only your organisation can read.

## Keeping your organisation's data out

Make code changes in this repository, and keep everything about your organisation in its private deployment repository: values, records, approvals, site names and figures. [tools/check-terms.sh](tools/check-terms.sh) helps. Installed as two local git hooks, it stops a commit whose files or message contain a term from your private `internal-terms.txt`. The hooks and the path to the list stay in `.git`, so the list never enters this repository. The script's header shows how to install it. A list only catches what it names, so add a term whenever a new site name or figure turns up.

## Contributing, security and licence

- To change the code, read [CONTRIBUTING.md](CONTRIBUTING.md).
- To report a vulnerability, follow [SECURITY.md](SECURITY.md); don't open a public issue.
- The project is licensed under the [Apache License 2.0](LICENSE).
