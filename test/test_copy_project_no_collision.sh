#!/bin/bash
# Verify copy-proj does not collapse outside-src_root files to basename.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
TOOL="$PROJECT_DIR/version_cmp.sh"
WORKDIR="$PROJECT_DIR/test_workspace_copy_collision"

rm -rf "$WORKDIR"
mkdir -p "$WORKDIR/project/a" "$WORKDIR/project/b" "$WORKDIR/src_root"

cat >"$WORKDIR/project/a/main.c" <<'EOF'
int from_a(void)
{
    return 1;
}
EOF

cat >"$WORKDIR/project/b/main.c" <<'EOF'
int from_b(void)
{
    return 2;
}
EOF

cat >"$WORKDIR/files.txt" <<EOF
$WORKDIR/project/a/main.c
$WORKDIR/project/b/main.c
EOF

"$TOOL" copy-proj "$WORKDIR/src_root" "$WORKDIR/files.txt" "$WORKDIR/trimmed"

copied_count=$(find "$WORKDIR/trimmed" -type f | wc -l)
test "$copied_count" -eq 2
grep -R "from_a" "$WORKDIR/trimmed" >/dev/null
grep -R "from_b" "$WORKDIR/trimmed" >/dev/null

echo "[OK] copy-proj preserves same-basename files outside src_root"
