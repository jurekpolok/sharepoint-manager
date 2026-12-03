# How SharePoint Manager works {#spm-system}

A scanner with read-only rights reads SharePoint on a timer and stores what it finds. A dashboard shows those results to a named group. The only path that changes SharePoint is an optional **operator action**, which runs with the operator's own rights.

- The scanner's identity holds two read permissions, and its HTTP client refuses every request that is not an allow-listed GET.[](source:guard)
- Scan state lives in Table Storage, and history lives in Log Analytics; the dashboard can read only the tables it shows.[](source:dashrole)
- An operator action moves files to the site's recycle bin and never deletes them permanently.[](source:actions)
- One Bicep template deploys everything, and each optional part is switched on by one parameter.[](source:bicep)

@answer scope="Code and Bicep at commit 343f8fc · dashboard views and admin scripts not drawn"
@meta locale=en repo_url=https://github.com/jurekpolok/sharepoint-manager.git repo_revision=343f8fcdf93e98e0e824c2de3c2def97324b942f
@source guard title="Read-only HTTP client" path=scanner/spm/http.py lines=239:271
@source dashrole title="Dashboard data roles" path=infra/modules/dashboard.bicep lines=199:226
@source actions title="Operator actions" path=dashboard/backend/spmdash/actions.py lines=1:17
@source bicep title="Infrastructure template" path=infra/main.bicep lines=1:16
@source checks title="Requested checks" path=docs/architecture.md lines=56:68
@source runs title="Hourly and daily runs" path=scanner/spm/runs.py lines=99:103
@source daily title="Daily run" path=scanner/spm/runs.py lines=293:356
@source deploy title="Deployment guide" path=docs/deployment.md lines=72:192
@source dashdeploy title="Dashboard and operator set-up" path=docs/deployment.md lines=254:349

## What are the parts, and who can reach what? {#panel-parts}

@diagram architecture id=system-overview source=overview.architecture.json title="Parts, identities and data paths"

@callout level=note title="Not in the template yet"
| The design documents describe a Logic App, a Teams webhook and a Key Vault for alerts. The Bicep template does not create them, so alerts go out by email only. |

## What does each scanner run do? {#panel-runs}

Both runs take the same lease first, so only one runs at a time. A run that cannot take the lease logs `Skipped` and ends.[](source:runs)

| Run | Default schedule (UTC) | Work |
| --- | --- | --- |
| Hourly | 5 minutes past each hour | Finds new sites, samples storage per site, reads changes per library, writes change summaries and file events |
| Daily | 02:30 | Reads storage of every site, runs the site checks, refreshes duplicates and version-heavy files, writes the findings snapshot and the tenant row |

Each run has a time budget. When it runs out, the scanner saves its cursors and the next run continues from them.[](source:daily)

## What happens to one document library? {#panel-library}

@diagram lifecycle id=library-scan source=library-scan.lifecycle.json title="Scan states of one document library"

## Which checks does it run? {#panel-checks}

All thresholds are settings. The table gives the defaults from the design document.[](source:checks)

| Check | Rule | How often |
| --- | --- | --- |
| Very large files | Size of 2 GiB or more | Hourly |
| Files that likely do not belong | Extension in a category: video, raw audio, disk image, archive, mailbox, executable | Hourly |
| Likely duplicates | Same hash and same size in two or more places, files of 50 MB or more | Daily |
| Storage and growth per site | SharePoint's own storage figure per site, sampled each hour | Hourly |
| New, deleted and large uploads | Counts and bytes per library and category; a row per flagged file | Hourly |
| Stale sites | No content change for 6 months | Daily |
| Version limit differs from the standard | Versioning off, a limit other than 10, or an automatic policy | Daily |
| Version-heavy files | Old versions of one large file take 2 GiB or more | Daily |
| Recycle bins | Items, bytes and oldest item per stage, or one size figure when stages cannot be read | Daily |
| Unusual growth | A site grew far more in a day than its own last weeks, and at least 5 GiB | Daily |
| Tenant storage against quota | Sum of every site against the configured quota | Daily |

## Where is the data kept? {#panel-data}

@diagram erd id=data-model source=data-model.erd.json title="State tables and log tables"

@callout level=note title="File names"
| Names and links exist only for flagged files. The item index never holds a name. |
| With `SPM_FILE_NAMES_IN_LOGS=false`, Log Analytics holds ids only and the dashboard reads names from `spmfindings`. |

## How does an operator move a file? {#panel-operator}

@diagram sequence id=operator-action source=operator-action.sequence.json title="Move flagged files to the recycle bin"

## How is it deployed? {#panel-deployment}

You work with two repositories: this product, and a private one that holds your organisation's values. `tools/new-deployment.sh` creates the private one with every file in place.

@image id=two-repositories path=two-repositories.png alt="Four files in a private deployment repository feed the product's template, scanner package, dashboard package and commit hooks, which are deployed to Azure." caption="Which of your files goes where"

Steps 1 to 6 are required. The rest are optional and reuse step 2 with one more parameter set.[](source:deploy)

@steps id=deploy-steps
| step-params | 1. Parameter file | Run `tools/new-deployment.sh` to create your private deployment repository, then fill in `infra/main.bicepparam`. |
| step-bicep | 2. Deploy Bicep | Run what-if, then `az deployment group create` with `infra/main.bicep`. |
| step-lock | 3. Lock the group | Add a `CanNotDelete` lock and check that basic-auth publishing is off. |
| step-grant | 4. Grant permissions | Meet the pre-consent conditions first. One admin runs `infra/grant-permissions.ps1` and a second admin verifies it. |
| step-publish | 5. Publish the scanner | Run `func azure functionapp publish` from `scanner/`. |
| step-results | 6. Read the first results | Query the run log in the workspace after the first hourly run. |
| step-alerts | 7. Turn on alerts | After the first `Succeeded` run, set `alertEmail` and deploy again. |
| step-dashboard | 8. Dashboard | Create the app registration, give one group the reader role, deploy with `dashboardClientId`, then publish with `dashboard/package.sh`. |
| step-operator | 9. Operator actions | Create the operator app registration, deploy with `operatorClientId`, add the federated credential, then set `actions` to true in `config.json`. |

Steps 8 and 9 are in the dashboard part of the guide.[](source:dashdeploy)

- [ ] `curl` to `/api/sites` without signing in answers 401
- [ ] A member of the reader group sees the dashboard, and someone outside it does not
- [ ] The run log has a `Succeeded` row within 3 hours
- [ ] After a test move, `SPM_Actions_CL` has a `Requested` row and a `Moved` row
