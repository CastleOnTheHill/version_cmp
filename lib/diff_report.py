#!/usr/bin/env python3
"""Generate a split, lazy-loadable HTML diff report for two project trees."""

import argparse
import difflib
import filecmp
import html
import json
import os
import shutil
import sys


MAX_DIFF_LINES = 2000
MAX_LIST_RENDER = 1000


def get_all_files(directory):
    files = set()
    for root, _, filenames in os.walk(directory):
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


def escape_html(text):
    return html.escape(str(text), quote=True)


def collect_limited(iterable, limit):
    lines = []
    truncated = False
    for idx, line in enumerate(iterable):
        if idx >= limit:
            truncated = True
            break
        lines.append(line)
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


def render_notice(message):
    return f'<div class="notice">{escape_html(message)}</div>'


def render_single_pane(lines, diff_class):
    limited, truncated = collect_limited((line.rstrip("\n") for line in lines), MAX_DIFF_LINES)
    html_parts = []
    if truncated:
        html_parts.append(render_notice(f"Output truncated after {MAX_DIFF_LINES} lines."))
    for idx, line in enumerate(limited, 1):
        html_parts.append(
            f'<div class="diff-line diff-{diff_class}">'
            f'<span class="ln">{idx}</span>{escape_html(line)}</div>'
        )
    return '<div class="diff-pane single-pane">' + "\n".join(html_parts) + "</div>"


def render_diff_content(lines_a, lines_b):
    if not lines_a and not lines_b:
        return '<p class="diff-note">Both files are empty.</p>'

    diff_iter = difflib.unified_diff(lines_a, lines_b, lineterm="", n=5)
    diff_lines, truncated = collect_limited(diff_iter, MAX_DIFF_LINES)
    if not diff_lines:
        return '<p class="diff-note">No text diff could be displayed.</p>'

    left_html = []
    right_html = []
    if truncated:
        note = render_notice(f"Diff truncated after {MAX_DIFF_LINES} lines.")
        left_html.append(note)
        right_html.append(note)

    left_ln = 0
    right_ln = 0
    in_hunk = False

    for line in diff_lines:
        if line.startswith("@@"):
            in_hunk = True
            try:
                parts = line.split()
                left_part = parts[1]
                right_part = parts[2]
                left_ln = abs(int(left_part.split(",")[0]))
                right_ln = int(right_part.split(",")[0])
            except Exception:
                left_ln = 0
                right_ln = 0
            escaped = escape_html(line)
            left_html.append(f'<div class="diff-hunk-header">{escaped}</div>')
            right_html.append(f'<div class="diff-hunk-header">{escaped}</div>')
            continue

        if not in_hunk:
            continue

        if line.startswith("-"):
            left_html.append(
                f'<div class="diff-line diff-del"><span class="ln">{left_ln}</span>'
                f"{escape_html(line[1:])}</div>"
            )
            left_ln += 1
            right_html.append('<div class="diff-line diff-empty"><span class="ln">&nbsp;</span>&nbsp;</div>')
        elif line.startswith("+"):
            left_html.append('<div class="diff-line diff-empty"><span class="ln">&nbsp;</span>&nbsp;</div>')
            right_html.append(
                f'<div class="diff-line diff-add"><span class="ln">{right_ln}</span>'
                f"{escape_html(line[1:])}</div>"
            )
            right_ln += 1
        elif line.startswith(" "):
            left_html.append(
                f'<div class="diff-line"><span class="ln">{left_ln}</span>{escape_html(line[1:])}</div>'
            )
            right_html.append(
                f'<div class="diff-line"><span class="ln">{right_ln}</span>{escape_html(line[1:])}</div>'
            )
            left_ln += 1
            right_ln += 1

    return (
        '<div class="diff-table-wrapper"><table class="diff-table">'
        "<thead><tr><th>Old</th><th>New</th></tr></thead>"
        '<tbody><tr><td class="diff-pane">'
        + "\n".join(left_html)
        + '</td><td class="diff-pane">'
        + "\n".join(right_html)
        + "</td></tr></tbody></table></div>"
    )


