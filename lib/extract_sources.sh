#!/bin/bash
# extract_sources.sh - extract source files and header dependencies from compile_commands.json.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/common.sh"

usage() {
    echo "Usage: extract_sources.sh <compile_db> <output_list> [src_root]"
    echo "  compile_db:  compile_commands.json path"
    echo "  output_list: output file list path"
    echo "  src_root:    optional project root used to keep only in-project files"
}

main() {
    if [[ $# -lt 2 ]]; then
        usage
        exit 1
    fi

    local compile_db="$1"
    local output_list="$2"
    local src_root="${3:-}"

    check_file "$compile_db"

    compile_db=$(abs_path "$compile_db")
    output_list=$(abs_path "$output_list")
    if [[ -n "$src_root" ]]; then
        src_root=$(abs_path "$src_root")
    fi

    log_info "Extracting sources and header dependencies..."
    log_info "Compile DB:  $compile_db"
    log_info "Output list: $output_list"
    [[ -n "$src_root" ]] && log_info "Source root: $src_root"

    python3 <<PYEOF
import json
import os
import shlex
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed

compile_db = "$compile_db"
output_list = "$output_list"
src_root = "$src_root"
preprocess_cc = os.environ.get("PREPROCESS_CC", "").strip()
cross_compile = os.environ.get("CROSS_COMPILE", "").strip()
debug = os.environ.get("EXTRACT_SRC_DEBUG", "").strip()

SOURCE_EXTS = {'.c', '.cpp', '.cc', '.cxx', '.s', '.S', '.h', '.hpp', '.hh'}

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

def entry_cwd(entry):
    directory = entry.get('directory') or os.path.dirname(compile_db)
    return os.path.abspath(directory)

def entry_file_path(entry):
    filepath = entry.get('file', '')
    if not filepath:
        return ''
    if os.path.isabs(filepath):
        return os.path.abspath(filepath)
    return os.path.abspath(os.path.join(entry_cwd(entry), filepath))

def is_under(path, root):
    if not root:
        return True
    path = os.path.abspath(path)
    root = os.path.abspath(root)
    try:
        return os.path.commonpath([path, root]) == root
    except ValueError:
        return False

def build_preprocess_command(entry):
    src_file = entry_file_path(entry)
    if not src_file:
        return None

    orig_cmd = parse_command(entry)
    if not orig_cmd:
        return None

    compiler = select_preprocess_compiler(orig_cmd[0])
    new_cmd = [compiler, '-E', '-H']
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
        if arg == src_file or arg == src_basename or os.path.basename(arg) == src_basename:
            i += 1
            continue
        new_cmd.append(arg)
        i += 1

    new_cmd.append(src_file)
    new_cmd.extend(['-o', os.devnull])
    return new_cmd, src_file

def collect_headers(entry):
    result = build_preprocess_command(entry)
    if not result:
        return set(), None

    cmd, src_file = result
    cwd = entry_cwd(entry)

    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=60)
        stderr = r.stderr
        if debug:
            print(f"[DEBUG] cwd={cwd}", file=sys.stderr)
            print(f"[DEBUG] cmd={' '.join(shlex.quote(part) for part in cmd)}", file=sys.stderr)
            print(f"[DEBUG] stderr={stderr!r}", file=sys.stderr)
    except Exception as e:
        return set(), f"{src_file}: {e}"

    headers = set()
    for line in stderr.splitlines():
        stripped = line.lstrip()
        if not stripped.startswith('.'):
            continue
        depth_end = 0
        while depth_end < len(stripped) and stripped[depth_end] == '.':
            depth_end += 1
        header_path = stripped[depth_end:].strip()
        if not os.path.isabs(header_path):
            header_path = os.path.join(cwd, header_path)
        header_path = os.path.abspath(os.path.normpath(header_path))
        if os.path.isfile(header_path):
            headers.add(header_path)

    if r.returncode != 0:
        return headers, f"{src_file}: compiler exited {r.returncode}"

    return headers, None

try:
    with open(compile_db, 'r', encoding='utf-8') as f:
        data = json.load(f)
except Exception as e:
    print(f"[ERROR] Failed to parse JSON: {e}", file=sys.stderr)
    sys.exit(1)

if not isinstance(data, list):
    print("[ERROR] compile_commands.json must be a list", file=sys.stderr)
    sys.exit(1)

source_files = set()
for entry in data:
    if not isinstance(entry, dict):
        continue
    filepath = entry_file_path(entry)
    if not filepath:
        continue
    ext = os.path.splitext(filepath)[1].lower()
    if ext in SOURCE_EXTS:
        source_files.add(filepath)

print(f"[INFO] Source files: {len(source_files)}")

all_headers = set()
warnings = []
max_workers = min(16, os.cpu_count() or 4)
with ThreadPoolExecutor(max_workers=max_workers) as executor:
    futures = {executor.submit(collect_headers, e): e for e in data}
    for future in as_completed(futures):
        headers, warning = future.result()
        all_headers.update(headers)
        if warning:
            warnings.append(warning)

print(f"[INFO] Header dependencies: {len(all_headers)}")

if src_root:
    source_files = {f for f in source_files if is_under(f, src_root)}
    all_headers = {f for f in all_headers if is_under(f, src_root)}
    print(f"[INFO] Filtered source files: {len(source_files)}")
    print(f"[INFO] Filtered header dependencies: {len(all_headers)}")

if warnings:
    print(f"[WARN] Header collection warnings: {len(warnings)}", file=sys.stderr)
    for warning in warnings[:5]:
        print(f"[WARN] {warning}", file=sys.stderr)

all_files = sorted(source_files | all_headers)

with open(output_list, 'w', encoding='utf-8') as f:
    for fp in all_files:
        f.write(fp + '\\n')

print(f"[OK] Extracted {len(all_files)} files (sources {len(source_files)}, headers {len(all_headers)})")
PYEOF

    log_ok "File list saved to: $output_list"
}

main "$@"
