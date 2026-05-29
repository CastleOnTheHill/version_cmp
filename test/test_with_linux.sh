#!/bin/bash
# test_with_linux.sh — Linux 内核端到端测试脚本

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
TOOL="$PROJECT_DIR/version_cmp.sh"

TEST_DIR="$PROJECT_DIR/test_workspace"
KERNEL_A_DIR="$TEST_DIR/linux-6.6.30"
KERNEL_B_DIR="$TEST_DIR/linux-6.7.12"

MIRRORS=(
    "https://mirrors.tuna.tsinghua.edu.cn/kernel/v6.x"
    "https://mirrors.ustc.edu.cn/kernel.org/v6.x"
    "https://mirrors.aliyun.com/kernel/v6.x"
    "https://cdn.kernel.org/pub/linux/kernel/v6.x"
)

KERNEL_A_TARBALL="linux-6.6.30.tar.xz"
KERNEL_B_TARBALL="linux-6.7.12.tar.xz"

log_info() {
    echo -e "\033[0;34m[INFO]\033[0m $*"
}

log_ok() {
    echo -e "\033[0;32m[OK]\033[0m $*"
}

log_warn() {
    echo -e "\033[1;33m[WARN]\033[0m $*"
}

log_error() {
    echo -e "\033[0;31m[ERROR]\033[0m $*"
}

check_deps() {
    log_info "检查依赖..."
    local missing=()
    for cmd in bear gcc python3 wget tar make; do
        if ! command -v "$cmd" &>/dev/null; then
            missing+=("$cmd")
        fi
    done

    if [[ ${#missing[@]} -gt 0 ]]; then
        log_error "缺少依赖: ${missing[*]}"
        log_info "请安装: sudo apt install bear gcc python3 wget tar build-essential"
        exit 1
    fi
    log_ok "所有依赖已满足"
}

download_kernel() {
    local tarball="$1"
    local destdir="$2"

    if [[ -d "$destdir" ]]; then
        log_info "内核目录已存在，跳过下载: $destdir"
        return 0
    fi

    log_info "开始下载: $tarball"
    local downloaded=false

    for mirror in "${MIRRORS[@]}"; do
        local url="$mirror/$tarball"
        log_info "尝试镜像: $url"
        if wget --timeout=60 --tries=2 -O "$TEST_DIR/$tarball" "$url"; then
            downloaded=true
            log_ok "下载成功: $url"
            break
        else
            log_warn "下载失败，尝试下一个镜像..."
        fi
    done

    if ! $downloaded; then
        log_error "所有镜像下载失败: $tarball"
        log_info "请手动下载并放置到: $TEST_DIR/$tarball"
        exit 1
    fi

    log_info "解压 $tarball..."
    mkdir -p "$destdir"
    tar -xf "$TEST_DIR/$tarball" -C "$TEST_DIR"
    local extracted_dir
    extracted_dir=$(python3 -c "import tarfile; print(tarfile.open('$TEST_DIR/$tarball').getnames()[0].split('/')[0])")
    if [[ "$extracted_dir" != "$(basename "$destdir")" ]]; then
        mv "$TEST_DIR/$extracted_dir" "$destdir"
    fi
    log_ok "解压完成: $destdir"
}

run_test() {
    log_info "============================================"
    log_info "  C/C++ 项目版本比对工具 - Linux 内核测试"
    log_info "============================================"

    check_deps

    mkdir -p "$TEST_DIR"

    log_info "步骤 1/8: 下载内核源码..."
    download_kernel "$KERNEL_A_TARBALL" "$KERNEL_A_DIR"
    download_kernel "$KERNEL_B_TARBALL" "$KERNEL_B_DIR"

    log_info "步骤 2/8: 配置内核 (allnoconfig)..."
    cd "$KERNEL_A_DIR" && make allnoconfig
    cd "$KERNEL_B_DIR" && make allnoconfig
    log_ok "内核配置完成"

    log_info "步骤 3/8: 生成编译数据库..."
    cd "$KERNEL_A_DIR"
    "$TOOL" gen-db "make -j2" "$TEST_DIR/db_a"

    cd "$KERNEL_B_DIR"
    "$TOOL" gen-db "make -j2" "$TEST_DIR/db_b"
    log_ok "编译数据库生成完成"

    log_info "步骤 4/8: 提取源文件列表..."
    "$TOOL" extract-src "$TEST_DIR/db_a/compile_commands.json" "$TEST_DIR/src_files_a.txt"
    "$TOOL" extract-src "$TEST_DIR/db_b/compile_commands.json" "$TEST_DIR/src_files_b.txt"
    log_ok "源文件列表提取完成"

    log_info "步骤 5/8: 搭建精简工程..."
    "$TOOL" copy-proj "$KERNEL_A_DIR" "$TEST_DIR/src_files_a.txt" "$TEST_DIR/trimmed_a"
    "$TOOL" copy-proj "$KERNEL_B_DIR" "$TEST_DIR/src_files_b.txt" "$TEST_DIR/trimmed_b"
    log_ok "精简工程搭建完成"

    log_info "步骤 6/8: 搭建预处理工程..."
    "$TOOL" preprocess "$KERNEL_A_DIR" "$TEST_DIR/db_a/compile_commands.json" "$TEST_DIR/preprocessed_a"
    "$TOOL" preprocess "$KERNEL_B_DIR" "$TEST_DIR/db_b/compile_commands.json" "$TEST_DIR/preprocessed_b"
    log_ok "预处理工程搭建完成"

    log_info "步骤 7/8: 对比精简工程..."
    "$TOOL" diff "$TEST_DIR/trimmed_a" "$TEST_DIR/trimmed_b" "$TEST_DIR/report_src.html"
    log_ok "精简工程对比报告: $TEST_DIR/report_src.html"

    log_info "步骤 8/8: 对比预处理工程..."
    "$TOOL" diff "$TEST_DIR/preprocessed_a" "$TEST_DIR/preprocessed_b" "$TEST_DIR/report_pp.html"
    log_ok "预处理工程对比报告: $TEST_DIR/report_pp.html"

    log_info "============================================"
    log_ok "  测试全部完成！"
    log_info "============================================"
    log_info "产出物:"
    log_info "  - 精简工程 A:     $TEST_DIR/trimmed_a"
    log_info "  - 精简工程 B:     $TEST_DIR/trimmed_b"
    log_info "  - 预处理工程 A:   $TEST_DIR/preprocessed_a"
    log_info "  - 预处理工程 B:   $TEST_DIR/preprocessed_b"
    log_info "  - 源码对比报告:   $TEST_DIR/report_src.html"
    log_info "  - 预处理对比报告: $TEST_DIR/report_pp.html"
    log_info ""
    log_info "请用浏览器打开报告文件查看差异"
}

cleanup() {
    log_info "如需清理测试数据，执行: rm -rf $TEST_DIR"
}

trap cleanup EXIT

run_test
