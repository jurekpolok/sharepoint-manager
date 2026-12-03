#!/usr/bin/env bash
# Builds the dashboard's deployment package: the backend, and the built frontend with the organisation's
# config.json in static/, plus the theme/ folder next to that config.json if there is one. Usage, from dashboard/:
#   ./package.sh <path to config.json> <output zip>
# Then: az webapp deploy -g <resource group> -n <web app> --src-path <output zip> --type zip
set -euo pipefail
config=$(cd "$(dirname "$1")" && pwd)/$(basename "$1")
out=$(cd "$(dirname "$2")" && pwd)/$(basename "$2")
here=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

# Valid JSON, and the theme files it names exist next to it (copying config.example.json keeps its theme/ paths).
python3 - "$config" <<'PY'
import json, os, sys
config = json.load(open(sys.argv[1]))
missing = [f"{key}: {config[key]}" for key in ("theme", "logo")
           if config.get(key) and not os.path.isfile(os.path.join(os.path.dirname(sys.argv[1]), config[key]))]
if missing:
    sys.exit("config.json names files that aren't next to it (" + "; ".join(missing) + "). Add them, or remove those keys.")
PY
(cd "$here/prototype" && npm ci --silent && npm run build --silent)
mkdir -p "$work/static"
cp -R "$here/prototype/dist/." "$work/static/"
cp "$config" "$work/static/config.json"
if [ -d "$(dirname "$config")/theme" ]; then cp -R "$(dirname "$config")/theme" "$work/static/theme"; fi
cp -R "$here/backend/spmdash" "$here/backend/wsgi.py" "$here/backend/requirements.txt" "$work/"
if [ "${SPM_PACKAGE_ARCHIVE_SYNC:-0}" = "1" ]; then
    dotnet publish "$here/archive-reader/ArchiveReader.csproj" -c Release -r linux-x64 --self-contained true \
        -o "$work/archive-reader"
fi
find "$work" -name __pycache__ -type d -prune -exec rm -rf {} +
rm -f "$out"
(cd "$work" && zip -qr "$out" .)
echo "Package: $out ($(du -h "$out" | cut -f1))"
(cd "$work" && shasum -a 256 "$out" | cut -d' ' -f1 | sed 's/^/SHA-256: /')
