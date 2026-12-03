#!/usr/bin/env bash
# Stops a commit that would put an organisation's internal terms into the product: site names, domains, figures.
# The terms stay in the organisation's private deployment repository, never here: one extended regular expression
# per line, matched case-insensitively; lines starting with # are ignored. A list only catches what it names, so add
# a term when a new site name or figure turns up.
#
#   tools/check-terms.sh <terms-file>              the staged files (pre-commit hook)
#   tools/check-terms.sh <terms-file> <msg-file>   a commit message (commit-msg hook)
#   tools/check-terms.sh <terms-file> --all        every tracked file and the whole history: every commit
#                                                  message and every past change. Run it before sharing.
#
# Install the hooks once per clone you commit from. They live in .git, which no clone or push copies, and
# git commit --no-verify skips them, so the full check above is the one to trust before sharing:
#   git config spm.termsFile /path/to/your-deployment/internal-terms.txt
#   printf '#!/bin/sh\nexec tools/check-terms.sh "$(git config spm.termsFile)"\n' > .git/hooks/pre-commit
#   printf '#!/bin/sh\nexec tools/check-terms.sh "$(git config spm.termsFile)" "$1"\n' > .git/hooks/commit-msg
#   chmod +x .git/hooks/pre-commit .git/hooks/commit-msg
set -euo pipefail

die() { echo "check-terms: $*" >&2; exit 1; }

terms=${1:-}
[ -n "$terms" ] || die "no terms file: set it with git config spm.termsFile <path>"
[ -r "$terms" ] || die "can't read the terms file $terms"
pattern=$(grep -vE '^[[:space:]]*(#|$)' "$terms" | paste -sd'|' -)
[ -n "$pattern" ] || die "$terms holds no terms"

# -I skips binary files; -o prints only the matching term, so the report doesn't repeat the line around it.
case "${2:-}" in
  "")
    matches=$(git diff --cached --name-only --diff-filter=ACMR -z |
      while IFS= read -r -d '' file; do git show ":$file" | grep -noIiE "$pattern" | sed "s|^|$file:|" || true; done) ;;
  --all)
    files=$(git ls-files -z | xargs -0 grep -noIiE "$pattern" || true)
    # Each commit's message and diff, under a marker line, so a match can be traced to its commit.
    history=$(git log --all -p --no-color --format='@@commit %h%n%B' |
      grep -iE "^@@commit |$pattern" | awk '/^@@commit /{c=$2; next} {print "history: commit " c}' | sort -u)
    matches=$(printf '%s\n%s' "$files" "$history" | sed '/^$/d') ;;
  *)
    matches=$(grep -v '^#' "$2" | grep -noiE "$pattern" | sed 's|^|commit message:|' || true) ;;
esac

if [ -n "$matches" ]; then
  echo "$matches" >&2
  die "internal terms found (above): reword, or leave them out of the product"
fi
