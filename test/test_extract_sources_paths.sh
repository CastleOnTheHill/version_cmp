#!/bin/bash
# Verify extract-src resolves relative compile DB files and preserves same-basename paths.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
TOOL="$PROJECT_DIR/version_cmp.sh"
WORKDIR="$PROJECT_DIR/test_workspace_extract_paths"

rm -rf "$WORKDIR"
mkdir -p "$WORKDIR/project/a" "$WORKDIR/project/b" "$WORKDIR/project/include" "$WORKDIR/project2" "$WORKDIR/db"

cat >"$WORKDIR/project/include/shared.h" <<'EOF'
#define SHARED_VALUE 7
EOF

cat >"$WORKDIR/project/a/main.c" <<'EOF'
#include "include/shared.h"
int from_a(void) { return SHARED_VALUE; }
EOF

cat >"$WORKDIR/project/b/main.c" <<'EOF'
#include "include/shared.h"
int from_b(void) { return SHARED_VALUE + 1; }
EOF

cat >"$WORKDIR/project2/outside.c" <<'EOF'
int outside(void) { return 99; }
EOF

cat >"$WORKDIR/db/compile_commands.json" <<EOF
[
  {
    "arguments": ["/usr/bin/gcc", "-I.", "-c", "-o", "a/main.o", "a/main.c"],
    "directory": "$WORKDIR/project",
    "file": "a/main.c"
  },
  {
    "command": "/usr/bin/gcc -I. -c -o b/main.o b/main.c",
    "directory": "$WORKDIR/project",
    "file": "b/main.c"
  },
  {
    "arguments": ["/usr/bin/gcc", "-c", "-o", "outside.o", "outside.c"],
    "directory": "$WORKDIR/project2",
    "file": "outside.c"
  }
]
EOF

"$TOOL" extract-src "$WORKDIR/db/compile_commands.json" "$WORKDIR/files.txt" "$WORKDIR/project"

grep -Fx "$WORKDIR/project/a/main.c" "$WORKDIR/files.txt" >/dev/null
grep -Fx "$WORKDIR/project/b/main.c" "$WORKDIR/files.txt" >/dev/null
grep -Fx "$WORKDIR/project/include/shared.h" "$WORKDIR/files.txt" >/dev/null
if grep -F "$WORKDIR/project2/outside.c" "$WORKDIR/files.txt" >/dev/null; then
    echo "[ERROR] src_root filter kept sibling project2 file" >&2
    exit 1
fi

main_count=$(grep -c '/main\.c$' "$WORKDIR/files.txt")
test "$main_count" -eq 2

echo "[OK] extract-src resolves relative paths and preserves same-basename files"
