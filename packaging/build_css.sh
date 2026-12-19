#!/usr/bin/env bash
# Builds the interface stylesheet (web/app.css) for both apps with the Tailwind CSS v3 standalone CLI.
# Run it after adding or changing Tailwind classes in index.html, app.js or i18n.js.
#
#   TAILWIND=/path/to/tailwindcss-linux-x64 packaging/build_css.sh
#
# Use the Tailwind v3.4.17 standalone CLI (no Node needed) from https://github.com/tailwindlabs/tailwindcss/releases/tag/v3.4.17
# and check it against that release's sha256sums.txt. CI rebuilds with the same version and fails if app.css is out of date.
set -euo pipefail

ROOT_DIR="$(cd -P "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TAILWIND="${TAILWIND:-tailwindcss}"
OUT="${ROOT_DIR}/atlauncher_app/web/app.css"

cd "${ROOT_DIR}/packaging"  # The config's content paths are relative to this folder
"${TAILWIND}" --config tailwind.config.js --input tailwind.input.css --output "${OUT}"  # Not --minify: it rounds some colors
cp -f "${OUT}" "${ROOT_DIR}/windows/atlauncher_win/web/app.css"
echo "Built ${OUT} and its Windows copy ($(wc -c < "${OUT}") bytes)"
