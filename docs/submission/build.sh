#!/bin/sh
# Build the report as PDF (for submission) and Word (for editing) from report.md.
# Needs pandoc and Google Chrome or Chromium; set CHROME to its executable if it is elsewhere.
set -eu
cd "$(dirname "$0")"
CHROME="${CHROME:-/Applications/Google Chrome.app/Contents/MacOS/Google Chrome}"
[ -x "$CHROME" ] || { echo "error: no browser at $CHROME; set CHROME" >&2; exit 1; }
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
pandoc report.md --standalone --embed-resources --css report.css -o "$work/report.html"
"$CHROME" --headless --disable-gpu --no-pdf-header-footer \
  --print-to-pdf="$PWD/report.pdf" "file://$work/report.html" 2>/dev/null
pandoc report.md -o report.docx
pages="$(grep -ac '/Type /Page$' report.pdf || true)"
echo "report.pdf ($pages pages), report.docx"
[ "$pages" -le 4 ] || { echo "error: the report is longer than 4 pages" >&2; exit 1; }
