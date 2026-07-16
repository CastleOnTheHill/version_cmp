#!/bin/bash
# common.sh — 公共函数库

set -euo pipefail

# 颜色定义
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# 日志函数
log_info() {
    echo -e "${BLUE}[INFO]${NC} $*"
}

log_ok() {
    echo -e "${GREEN}[OK]${NC} $*"
}

log_warn() {
    echo -e "${YELLOW}[WARN]${NC} $*"
}

log_error() {
    echo -e "${RED}[ERROR]${NC} $*"
}

# 检查命令是否存在
check_cmd() {
    local cmd="$1"
    if ! command -v "$cmd" &>/dev/null; then
        log_error "命令 '$cmd' 未安装"
        return 1
    fi
}

# 检查目录是否存在
check_dir() {
    local dir="$1"
    if [[ ! -d "$dir" ]]; then
        log_error "目录不存在: $dir"
        return 1
    fi
}

# 检查文件是否存在
check_file() {
    local file="$1"
    if [[ ! -f "$file" ]]; then
        log_error "文件不存在: $file"
        return 1
    fi
}

# 获取绝对路径
abs_path() {
    local p="$1"
    if [[ -d "$p" ]]; then
        cd "$p" && pwd
    elif [[ -f "$p" ]]; then
        local dir
        dir=$(cd "$(dirname "$p")" && pwd)
        echo "$dir/$(basename "$p")"
    else
        # 对于不存在的路径，尝试解析
        local dir
        dir=$(dirname "$p")
        if [[ -d "$dir" ]]; then
            dir=$(cd "$dir" && pwd)
            echo "$dir/$(basename "$p")"
        else
            echo "$p"
        fi
    fi
}

# 获取脚本所在目录
script_dir() {
    local src
    src="${BASH_SOURCE[1]:-$0}"
    dirname "$(cd "$(dirname "$src")" && pwd)"
}

# 打印用法信息
usage() {
    cat <<EOF
用法: $0 <子命令> [参数...]

子命令:
  gen-db      <build_cmd> <output_dir>
              使用 bear 拦截编译，生成 compile_commands.json

  extract-src <compile_db> <output_list>
              从编译数据库提取参与编译的源文件列表

  copy-proj   [--no-blame] [--commit-url-template TEMPLATE] <src_root> <file_list> <dst_dir>
              根据文件列表拷贝源文件，搭建精简工程并保存轻量 Git blame 信息

  preprocess  <src_root> <compile_db> <dst_dir>
              使用 gcc 预处理源文件，生成 .i 工程

  diff        <proj_a> <proj_b> <report_html>
              对比两个工程，生成 HTML 差异报告

示例:
  $0 gen-db "make -j4" ./out
  $0 extract-src ./out/compile_commands.json ./src_files.txt
  $0 copy-proj /src ./src_files.txt /dst_trimmed
  $0 preprocess /src ./out/compile_commands.json /dst_pp
  $0 diff /dst_trimmed_a /dst_trimmed_b ./report.html
EOF
}

# 安全创建目录
mkd() {
    local dir="$1"
    if [[ ! -d "$dir" ]]; then
        mkdir -p "$dir"
    fi
}

# 统计文件数
count_files() {
    local dir="$1"
    find "$dir" -type f | wc -l
}
