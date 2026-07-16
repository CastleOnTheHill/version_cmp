#!/bin/bash
# Verify compact blame capture and HTML hover metadata.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
TOOL="$PROJECT_DIR/version_cmp.sh"
WORKDIR="$PROJECT_DIR/test_workspace_git_blame"

rm -rf "$WORKDIR"
mkdir -p "$WORKDIR/repo/src" "$WORKDIR/repo/nested" "$WORKDIR/external"

git -C "$WORKDIR/repo" init -q
git -C "$WORKDIR/repo" config user.name "Test Author"
git -C "$WORKDIR/repo" config user.email "author@example.com"
git -C "$WORKDIR/repo" remote add origin git@gitlab.com:example/project.git

cat >"$WORKDIR/repo/src/demo.c" <<'EOF'
int first(void) { return 1; }
int second(void) { return 2; }
int third(void) { return 3; }
EOF
: >"$WORKDIR/repo/src/empty.h"
cat >"$WORKDIR/repo/src/untracked.h" <<'EOF'
#define UNTRACKED 1
EOF
git -C "$WORKDIR/repo" add src/demo.c src/empty.h
git -C "$WORKDIR/repo" commit -qm "initial"

git -C "$WORKDIR/repo/nested" init -q
git -C "$WORKDIR/repo/nested" config user.name "Nested Author"
git -C "$WORKDIR/repo/nested" config user.email "nested@example.com"
cat >"$WORKDIR/repo/nested/sub.c" <<'EOF'
int nested(void) { return 1; }
EOF
git -C "$WORKDIR/repo/nested" add sub.c
git -C "$WORKDIR/repo/nested" commit -qm "nested initial"

git -C "$WORKDIR/external" init -q
git -C "$WORKDIR/external" config user.name "External Author"
git -C "$WORKDIR/external" config user.email "external@example.com"
cat >"$WORKDIR/external/outside.h" <<'EOF'
#define OUTSIDE 1
EOF
git -C "$WORKDIR/external" add outside.h
git -C "$WORKDIR/external" commit -qm "external initial"

cat >"$WORKDIR/files.txt" <<EOF
$WORKDIR/repo/src/demo.c
$WORKDIR/repo/src/empty.h
$WORKDIR/repo/src/untracked.h
$WORKDIR/repo/nested/sub.c
$WORKDIR/external/outside.h
EOF

"$TOOL" copy-proj "$WORKDIR/repo" "$WORKDIR/files.txt" "$WORKDIR/a"

sed -i 's/return 2/return 20/' "$WORKDIR/repo/src/demo.c"
git -C "$WORKDIR/repo" add src/demo.c
git -C "$WORKDIR/repo" commit -qm "update </script>"
sed -i 's/return 3/return 30/' "$WORKDIR/repo/src/demo.c"

"$TOOL" copy-proj "$WORKDIR/repo" "$WORKDIR/files.txt" "$WORKDIR/b"
"$TOOL" diff "$WORKDIR/a" "$WORKDIR/b" "$WORKDIR/report.html"
"$TOOL" diff-md "$WORKDIR/a" "$WORKDIR/b" "$WORKDIR/report.md"

WORKDIR="$WORKDIR" python3 <<'PY'
import json
import os
import re
import sqlite3
import sys

root = os.environ["WORKDIR"]

for side in ("a", "b"):
    project = os.path.join(root, side)
    db_path = os.path.join(project, ".version_cmp", "blame.sqlite3")
    if not os.path.isfile(db_path):
        raise SystemExit(f"missing blame database for {side}")
    if any(name == ".git" for _, dirs, _ in os.walk(project) for name in dirs):
        raise SystemExit(f"copied .git directory found in {side}")

conn_a = sqlite3.connect(os.path.join(root, "a", ".version_cmp", "blame.sqlite3"))
paths_a = {row[0] for row in conn_a.execute("SELECT path FROM files")}
expected = {"src/demo.c", "src/empty.h", "nested/sub.c"}
if paths_a != expected:
    raise SystemExit(f"unexpected captured paths: {paths_a}")
if conn_a.execute("SELECT count(*) FROM repositories").fetchone()[0] != 2:
    raise SystemExit("nested repository was not captured independently")
