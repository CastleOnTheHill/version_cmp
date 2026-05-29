#!/bin/bash
# Verify extract-src header collection honors CROSS_COMPILE compiler selection.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
TOOL="$PROJECT_DIR/version_cmp.sh"
WORKDIR="$PROJECT_DIR/test_workspace_extract_cross"

rm -rf "$WORKDIR"
mkdir -p "$WORKDIR/src/include" "$WORKDIR/db" "$WORKDIR/toolchain"

cat >"$WORKDIR/src/include/config.h" <<'EOF'
#define CROSS_VALUE 11
EOF

cat >"$WORKDIR/src/main.c" <<'EOF'
#include "include/config.h"
int cross_value(void) { return CROSS_VALUE; }
EOF

cat >"$WORKDIR/toolchain/aarch64-linux-gnu-gcc" <<'EOF'
#!/bin/sh
printf '%s\n' "$0 $*" >>"__LOG_FILE__"
exec gcc "$@"
EOF

sed -i "s#__LOG_FILE__#$WORKDIR/toolchain/compiler.log#g" \
    "$WORKDIR/toolchain/aarch64-linux-gnu-gcc"
chmod +x "$WORKDIR/toolchain/aarch64-linux-gnu-gcc"

cat >"$WORKDIR/db/compile_commands.json" <<EOF
[
  {
    "arguments": ["/usr/bin/gcc", "-I.", "-c", "-o", "main.o", "main.c"],
    "directory": "$WORKDIR/src",
    "file": "$WORKDIR/src/main.c"
  }
]
EOF

CROSS_COMPILE="$WORKDIR/toolchain/aarch64-linux-gnu-" \
    "$TOOL" extract-src "$WORKDIR/db/compile_commands.json" "$WORKDIR/files.txt" "$WORKDIR/src"

grep -q "aarch64-linux-gnu-gcc" "$WORKDIR/toolchain/compiler.log"
grep -Fx "$WORKDIR/src/main.c" "$WORKDIR/files.txt" >/dev/null
grep -Fx "$WORKDIR/src/include/config.h" "$WORKDIR/files.txt" >/dev/null

echo "[OK] extract-src uses CROSS_COMPILE for header collection"
