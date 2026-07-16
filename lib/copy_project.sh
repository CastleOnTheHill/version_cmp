#!/bin/bash
# copy_project.sh - copy files from a file list into a trimmed project tree.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/common.sh"

usage() {
    echo "Usage: copy_project.sh [--no-blame] [--commit-url-template TEMPLATE] <src_root> <file_list> <dst_dir>"
    echo "  src_root:   source project root"
    echo "  file_list:  file list, one path per line"
    echo "  dst_dir:    output trimmed project dir"
    echo "  --no-blame: do not capture Git blame metadata"
    echo "  --commit-url-template: commit URL using {remote} and {commit} placeholders"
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
    local capture_blame=1
    local commit_url_template=""
    local -a positional=()

    while [[ $# -gt 0 ]]; do
        case "$1" in
            --no-blame)
                capture_blame=0
                shift
                ;;
            --commit-url-template)
                if [[ $# -lt 2 ]]; then
                    log_error "--commit-url-template requires a value"
                    usage
                    exit 1
                fi
                commit_url_template="$2"
                shift 2
                ;;
            --help|-h)
                usage
                exit 0
                ;;
            --*)
                log_error "Unknown option: $1"
                usage
                exit 1
                ;;
            *)
                positional+=("$1")
                shift
                ;;
        esac
    done

    if [[ ${#positional[@]} -ne 3 ]]; then
        usage
        exit 1
    fi

    if [[ -n "$commit_url_template" ]]; then
        local template_remainder="$commit_url_template"
        template_remainder="${template_remainder//\{commit\}/}"
        template_remainder="${template_remainder//\{remote\}/}"
        if [[ "$commit_url_template" != *'{commit}'* || "$template_remainder" == *'{'* || "$template_remainder" == *'}'* ]]; then
            log_error "Commit URL template must contain {commit} and may only use {remote} and {commit}"
            exit 1
        fi
    fi

    local src_root="${positional[0]}"
    local file_list="${positional[1]}"
    local dst_dir="${positional[2]}"

    src_root=$(abs_path "$src_root")
    file_list=$(abs_path "$file_list")

    check_dir "$src_root"
    check_file "$file_list"

    mkd "$dst_dir"
    dst_dir=$(abs_path "$dst_dir")

    # This directory is reserved for generated metadata. Always clear it so a
    # reused destination can never retain blame data for older file contents.
    rm -rf "$dst_dir/.version_cmp"

    copy_mapping=$(mktemp)
    trap 'rm -f -- "$copy_mapping"' EXIT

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
            printf '%s\0%s\0' "$filepath" "$rel_path" >> "$copy_mapping"
        else
            log_warn "Copy failed: $filepath"
            failed=$((failed + 1))
        fi
    done < "$file_list"

    log_ok "Copy completed: total $total, copied $copied, failed $failed"

    if [[ $capture_blame -eq 1 ]]; then
        local -a blame_args=(
            --src-root "$src_root"
            --dst-root "$dst_dir"
            --mapping "$copy_mapping"
            --output "$dst_dir/.version_cmp/blame.sqlite3"
        )
        if [[ -n "$commit_url_template" ]]; then
            blame_args+=(--commit-url-template "$commit_url_template")
        fi
        log_info "Capturing compact Git blame metadata..."
        if ! python3 "$SCRIPT_DIR/git_blame_store.py" "${blame_args[@]}"; then
            log_warn "Git blame metadata generation failed; copied project is still usable"
            rm -rf "$dst_dir/.version_cmp"
        fi
    else
        log_info "Git blame metadata disabled"
    fi
}

main "$@"
