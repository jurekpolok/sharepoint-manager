#!/usr/bin/env bash
# Creates your organisation's private deployment repository next to this product, with every file a deployment
# needs already in place and filled with placeholders:
#
#   tools/new-deployment.sh <new-directory> [tenant]
#
#   <new-directory>  where the deployment repository goes, outside this repository, e.g. ../contoso-spm
#   [tenant]         your tenant's name, the first part of <tenant>.sharepoint.com. With it, the parameter file gets
#                    your tenant host, the name becomes the first entry of internal-terms.txt, and the commit hooks
#                    that keep your terms out of this product are installed in this clone (if it has none yet).
#
# It writes nothing into this repository's tracked files. The new repository holds your organisation's values, so
# keep it private. The README it creates lists what to fill in and the commands to deploy.
set -euo pipefail

die() { echo "new-deployment: $*" >&2; exit 1; }

target=${1:-}
tenant=${2:-}
[ -n "$target" ] || die "usage: tools/new-deployment.sh <new-directory> [tenant]"
[ -z "$tenant" ] || [[ "$tenant" =~ ^[A-Za-z0-9][A-Za-z0-9-]{0,62}$ ]] || die "the tenant is the first part of <tenant>.sharepoint.com: letters, digits and hyphens"

product=$(cd "$(dirname "$0")/.." && pwd)
[ -f "$product/infra/main.bicep" ] || die "can't find infra/main.bicep next to this script"
if [ -e "$target" ]; then
  [ -d "$target" ] && [ -z "$(ls -A "$target")" ] || die "$target exists and is not an empty directory"
