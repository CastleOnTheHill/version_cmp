#!/bin/bash
# copy_project.sh - copy files from a file list into a trimmed project tree.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/common.sh"

usage() {
    echo "Usage: copy_project.sh <src_root> <file_list> <dst_dir>"
    echo "  src_root:   source project root"
    echo "  file_list:  file list, one path per line"
    echo "  dst_dir:    output trimmed project dir"
}

is_abs_path() {
    local path="$1"
    [[ "$path" = /* || "$path" =~ ^[A-Za-z]:[/\\] ]]
}

rel_path_for_copy() {
    local filepath="$1"
    local root="$2"

    case "$filepath" in
        "$root"/*)
            printf '%s\n' "${filepath#"$root"/}"
            return 0
            ;;
    esac

    # Preserve full identity for files outside src_root instead of collapsing to basename.
    # This avoids overwriting same-basename files such as drivers/foo/main.c and fs/bar/main.c.
    local external="$filepath"
    external="${external//\\//}"
    external="${external#/}"
    external="${external//:/}"
    printf '%s\n' "__external__/$external"
}

main() {
    if [[ $# -lt 3 ]]; then
        usage
        exit 1
    fi

    local src_root="$1"
    local file_list="$2"
    local dst_dir="$3"

    src_root=$(abs_path "$src_root")
    file_list=$(abs_path "$file_list")

    check_dir "$src_root"
    check_file "$file_list"

    mkd "$dst_dir"
    dst_dir=$(abs_path "$dst_dir")

    log_info "Start copying trimmed project..."
    log_info "Source root: $src_root"
    log_info "File list:   $file_list"
    log_info "Output dir:  $dst_dir"

    local total=0
    local copied=0
    local failed=0

    while IFS= read -r filepath; do
        [[ -z "$filepath" || "$filepath" =~ ^# ]] && continue

        total=$((total + 1))

        if ! is_abs_path "$filepath"; then
            filepath="$src_root/$filepath"
        fi

        if [[ ! -f "$filepath" ]]; then
            log_warn "File does not exist, skipped: $filepath"
            failed=$((failed + 1))
            continue
        fi

        local rel_path
        rel_path=$(rel_path_for_copy "$filepath" "$src_root")

        local dst_file="$dst_dir/$rel_path"
        mkd "$(dirname "$dst_file")"

        if cp "$filepath" "$dst_file"; then
            copied=$((copied + 1))
        else
            log_warn "Copy failed: $filepath"
            failed=$((failed + 1))
        fi
    done < "$file_list"

    log_ok "Copy completed: total $total, copied $copied, failed $failed"
}

main "$@"