def render_file_body(rel_path, status, proj_a, proj_b):
    file_a = os.path.join(proj_a, rel_path)
    file_b = os.path.join(proj_b, rel_path)

    if status == "added":
        return render_single_pane(read_file_lines(file_b), "add")
    if status == "removed":
        return render_single_pane(read_file_lines(file_a), "del")
    if status == "modified":
        return render_diff_content(read_file_lines(file_a), read_file_lines(file_b))
    return '<p class="diff-note">File content is identical.</p>'


def write_detail_page(path, rel_path, status, proj_a, proj_b):
    rel_display = display_path(rel_path)
    body = render_file_body(rel_path, status, proj_a, proj_b)
    status_upper = status.upper()
    content = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<style>
body {{ margin: 0; font-family: "SFMono-Regular", Consolas, "Liberation Mono", Menlo, monospace; font-size: 13px; color: #24292f; background: #fff; }}
.diff-title {{ margin: 0; padding: 12px 15px; background: #f6f8fa; border-bottom: 1px solid #d0d7de; font: 600 14px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; display: flex; justify-content: space-between; gap: 12px; align-items: center; }}
.path {{ overflow-wrap: anywhere; }}
.status {{ font-size: 11px; padding: 2px 8px; border-radius: 999px; font-weight: 700; }}
.status-added {{ background: #dafbe1; color: #116329; }}
.status-removed {{ background: #ffebe9; color: #82071e; }}
.status-modified {{ background: #fff8c5; color: #7d4e00; }}
.diff-note, .notice {{ padding: 12px 15px; color: #57606a; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; }}
.notice {{ background: #fff8c5; border-bottom: 1px solid #d0d7de; color: #7d4e00; }}
.diff-table-wrapper {{ overflow-x: auto; }}
.diff-table {{ width: 100%; border-collapse: collapse; table-layout: fixed; }}
.diff-table th {{ background: #f6f8fa; padding: 8px; text-align: left; border-bottom: 1px solid #d0d7de; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; position: sticky; top: 0; }}
.diff-table td {{ vertical-align: top; padding: 0; border-right: 1px solid #d0d7de; width: 50%; }}
.diff-table td:last-child {{ border-right: none; }}
.diff-pane {{ padding: 5px 0; }}
.single-pane {{ overflow-x: auto; }}
.diff-line {{ padding: 1px 8px; white-space: pre-wrap; overflow-wrap: anywhere; line-height: 1.45; }}
.diff-line .ln {{ display: inline-block; width: 48px; text-align: right; margin-right: 10px; color: #8c959f; user-select: none; }}
.diff-add {{ background: #dafbe1; color: #116329; }}
.diff-del {{ background: #ffebe9; color: #82071e; }}
.diff-empty {{ background: #f6f8fa; }}
.diff-hunk-header {{ background: #ddf4ff; color: #0969da; padding: 2px 8px; font-weight: 700; }}
</style>
</head>
<body>
<h3 class="diff-title"><span class="path">{escape_html(rel_display)}</span><span class="status status-{status}">{status_upper}</span></h3>
{body}
</body>
</html>"""
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)


def write_index_page(output_html, chunks_dir, file_entries, counts, proj_a, proj_b):
    chunks_base = os.path.basename(chunks_dir)
    file_info_json = json.dumps(file_entries, ensure_ascii=False)
    content = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>Project Diff Report</title>
<style>
:root {{ --bg: #f6f8fa; --panel: #fff; --text: #24292f; --muted: #57606a; --border: #d0d7de; --blue: #0969da; }}
body {{ margin: 0; height: 100vh; display: flex; overflow: hidden; background: var(--bg); color: var(--text); font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Arial, sans-serif; }}
#sidebar {{ width: 390px; min-width: 280px; max-width: 48vw; box-sizing: border-box; padding: 14px; overflow: hidden; display: flex; flex-direction: column; background: var(--panel); border-right: 1px solid var(--border); }}
#content {{ flex: 1; display: flex; flex-direction: column; min-width: 0; }}
h1 {{ font-size: 18px; margin: 0 0 10px; }}
.paths {{ color: var(--muted); font-size: 12px; overflow-wrap: anywhere; line-height: 1.45; margin-bottom: 10px; }}
.stats {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 6px; margin-bottom: 10px; }}
.stat {{ border: 1px solid var(--border); border-radius: 6px; padding: 7px 6px; background: #f6f8fa; text-align: center; }}
.stat .num {{ display: block; font-weight: 700; font-size: 18px; }}
.stat .label {{ color: var(--muted); font-size: 11px; }}
.filters {{ display: flex; gap: 6px; margin-bottom: 8px; }}
button {{ border: 1px solid var(--border); background: #fff; color: var(--text); border-radius: 6px; padding: 5px 8px; cursor: pointer; font-size: 12px; }}
button.active {{ background: var(--blue); border-color: var(--blue); color: #fff; }}
.path-filter {{ box-sizing: border-box; width: 100%; border: 1px solid var(--border); border-radius: 6px; padding: 7px 9px; margin-bottom: 8px; font-family: "SFMono-Regular", Consolas, monospace; }}
.path-filter.invalid {{ border-color: #cf222e; background: #ffebe9; }}
#result-info {{ color: var(--muted); font-size: 12px; margin-bottom: 6px; }}
#file-list {{ flex: 1; overflow-y: auto; border-top: 1px solid var(--border); }}
.file-row {{ display: grid; grid-template-columns: 72px 1fr; gap: 8px; align-items: start; padding: 7px 4px; border-bottom: 1px solid #eef1f4; font-family: "SFMono-Regular", Consolas, monospace; font-size: 12px; cursor: pointer; }}
.file-row:hover, .file-row.active {{ background: #ddf4ff; }}
.badge {{ border-radius: 999px; padding: 2px 6px; font: 700 10px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; text-align: center; }}
.added .badge {{ background: #dafbe1; color: #116329; }}
.removed .badge {{ background: #ffebe9; color: #82071e; }}
.modified .badge {{ background: #fff8c5; color: #7d4e00; }}
.path {{ overflow-wrap: anywhere; }}
#load-more {{ margin-top: 8px; }}
#summary-bar {{ flex-shrink: 0; background: #fff; border-bottom: 1px solid var(--border); padding: 10px 14px; color: var(--muted); font-size: 13px; }}
#detail-frame {{ width: 100%; flex: 1; border: 0; background: #fff; }}
.empty {{ padding: 40px; color: var(--muted); }}
</style>
</head>
<body>
<aside id="sidebar">
  <h1>Project Diff</h1>
  <div class="paths"><b>A:</b> {escape_html(proj_a)}<br><b>B:</b> {escape_html(proj_b)}</div>
  <div class="stats">
    <div class="stat"><span class="num">{counts["total"]}</span><span class="label">total</span></div>
    <div class="stat"><span class="num">{counts["modified"]}</span><span class="label">modified</span></div>
    <div class="stat"><span class="num">{counts["added"]}</span><span class="label">added</span></div>
    <div class="stat"><span class="num">{counts["removed"]}</span><span class="label">removed</span></div>
  </div>
  <div class="filters">
    <button class="active" data-status="all">All</button>
    <button data-status="modified">Modified</button>
    <button data-status="added">Added</button>
    <button data-status="removed">Removed</button>
  </div>
  <input id="search" class="path-filter" type="search" placeholder="Search path regex">
  <input id="exclude" class="path-filter" type="search" placeholder="Exclude path regex">
  <div id="result-info"></div>
  <div id="file-list"></div>
  <button id="load-more" type="button">Load more</button>
</aside>
<main id="content">
  <div id="summary-bar">Select a changed file. Detail pages are loaded one at a time from <code>{escape_html(chunks_base)}/</code>.</div>
  <iframe id="detail-frame" title="Diff detail" srcdoc="<div class='empty'>Select a changed file from the list.</div>"></iframe>
</main>
<script>
const files = {file_info_json};
const chunkBase = {json.dumps(chunks_base + "/")};
const maxRender = {MAX_LIST_RENDER};
let activeStatus = "all";
let rendered = 0;
let activeKey = "";
let filterError = "";

const fileList = document.getElementById("file-list");
const resultInfo = document.getElementById("result-info");
const loadMore = document.getElementById("load-more");
const search = document.getElementById("search");
const exclude = document.getElementById("exclude");
const frame = document.getElementById("detail-frame");

function compilePathRegex(input) {{
  const pattern = input.value.trim();
  input.classList.remove("invalid");
  if (!pattern) return null;
  try {{
    return new RegExp(pattern, "i");
  }} catch (err) {{
    input.classList.add("invalid");
    return {{ error: err.message, pattern }};
  }}
}}

function filteredFiles() {{
  filterError = "";
  const includeRegex = compilePathRegex(search);
  const excludeRegex = compilePathRegex(exclude);
  const errors = [];
  if (includeRegex && includeRegex.error) errors.push(`search: ${{includeRegex.error}}`);
  if (excludeRegex && excludeRegex.error) errors.push(`exclude: ${{excludeRegex.error}}`);
  if (errors.length) {{
    filterError = `Invalid regex (${{errors.join("; ")}})`;
    return [];
  }}
  return files.filter(f => {{
    if (activeStatus !== "all" && f.status !== activeStatus) return false;
    if (includeRegex && !includeRegex.test(f.path)) return false;
    if (excludeRegex && excludeRegex.test(f.path)) return false;
    return true;
  }});
}}

function renderList(reset) {{
  if (reset) {{
    rendered = 0;
    fileList.innerHTML = "";
  }}
  const matches = filteredFiles();
  const end = Math.min(rendered + maxRender, matches.length);
  const frag = document.createDocumentFragment();
  for (let i = rendered; i < end; i++) {{
    const item = matches[i];
    const row = document.createElement("div");
    row.className = "file-row " + item.status + (item.key === activeKey ? " active" : "");
    row.dataset.key = item.key;
    row.innerHTML = `<span class="badge">${{item.status}}</span><span class="path"></span>`;
    row.querySelector(".path").textContent = item.path;
    row.addEventListener("click", () => selectFile(item.key));
    frag.appendChild(row);
  }}
  fileList.appendChild(frag);
  rendered = end;
  resultInfo.textContent = filterError || `Showing ${{rendered}} of ${{matches.length}} changed files`;
  loadMore.style.display = rendered < matches.length ? "" : "none";
}}

function selectFile(key) {{
  const item = files.find(f => f.key === key);
  if (!item) return;
  activeKey = key;
  document.querySelectorAll(".file-row").forEach(row => row.classList.toggle("active", row.dataset.key === key));
  frame.removeAttribute("srcdoc");
  frame.src = chunkBase + item.detail;
  document.getElementById("summary-bar").textContent = item.path;
}}

document.querySelectorAll(".filters button").forEach(btn => {{
  btn.addEventListener("click", () => {{
    document.querySelectorAll(".filters button").forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
    activeStatus = btn.dataset.status;
    renderList(true);
  }});
}});
search.addEventListener("input", () => renderList(true));
exclude.addEventListener("input", () => renderList(true));
loadMore.addEventListener("click", () => renderList(false));
renderList(true);
</script>
</body>
</html>"""
    with open(output_html, "w", encoding="utf-8") as f:
        f.write(content)


def generate_report(proj_a, proj_b, output_html):
    output_dir = os.path.dirname(os.path.abspath(output_html)) or os.getcwd()
    report_name = os.path.splitext(os.path.basename(output_html))[0]
    chunks_dir = os.path.join(output_dir, report_name + "_chunks")
    if os.path.exists(chunks_dir):
        shutil.rmtree(chunks_dir)
    os.makedirs(chunks_dir)

    all_files, status_map, counts = classify_files(proj_a, proj_b)
    diff_files = [f for f in all_files if status_map[f] != "same"]

    file_entries = []
    for idx, rel_path in enumerate(diff_files):
        key = f"f{idx}"
        detail_name = f"{key}.html"
        write_detail_page(
            os.path.join(chunks_dir, detail_name),
            rel_path,
            status_map[rel_path],
            proj_a,
            proj_b,
        )
        file_entries.append(
            {
                "key": key,
                "path": display_path(rel_path),
                "status": status_map[rel_path],
                "detail": detail_name,
            }
        )

    write_index_page(output_html, chunks_dir, file_entries, counts, proj_a, proj_b)

    print(f"[OK] HTML report generated: {output_html}")
    print(
        "    Total: {total}, modified: {modified}, added: {added}, "
        "removed: {removed}, same: {same}".format(**counts)
    )
    print(f"    Detail directory: {chunks_dir} ({len(file_entries)} files)")


def main():
    parser = argparse.ArgumentParser(description="Compare two project directories and generate a split HTML diff report")
    parser.add_argument("proj_a", help="Project A directory")
    parser.add_argument("proj_b", help="Project B directory")
    parser.add_argument("output", help="Output HTML report path")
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