if conn_a.execute(
    "SELECT count(*) FROM blame_ranges WHERE file_path='src/demo.c'"
).fetchone()[0] != 1:
    raise SystemExit("contiguous initial blame was not range-compressed")

conn_b = sqlite3.connect(os.path.join(root, "b", ".version_cmp", "blame.sqlite3"))
kinds = {row[0] for row in conn_b.execute("SELECT kind FROM commits")}
if not {"commit", "uncommitted"}.issubset(kinds):
    raise SystemExit(f"committed/dirty blame kinds missing: {kinds}")

with open(os.path.join(root, "report.html"), encoding="utf-8") as f:
    index_html = f.read()
if '"path": ".version_cmp' in index_html or '"path":".version_cmp' in index_html:
    raise SystemExit("metadata directory leaked into HTML file list")

with open(os.path.join(root, "report_chunks", "f0.html"), encoding="utf-8") as f:
    detail = f.read()
match = re.search(
    r'<script id="blame-data" type="application/json">(.*?)</script>', detail, re.S
)
if not match:
    raise SystemExit("blame payload missing from HTML detail")
payload = json.loads(match.group(1))
commits = payload["commits"]
if not any(item["kind"] == "uncommitted" for item in commits):
    raise SystemExit("dirty line blame missing from HTML")
if not any(item["summary"] == "update </script>" for item in commits):
    raise SystemExit("commit summary did not round-trip through safe JSON")
if "update </script>" in match.group(1):
    raise SystemExit("unsafe literal closing script tag embedded in HTML")
urls = [item["url"] for item in commits if item["url"]]
if not urls or not all(url.startswith("https://gitlab.com/example/project/-/commit/") for url in urls):
    raise SystemExit(f"unexpected automatic commit URLs: {urls}")
if "showBlame" not in detail or 'class="diff-line' not in detail or "has-blame" not in detail:
    raise SystemExit("interactive blame tooltip markup is missing")

with open(os.path.join(root, "report.md"), encoding="utf-8") as f:
    report_md = f.read()
if ".version_cmp" in report_md:
    raise SystemExit("metadata directory leaked into Markdown report")
PY

sed -i 's/return 1/return 101/' "$WORKDIR/a/src/demo.c"
sed -i 's/return 1/return 102/' "$WORKDIR/b/src/demo.c"
stale_output=$("$TOOL" diff "$WORKDIR/a" "$WORKDIR/b" "$WORKDIR/stale.html" 2>&1)
grep -q "Ignoring stale blame metadata" <<<"$stale_output"
WORKDIR="$WORKDIR" python3 <<'PY'
import json
import os
import re

path = os.path.join(os.environ["WORKDIR"], "stale_chunks", "f0.html")
with open(path, encoding="utf-8") as f:
    detail = f.read()
match = re.search(r'<script id="blame-data" type="application/json">(.*?)</script>', detail, re.S)
payload = json.loads(match.group(1))
if payload["commits"] or payload["records"]:
    raise SystemExit("stale blame metadata was embedded in HTML")
PY

if "$TOOL" copy-proj --commit-url-template '{unknown}' \
    "$WORKDIR/repo" "$WORKDIR/files.txt" "$WORKDIR/invalid" >/dev/null 2>&1; then
    echo "[ERROR] invalid commit URL template was accepted" >&2
    exit 1
fi

"$TOOL" copy-proj \
    --commit-url-template '{remote}/changes/{commit}' \
    "$WORKDIR/repo" "$WORKDIR/files.txt" "$WORKDIR/template"
WORKDIR="$WORKDIR" python3 <<'PY'
import os
import sqlite3

db = os.path.join(os.environ["WORKDIR"], "template", ".version_cmp", "blame.sqlite3")
conn = sqlite3.connect(db)
templates = {row[0] for row in conn.execute("SELECT commit_url_template FROM repositories")}
if templates != {"{remote}/changes/{commit}"}:
    raise SystemExit(f"custom URL template was not stored: {templates}")
PY

"$TOOL" copy-proj --no-blame "$WORKDIR/repo" "$WORKDIR/files.txt" "$WORKDIR/template"
test ! -e "$WORKDIR/template/.version_cmp/blame.sqlite3"

echo "[OK] compact Git blame metadata and HTML hover verified"
