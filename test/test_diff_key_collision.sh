#!/bin/bash
# Verify HTML diff report uses unique internal keys for collision-prone paths.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
TOOL="$PROJECT_DIR/version_cmp.sh"
WORKDIR="$PROJECT_DIR/test_workspace_diff_key_collision"

rm -rf "$WORKDIR"
mkdir -p "$WORKDIR/a" "$WORKDIR/b"

cat >"$WORKDIR/a/a-b.c" <<'EOF'
int dash(void) { return 1; }
EOF
cat >"$WORKDIR/b/a-b.c" <<'EOF'
int dash(void) { return 2; }
EOF

cat >"$WORKDIR/a/a_b.c" <<'EOF'
int underscore(void) { return 3; }
EOF
cat >"$WORKDIR/b/a_b.c" <<'EOF'
int underscore(void) { return 4; }
EOF

"$TOOL" diff "$WORKDIR/a" "$WORKDIR/b" "$WORKDIR/report.html"

REPORT="$WORKDIR/report.html" DETAIL_DIR="$WORKDIR/report_chunks" python3 <<'PY'
import json
import os
import re
import sys

with open(os.environ["REPORT"], "r", encoding="utf-8") as f:
    html = f.read()

match = re.search(r"const files = (\[.*?\]);", html, re.S)
if not match:
    print("[ERROR] files metadata not found", file=sys.stderr)
    sys.exit(1)

info = json.loads(match.group(1))
paths = sorted(item["path"] for item in info)
if paths != ["a-b.c", "a_b.c"]:
    print(f"[ERROR] unexpected metadata paths: {paths}", file=sys.stderr)
    sys.exit(1)

keys = sorted(item["key"] for item in info)
if keys != ["f0", "f1"]:
    print(f"[ERROR] unexpected keys: {keys}", file=sys.stderr)
    sys.exit(1)

for item in info:
    detail_path = os.path.join(os.environ["DETAIL_DIR"], item["detail"])
    if not os.path.isfile(detail_path):
        print(f"[ERROR] missing detail file: {detail_path}", file=sys.stderr)
        sys.exit(1)
    with open(detail_path, "r", encoding="utf-8") as f:
        detail = f.read()
    if item["path"] not in detail:
        print(f"[ERROR] detail does not contain displayed path: {item['path']}", file=sys.stderr)
        sys.exit(1)

if "return 2" in html or "return 4" in html:
    print("[ERROR] main report should not embed full diff content", file=sys.stderr)
    sys.exit(1)

if 'id="search"' not in html or 'id="exclude"' not in html or "new RegExp" not in html:
    print("[ERROR] main report is missing regex search/exclude controls", file=sys.stderr)
    sys.exit(1)
PY

echo "[OK] diff report keeps collision-prone files distinct"
