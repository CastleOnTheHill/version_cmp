#!/bin/bash
# Lightweight smoke tests for all subcommands.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
TOOL="$PROJECT_DIR/version_cmp.sh"
WORKDIR="$PROJECT_DIR/test_workspace_smoke"

bash "$SCRIPT_DIR/test_extract_sources_paths.sh"
bash "$SCRIPT_DIR/test_extract_sources_cross.sh"
bash "$SCRIPT_DIR/test_copy_project_no_collision.sh"
bash "$SCRIPT_DIR/test_preprocess_no_false_skip.sh"
bash "$SCRIPT_DIR/test_cross_preprocess.sh"
bash "$SCRIPT_DIR/test_diff_key_collision.sh"
bash "$SCRIPT_DIR/test_git_blame.sh"

rm -rf "$WORKDIR"
mkdir -p "$WORKDIR/a" "$WORKDIR/b"

cat >"$WORKDIR/a/demo.c" <<'EOF'
int demo(void) { return 1; }
EOF
cat >"$WORKDIR/b/demo.c" <<'EOF'
int demo(void) { return 2; }
EOF

"$TOOL" diff-md "$WORKDIR/a" "$WORKDIR/b" "$WORKDIR/report.md"
test -s "$WORKDIR/report.md"
test -d "$WORKDIR/report_files"
test -s "$WORKDIR/report_files/f0.md"

if command -v bear >/dev/null 2>&1; then
    mkdir -p "$WORKDIR/gen"
    cat >"$WORKDIR/gen/main.c" <<'EOF'
int main(void) { return 0; }
EOF
    (
        cd "$WORKDIR/gen"
        "$TOOL" gen-db "gcc -c main.c -o main.o" "$WORKDIR/db"
    )
    test -s "$WORKDIR/db/compile_commands.json"
else
    echo "[SKIP] bear not found; skipping gen-db smoke"
fi

echo "[OK] lightweight smoke tests passed"
