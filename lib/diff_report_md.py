#!/usr/bin/env python3
"""Generate a split Markdown diff report for two project trees."""

import argparse
import difflib
import filecmp
import os
import shutil
import sys


MAX_DIFF_LINES = 2000
MAX_CONTENT_CHARS = 5000
METADATA_DIR = ".version_cmp"


def get_all_files(directory):
    files = set()
    base = os.path.abspath(directory)
    for root, dirnames, filenames in os.walk(directory):
        if os.path.abspath(root) == base:
            dirnames[:] = [name for name in dirnames if name != METADATA_DIR]
        for fname in filenames:
            full = os.path.join(root, fname)
            rel = os.path.relpath(full, directory)
            files.add(rel)
    return files


def display_path(path):
    return path.replace(os.sep, "/")


def read_file_lines(filepath):
    try:
        with open(filepath, "r", encoding="utf-8", errors="replace") as f:
            return f.readlines()
    except Exception:
        return []


def read_file_content(filepath):
    try:
        with open(filepath, "r", encoding="utf-8", errors="replace") as f:
            return f.read()
    except Exception:
        return ""


def collect_limited(iterable, limit):
    lines = []
    truncated = False
    for idx, line in enumerate(iterable):
        if idx >= limit:
            truncated = True
            break
        lines.append(line.rstrip("\n"))
    return lines, truncated


def classify_files(proj_a, proj_b):
    files_a = get_all_files(proj_a)
    files_b = get_all_files(proj_b)
    all_files = sorted(files_a | files_b)

    status_map = {}
    counts = {"added": 0, "removed": 0, "modified": 0, "same": 0}

    for rel_path in all_files:
        if rel_path not in files_a:
            status = "added"
        elif rel_path not in files_b:
            status = "removed"
        else:
            fp_a = os.path.join(proj_a, rel_path)
            fp_b = os.path.join(proj_b, rel_path)
            status = "same" if filecmp.cmp(fp_a, fp_b, shallow=False) else "modified"
        status_map[rel_path] = status
        counts[status] += 1

    counts["total"] = len(all_files)
    return all_files, status_map, counts


def code_block(language, content_lines):
    return "````" + language + "\n" + "\n".join(content_lines) + "\n````\n"


def write_added_removed_detail(lines, file_path, status):
    content = read_file_content(file_path)
    truncated = len(content) > MAX_CONTENT_CHARS
    preview = content[:MAX_CONTENT_CHARS]

    marker = "+ [added file]" if status == "added" else "- [removed file]"
    lines.append(code_block("diff", [marker]))
    if preview:
        lines.append(code_block("", preview.splitlines()))
    if truncated:
        lines.append(f"> Content preview truncated after {MAX_CONTENT_CHARS} characters.\n")


def write_modified_detail(lines, rel_display, file_a, file_b):
    diff_iter = difflib.unified_diff(
        read_file_lines(file_a),
        read_file_lines(file_b),
        fromfile=f"a/{rel_display}",
        tofile=f"b/{rel_display}",
        lineterm="",
        n=5,
    )
    diff_lines, truncated = collect_limited(diff_iter, MAX_DIFF_LINES)
    if diff_lines:
        lines.append(code_block("diff", diff_lines))
        if truncated:
            lines.append(f"> Diff truncated after {MAX_DIFF_LINES} lines.\n")
    else:
        lines.append(code_block("diff", ["[binary file or text diff unavailable]"]))


def write_detail_md(path, rel_path, status, proj_a, proj_b):
    rel_display = display_path(rel_path)
    file_a = os.path.join(proj_a, rel_path)
    file_b = os.path.join(proj_b, rel_path)

    lines = [
        f"# {rel_display}",
        "",
        f"- Status: `{status}`",
        f"- A: `{file_a}`",
        f"- B: `{file_b}`",
        "",
    ]

    if status == "added":
        write_added_removed_detail(lines, file_b, status)
    elif status == "removed":
        write_added_removed_detail(lines, file_a, status)
    elif status == "modified":
        write_modified_detail(lines, rel_display, file_a, file_b)
    else:
        lines.append("File content is identical.\n")

    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def write_index_md(output_md, details_dir, entries, counts, proj_a, proj_b):
    details_base = os.path.basename(details_dir)
    lines = [
        "# Project Diff Report",
        "",
        "## Summary",
        "",
        "| Metric | Count |",
        "|---|---:|",
        f"| Total files | {counts['total']} |",
        f"| Modified | {counts['modified']} |",
        f"| Added | {counts['added']} |",
        f"| Removed | {counts['removed']} |",
        f"| Same | {counts['same']} |",
        "",
        f"- A: `{proj_a}`",
        f"- B: `{proj_b}`",
        f"- Detail directory: `{details_base}/`",
        "",
        "## Changed Files",
        "",
    ]

    if not entries:
        lines.append("No changed files.")
    else:
        for entry in entries:
            lines.append(f"- `{entry['status']}` [{entry['path']}]({details_base}/{entry['detail']})")

    with open(output_md, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def generate_report(proj_a, proj_b, output_md):
    output_dir = os.path.dirname(os.path.abspath(output_md)) or os.getcwd()
    report_name = os.path.splitext(os.path.basename(output_md))[0]
    details_dir = os.path.join(output_dir, report_name + "_files")
    if os.path.exists(details_dir):
        shutil.rmtree(details_dir)
    os.makedirs(details_dir)

    all_files, status_map, counts = classify_files(proj_a, proj_b)
    diff_files = [f for f in all_files if status_map[f] != "same"]

    entries = []
    for idx, rel_path in enumerate(diff_files):
        key = f"f{idx}"
        detail_name = f"{key}.md"
        write_detail_md(
            os.path.join(details_dir, detail_name),
            rel_path,
            status_map[rel_path],
            proj_a,
            proj_b,
        )
        entries.append(
            {
                "key": key,
                "path": display_path(rel_path),
                "status": status_map[rel_path],
                "detail": detail_name,
            }
        )

    write_index_md(output_md, details_dir, entries, counts, proj_a, proj_b)

    print(f"[OK] Markdown report generated: {output_md}")
    print(
        "    Total: {total}, modified: {modified}, added: {added}, "
        "removed: {removed}, same: {same}".format(**counts)
    )
    print(f"    Detail directory: {details_dir} ({len(entries)} files)")


def main():
    parser = argparse.ArgumentParser(description="Compare two project directories and generate a split Markdown diff report")
    parser.add_argument("proj_a", help="Project A directory")
    parser.add_argument("proj_b", help="Project B directory")
    parser.add_argument("output", help="Output Markdown report path")
    args = parser.parse_args()

    if not os.path.isdir(args.proj_a):
        print(f"[ERROR] Directory does not exist: {args.proj_a}", file=sys.stderr)
        sys.exit(1)
    if not os.path.isdir(args.proj_b):
        print(f"[ERROR] Directory does not exist: {args.proj_b}", file=sys.stderr)
        sys.exit(1)

    generate_report(args.proj_a, args.proj_b, args.output)


if __name__ == "__main__":
    main()
