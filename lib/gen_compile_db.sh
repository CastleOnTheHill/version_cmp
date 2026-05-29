#!/bin/bash
# gen_compile_db.sh — 使用 bear 生成编译数据库

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/common.sh"

usage() {
    echo "用法: gen_compile_db.sh <build_cmd> <output_dir>"
    echo "  build_cmd:  编译命令，例如 'make -j4' 或 './build.sh'"
    echo "  output_dir: compile_commands.json 输出目录"
}

main() {
    if [[ $# -lt 2 ]]; then
        usage
        exit 1
    fi

    local build_cmd="$1"
    local output_dir="$2"

    output_dir=$(abs_path "$output_dir")
    mkd "$output_dir"

    log_info "检查 bear 是否已安装..."
    if ! check_cmd bear; then
        log_error "请先安装 bear:"
        log_error "  Debian/Ubuntu: sudo apt install bear"
        log_error "  RHEL/CentOS:   sudo yum install bear"
        log_error "  Arch:          sudo pacman -S bear"
        exit 1
    fi
    log_ok "bear 已安装"

    local output_file="$output_dir/compile_commands.json"

    log_info "开始拦截编译命令生成编译数据库..."
    log_info "编译命令: $build_cmd"
    log_info "输出路径: $output_file"

    if bear --output "$output_file" -- $build_cmd; then
        log_ok "编译数据库生成成功"
    else
        log_error "编译数据库生成失败"
        exit 1
    fi

    if [[ ! -f "$output_file" ]]; then
        log_error "输出文件不存在: $output_file"
        exit 1
    fi

    local count
    count=$(python3 -c "import json; data=json.load(open('$output_file')); print(len(data))")
    if [[ "$count" -eq 0 ]]; then
        log_warn "编译数据库为空，可能没有成功拦截到编译命令"
    else
        log_ok "编译数据库包含 $count 条编译记录"
    fi

    echo "$output_file"
}

main "$@"
