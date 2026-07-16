#!/bin/bash
# version_cmp.sh — 主入口脚本

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LIB_DIR="$SCRIPT_DIR/lib"

source "$LIB_DIR/common.sh"

show_usage() {
    cat <<EOF
用法: $(basename "$0") <子命令> [参数...]

子命令:
  gen-db      <build_cmd> <output_dir>
              使用 bear 拦截编译，生成 compile_commands.json

  extract-src <compile_db> <output_list>
              从编译数据库提取参与编译的源文件列表

  copy-proj   [--no-blame] [--commit-url-template TEMPLATE]
              <src_root> <file_list> <dst_dir>
              根据文件列表拷贝源文件，搭建精简工程并保存轻量 Git blame 信息

  preprocess  <src_root> <compile_db> <dst_dir>
              使用 gcc 预处理源文件，生成 .i 工程

  diff        <proj_a> <proj_b> <report_html>
              对比两个工程，生成 HTML 差异报告（iframe + chunk）

  diff-md     <proj_a> <proj_b> <report_md>
              对比两个工程，生成 Markdown 差异报告（单文件，浏览器/编辑器通用）

示例:
  $(basename "$0") gen-db "make -j4" ./out
  $(basename "$0") extract-src ./out/compile_commands.json ./src_files.txt
  $(basename "$0") copy-proj /src ./src_files.txt /dst_trimmed
  $(basename "$0") copy-proj --no-blame /src ./src_files.txt /dst_trimmed
  $(basename "$0") preprocess /src ./out/compile_commands.json /dst_pp
  $(basename "$0") diff /dst_trimmed_a /dst_trimmed_b ./report.html

完整工作流示例:
  # 生成编译数据库
  $(basename "$0") gen-db "./build.sh" ./db

  # 提取源文件
  $(basename "$0") extract-src ./db/compile_commands.json ./src_files.txt

  # 搭建精简工程（原始源码）
  $(basename "$0") copy-proj /project ./src_files.txt ./trimmed

  # 搭建预处理工程
  $(basename "$0") preprocess /project ./db/compile_commands.json ./preprocessed

  # 对比两个版本
  $(basename "$0") diff ./trimmed_v1 ./trimmed_v2 ./report.html
EOF
}

main() {
    if [[ $# -lt 1 ]]; then
        show_usage
        exit 1
    fi

    local cmd="$1"
    shift

    case "$cmd" in
        gen-db)
            "$LIB_DIR/gen_compile_db.sh" "$@"
            ;;
        extract-src)
            "$LIB_DIR/extract_sources.sh" "$@"
            ;;
        copy-proj)
            "$LIB_DIR/copy_project.sh" "$@"
            ;;
        preprocess)
            "$LIB_DIR/preprocess_project.sh" "$@"
            ;;
        diff)
            "$LIB_DIR/diff_report.py" "$@"
            ;;
        diff-md)
            "$LIB_DIR/diff_report_md.py" "$@"
            ;;
        help|--help|-h)
            show_usage
            ;;
        *)
            log_error "未知子命令: $cmd"
            show_usage
            exit 1
            ;;
    esac
}

main "$@"