fi
mkdir -p "$target"
target=$(cd "$target" && pwd)
case "$target/" in
  "$product"/*) rmdir "$target" 2>/dev/null || true; die "the deployment repository must be outside the product ($product)" ;;
esac

# The product as seen from the new repository, so its files and commands keep working when both folders move together.
rel=$(python3 -c 'import os,sys; print(os.path.relpath(sys.argv[1], sys.argv[2]))' "$product" "$target")
rel_infra=$(python3 -c 'import os,sys; print(os.path.relpath(sys.argv[1], sys.argv[2]))' "$product/infra/main.bicep" "$target/infra")

mkdir -p "$target/infra" "$target/scanner" "$target/dashboard" "$target/docs"

# -- infra/main.bicepparam: the example, pointed at the product's template, with exceptions switched on
sed -e "s|^using './main.bicep'|using '$rel_infra'|" \
    -e "s|^param exceptionsFile = ''|param exceptionsFile = 'exceptions.json'|" \
    "$product/infra/main.example.bicepparam" > "$target/infra/main.bicepparam"
if [ -n "$tenant" ]; then
  sed -i.bak -e "s|^param tenantHost = 'contoso.sharepoint.com'|param tenantHost = '$tenant.sharepoint.com'|" "$target/infra/main.bicepparam"
  rm -f "$target/infra/main.bicepparam.bak"
fi

# -- scanner/exceptions.json: no approved exceptions yet (format: schemas/settings.md in the product)
printf '{\n  "exceptions": []\n}\n' > "$target/scanner/exceptions.json"

# -- dashboard/config.json: live data, neutral theme. Add a theme/ folder next to it for your own look.
cat > "$target/dashboard/config.json" <<'JSON'
{
  "dataSource": "api",
  "locale": "en-GB",
  "timeZone": "Europe/London"
}
JSON

# -- docs/: blank records to fill in
# They sit one level up from where they were, next to each other, so their relative links are rewritten to point into
# the product ("$rel" from the new repository's root) or at each other.
python3 - "$product" "$target" "$rel" <<'PY'
import glob, os, re, sys
product, target, rel = sys.argv[1:]
link = re.compile(r"\]\((?!https?:|#|mailto:)([^)]+)\)")
def copy(source, product_dir):
    def fix(m):
        path = m.group(1)
        if path.startswith("templates/"):  # a template, now next to this file
            return f"]({path[len('templates/'):]})"
        resolved = os.path.normpath(os.path.join(product_dir, path))
        if os.path.dirname(resolved) == os.path.join("docs", "templates"):
            return f"]({os.path.basename(resolved)})"
        return f"](../{rel}/{resolved})"
    text = link.sub(fix, open(source, encoding="utf-8").read())
    with open(os.path.join(target, "docs", os.path.basename(source)), "w", encoding="utf-8") as out:
        out.write(text)
for source in sorted(glob.glob(os.path.join(product, "docs", "templates", "*.md"))):
    copy(source, os.path.join("docs", "templates"))
copy(os.path.join(product, "docs", "deploy-checklist.md"), "docs")
PY

# -- internal-terms.txt: what must never reach the product
{
  echo "# Terms that must never appear in the product repository: your tenant name, site names, domains, figures."
  echo "# One extended regular expression per line, matched case-insensitively. Lines starting with # are ignored."
  echo "# Add a term whenever a new site name or figure turns up: the check only catches what this list names."
  [ -z "$tenant" ] || echo "$tenant"
} > "$target/internal-terms.txt"

printf '.DS_Store\n*.zip\n' > "$target/.gitignore"

cat > "$target/README.md" <<EOF
# SharePoint Manager: our deployment

This private repository holds our organisation's configuration and records for SharePoint Manager. The product's
code is in \`$rel\`. Make code changes there, never here, and never copy anything from here into the product.

## What is here

| File | What it is | What to do |
|---|---|---|
| \`infra/main.bicepparam\` | the parameters of the product's \`infra/main.bicep\` | fill in \`organisation\`, \`tenantHost\` and \`siteAllowlist\` (3 to 5 pilot sites) |
| \`scanner/exceptions.json\` | approved exceptions; empty to start with | add entries only through a reviewed change (format: the product's \`schemas/settings.md\`) |
| \`dashboard/config.json\` | the dashboard's settings | set \`locale\` and \`timeZone\`; add a \`theme/\` folder next to it for your own look |
| \`docs/\` | blank records: change request, risk register, privacy statement, local-run record, deploy checklist | fill them in as your change process asks |
| \`internal-terms.txt\` | terms that must never reach the product | add your site names, domains and figures |

Nothing here is a secret, but all of it is about our organisation: keep this repository private.

## Deploy

The full guide, with the roles each step needs and the checks before the permission grant, is the product's
\`docs/deployment.md\`. The commands below are the short form, run from this folder.

\`\`\`bash
# 1. Infrastructure: preview, then deploy
az deployment group what-if --resource-group rg-spm --template-file $rel/infra/main.bicep --parameters infra/main.bicepparam
az deployment group create  --resource-group rg-spm --name spm-infra --template-file $rel/infra/main.bicep --parameters infra/main.bicepparam

# 2. Lock the group, then grant the two read permissions (four-eyes): steps 3 and 4 of the guide

# 3. Scanner: copy our exceptions in, then publish
cp scanner/exceptions.json $rel/scanner/exceptions.json
(cd $rel/scanner && func azure functionapp publish <function app name> --python)

# 4. Dashboard (optional, after step 8 of the guide): build with our config, then deploy
$rel/dashboard/package.sh dashboard/config.json /tmp/spm-dashboard.zip
az webapp deploy -g rg-spm -n <web app name> --src-path /tmp/spm-dashboard.zip --type zip
\`\`\`

The copy of \`exceptions.json\` in the product's \`scanner/\` folder must not be committed there. Add
\`scanner/exceptions.json\` to the product clone's \`.git/info/exclude\`.

## Keep our terms out of the product

Once per clone of the product that someone commits from:

\`\`\`bash
cd $rel
git config spm.termsFile "\$(cd - >/dev/null && pwd)/internal-terms.txt"
printf '#!/bin/sh\nexec tools/check-terms.sh "\$(git config spm.termsFile)"\n' > .git/hooks/pre-commit
printf '#!/bin/sh\nexec tools/check-terms.sh "\$(git config spm.termsFile)" "\$1"\n' > .git/hooks/commit-msg
chmod +x .git/hooks/pre-commit .git/hooks/commit-msg
\`\`\`

The list must hold at least one term, or the hooks stop every commit.
EOF

git -C "$target" init -q

# -- the hooks in this product clone: only with a term to check, and never over existing hooks or settings
hooks="not installed: run the commands in the new README once internal-terms.txt holds a term"
if [ -n "$tenant" ] && git -C "$product" rev-parse --git-dir >/dev/null 2>&1; then
  hookdir=$(cd "$product" && cd "$(git rev-parse --git-path hooks)" && pwd)
  if [ -n "$(git -C "$product" config spm.termsFile || true)" ] || [ -e "$hookdir/pre-commit" ] || [ -e "$hookdir/commit-msg" ]; then
    hooks="left as they are: this clone already has commit hooks or a terms file set"
  else
    git -C "$product" config spm.termsFile "$target/internal-terms.txt"
    printf '#!/bin/sh\nexec tools/check-terms.sh "$(git config spm.termsFile)"\n' > "$hookdir/pre-commit"
    printf '#!/bin/sh\nexec tools/check-terms.sh "$(git config spm.termsFile)" "$1"\n' > "$hookdir/commit-msg"
    chmod +x "$hookdir/pre-commit" "$hookdir/commit-msg"
    # The copy of exceptions.json that a publish needs in scanner/ must never be committed to the product.
    exclude="$hookdir/../info/exclude"
    mkdir -p "$hookdir/../info"
    grep -qxF 'scanner/exceptions.json' "$exclude" 2>/dev/null || echo 'scanner/exceptions.json' >> "$exclude"
    hooks="installed in $product, reading $target/internal-terms.txt"
  fi
fi

cat <<EOF
Created $target

  infra/main.bicepparam     fill in organisation, tenantHost and siteAllowlist
  scanner/exceptions.json   empty: no approved exceptions yet
  dashboard/config.json     set locale and timeZone
  docs/                     blank records to fill in
  internal-terms.txt        add your site names, domains and figures
  README.md                 what each file is, and the commands to deploy

Commit hooks: $hooks

Next: open $target/README.md, then follow docs/deployment.md.
EOF
