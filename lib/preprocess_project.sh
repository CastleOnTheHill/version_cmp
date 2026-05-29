#!/bin/bash
# preprocess_project.sh - generate a preprocessed .i project from compile_commands.json.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/common.sh"

usage() {
    echo "Usage: preprocess_project.sh <src_root> <compile_db> <dst_dir>"
    echo "  src_root:   source project root"
    echo "  compile_db: compile_commands.json path"
    echo "  dst_dir:    output preprocessed project dir"
    echo "  env:        PREPROCESS_CC=<compiler> or CROSS_COMPILE=<prefix>"
}

main() {
    if [[ $# -lt 3 ]]; then
        usage
        exit 1
    fi

    local src_root="$1"
    local compile_db="$2"
    local dst_dir="$3"

    src_root=$(abs_path "$src_root")
    compile_db=$(abs_path "$compile_db")

    check_dir "$src_root"
    check_file "$compile_db"

    mkd "$dst_dir"
    dst_dir=$(abs_path "$dst_dir")

    log_info "Start generating preprocessed project..."
    log_info "Source root: $src_root"
    log_info "Compile DB:  $compile_db"
    log_info "Output dir:  $dst_dir"
    if [[ -n "${PREPROCESS_CC:-}" ]]; then
        log_info "Preprocess compiler override: $PREPROCESS_CC"
    elif [[ -n "${CROSS_COMPILE:-}" ]]; then
        log_info "Cross compile prefix: $CROSS_COMPILE"
    fi

    python3 <<PYEOF
import json
import os
import shlex
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed

src_root = "$src_root"
compile_db = "$compile_db"
dst_dir = "$dst_dir"
preprocess_cc = os.environ.get("PREPROCESS_CC", "").strip()
cross_compile = os.environ.get("CROSS_COMPILE", "").strip()

SOURCE_EXTS = {'.c', '.cpp', '.cc', '.cxx', '.s', '.S'}

def parse_command(entry):
    if 'arguments' in entry:
        return entry['arguments']
    if 'command' in entry:
        cmd = entry['command']
        if isinstance(cmd, list):
            return cmd
        return shlex.split(cmd)
    return []

def select_preprocess_compiler(orig_compiler):
    if preprocess_cc:
        return preprocess_cc

    if cross_compile:
        compiler_name = os.path.basename(orig_compiler)
        if compiler_name in ("gcc", "cc"):
            return cross_compile + "gcc"
        if compiler_name in ("g++", "c++"):
            return cross_compile + "g++"
        if compiler_name == "clang":
            return cross_compile + "clang"
        if compiler_name == "clang++":
            return cross_compile + "clang++"

    return orig_compiler

def is_under(path, root):
    path = os.path.abspath(path)
    root = os.path.abspath(root)
    try:
        return os.path.commonpath([path, root]) == root
    except ValueError:
        return False

def output_rel_path(src_file, entry_dir):
    if is_under(src_file, src_root):
        return os.path.relpath(src_file, src_root)

    if entry_dir and is_under(src_file, entry_dir):
        return os.path.relpath(src_file, entry_dir)

    drive, tail = os.path.splitdrive(os.path.abspath(src_file))
    tail = tail.strip(os.sep)
    if drive:
        drive = drive.rstrip(":").replace(os.sep, "_")
        return os.path.join("__external__", drive, tail)
    return os.path.join("__external__", tail)

def build_preprocess_command(src_file, orig_cmd, dst_file):
    if not orig_cmd:
        return None

    compiler = select_preprocess_compiler(orig_cmd[0])
    new_cmd = [compiler, '-E', '-P']
    src_basename = os.path.basename(src_file)

    i = 1
    while i < len(orig_cmd):
        arg = orig_cmd[i]
        if arg == '-c':
            i += 1
            continue
        if arg == '-o':
            i += 2
            continue
        if arg.startswith('-o'):
            i += 1
            continue
        # Skip the original input file to avoid passing it twice.
        if arg == src_file or arg == src_basename or os.path.basename(arg) == src_basename:
            i += 1
            continue
        new_cmd.append(arg)
        i += 1

    new_cmd.append(src_file)
    new_cmd.extend(['-o', dst_file])
    return new_cmd

def preprocess_one(entry):
    src_file = entry.get('file', '')
    if not src_file:
        return None, "missing file"

    cwd = os.path.abspath(entry.get('directory', src_root))
    if os.path.isabs(src_file):
        src_file = os.path.abspath(src_file)
    else:
        src_file = os.path.abspath(os.path.join(cwd, src_file))

    ext = os.path.splitext(src_file)[1].lower()
    if ext not in SOURCE_EXTS:
        return None, "not source"

    rel_path = output_rel_path(src_file, cwd)
    dst_file = os.path.join(dst_dir, os.path.splitext(rel_path)[0] + '.i')
    os.makedirs(os.path.dirname(dst_file), exist_ok=True)

    if os.path.exists(dst_file):
        src_mtime = os.path.getmtime(src_file)
        dst_mtime = os.path.getmtime(dst_file)
        if dst_mtime > src_mtime:
            return src_file, "skipped"

    orig_cmd = parse_command(entry)
    cmd = build_preprocess_command(src_file, orig_cmd, dst_file)
    if not cmd:
        return src_file, "no command"

    try:
        result = subprocess.run(
            cmd, cwd=cwd, capture_output=True, text=True, timeout=60
        )
        if result.returncode == 0:
            return src_file, "ok"

        err_file = dst_file + '.err'
        with open(err_file, 'w', encoding='utf-8') as f:
            f.write(f"Command: {' '.join(shlex.quote(part) for part in cmd)}\n")
            f.write(f"Return code: {result.returncode}\n")
            if result.stdout:
                f.write("\n[stdout]\n")
                f.write(result.stdout)
            if result.stderr:
                f.write("\n[stderr]\n")
                f.write(result.stderr)
        return src_file, f"failed({result.returncode})"
    except Exception as e:
        return src_file, f"exception({e})"

try:
    with open(compile_db, 'r', encoding='utf-8') as f:
        data = json.load(f)
except Exception as e:
    print(f"[ERROR] Failed to parse JSON: {e}", file=sys.stderr)
    sys.exit(1)

if not isinstance(data, list):
    print("[ERROR] compile_commands.json must be a list", file=sys.stderr)
    sys.exit(1)

ok_count = 0
fail_count = 0
skip_count = 0

max_workers = min(8, os.cpu_count() or 4)
with ThreadPoolExecutor(max_workers=max_workers) as executor:
    futures = {executor.submit(preprocess_one, e): e for e in data}
    for future in as_completed(futures):
        src, status = future.result()
        if status == "ok":
            ok_count += 1
        elif status == "skipped":
            skip_count += 1
        elif status in ("not source", "missing file", "no command"):
            pass
        else:
            fail_count += 1
            print(f"[WARN] Preprocess failed [{status}]: {src}", file=sys.stderr)

print(f"[OK] Preprocess completed: ok {ok_count}, skipped {skip_count}, failed {fail_count}")
PYEOF

    log_ok "Preprocessed project generated at: $dst_dir"
}

main "$@"
