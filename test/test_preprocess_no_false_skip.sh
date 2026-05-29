#!/bin/bash
# Verify first-run preprocessing does not skip files that share the same basename.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
TOOL="$PROJECT_DIR/version_cmp.sh"
WORKDIR="$PROJECT_DIR/test_workspace_no_false_skip"

rm -rf "$WORKDIR"
mkdir -p "$WORKDIR/project/a" "$WORKDIR/project/b" "$WORKDIR/src_root" "$WORKDIR/db"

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

cat >"$WORKDIR/db/compile_commands.json" <<EOF
[
  {
    "arguments": ["/usr/bin/gcc", "-c", "-o", "a/main.o", "a/main.c"],
    "directory": "$WORKDIR/project",
    "file": "$WORKDIR/project/a/main.c",
    "output": "$WORKDIR/project/a/main.o"
  },
  {
    "arguments": ["/usr/bin/gcc", "-c", "-o", "b/main.o", "b/main.c"],
    "directory": "$WORKDIR/project",
    "file": "$WORKDIR/project/b/main.c",
    "output": "$WORKDIR/project/b/main.o"
  }
]
EOF

output="$("$TOOL" preprocess "$WORKDIR/src_root" "$WORKDIR/db/compile_commands.json" "$WORKDIR/preprocessed" 2>&1)"
printf '%s\n' "$output"

test -f "$WORKDIR/preprocessed/a/main.i"
test -f "$WORKDIR/preprocessed/b/main.i"
printf '%s\n' "$output" | grep -q "skipped 0"

echo "[OK] no false first-run skips for same-basename files"
