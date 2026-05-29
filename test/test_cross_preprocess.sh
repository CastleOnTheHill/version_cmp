#!/bin/bash
# Minimal cross-compiler preprocess smoke test.
#
# This avoids building a large project. It creates a tiny source tree,
# a compile_commands.json that records /usr/bin/gcc, then verifies that
# preprocess uses CROSS_COMPILE to call the selected cross compiler.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
TOOL="$PROJECT_DIR/version_cmp.sh"
WORKDIR="$PROJECT_DIR/test_workspace_cross"

rm -rf "$WORKDIR"
mkdir -p "$WORKDIR/src/include" "$WORKDIR/db" "$WORKDIR/toolchain"

cat >"$WORKDIR/src/include/config.h" <<'EOF'
#define FEATURE_VALUE 42
EOF

cat >"$WORKDIR/src/main.c" <<'EOF'
#include "include/config.h"

int demo_value(void)
{
    return FEATURE_VALUE;
}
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
    "arguments": [
      "/usr/bin/gcc",
      "-I.",
      "-c",
      "-o",
      "main.o",
      "main.c"
    ],
    "directory": "$WORKDIR/src",
    "file": "$WORKDIR/src/main.c",
    "output": "$WORKDIR/src/main.o"
  }
]
EOF

CROSS_COMPILE="$WORKDIR/toolchain/aarch64-linux-gnu-" \
    "$TOOL" preprocess "$WORKDIR/src" "$WORKDIR/db/compile_commands.json" "$WORKDIR/preprocessed"

test -f "$WORKDIR/preprocessed/main.i"
grep -q "aarch64-linux-gnu-gcc" "$WORKDIR/toolchain/compiler.log"
grep -q "return 42;" "$WORKDIR/preprocessed/main.i"

echo "[OK] cross preprocess smoke test passed"
echo "Output: $WORKDIR/preprocessed/main.i"
