#!/usr/bin/env python3
"""Generate a split, lazy-loadable HTML diff report for two project trees."""

import argparse
import bisect
import datetime
import difflib
import filecmp
import hashlib
import html
import json
import os
import shutil
import sqlite3
import sys
from urllib.parse import quote, urlsplit


MAX_DIFF_LINES = 2000
MAX_LIST_RENDER = 1000
BLAME_SCHEMA_VERSION = 1
METADATA_DIR = ".version_cmp"


def safe_json_dumps(value):
    return (
        json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        .replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def format_author_time(timestamp, timezone_text):
    if timestamp is None:
        return ""
    tz = datetime.timezone.utc
    if len(timezone_text) == 5 and timezone_text[0] in "+-" and timezone_text[1:].isdigit():
        sign = 1 if timezone_text[0] == "+" else -1
        offset = datetime.timedelta(
            hours=int(timezone_text[1:3]), minutes=int(timezone_text[3:5])
        )
        tz = datetime.timezone(sign * offset)
    try:
        return datetime.datetime.fromtimestamp(timestamp, tz).strftime("%Y-%m-%d %H:%M:%S %z")
    except (OverflowError, OSError, ValueError):
        return ""


def build_commit_url(template, remote, oid):
    if not template or not oid or set(oid) == {"0"}:
        return ""
    try:
        url = template.format(remote=remote, commit=oid)
    except (KeyError, ValueError):
        return ""
    parsed = urlsplit(url)
    return url if parsed.scheme in {"http", "https"} and parsed.netloc else ""


class FileBlame:
    def __init__(self, rows):
        self.rows = rows
        self.starts = [row[0] for row in rows]

    def lookup(self, line_number):
        idx = bisect.bisect_right(self.starts, line_number) - 1
        if idx < 0:
            return None
        row = self.rows[idx]
        final_start, line_count = row[0], row[1]
        if line_number >= final_start + line_count:
            return None
        return {
            "oid": row[4],
            "kind": row[5],
            "author_name": row[6],
            "author_email": row[7],
            "author_time": format_author_time(row[8], row[9]),
            "summary": row[10],
            "boundary": bool(row[11]),
            "original_path": row[3],
            "original_line": row[2] + line_number - final_start,
            "url": build_commit_url(row[13], row[12], row[4]),
        }


class BlameStore:
    def __init__(self, project_root):
        self.project_root = os.path.abspath(project_root)
        self.conn = None
        self.warned_files = set()
        path = os.path.join(self.project_root, METADATA_DIR, "blame.sqlite3")
        if not os.path.isfile(path):
            return
        try:
            uri = "file:" + quote(os.path.abspath(path), safe="/") + "?mode=ro"
            self.conn = sqlite3.connect(uri, uri=True)
            version = self.conn.execute("PRAGMA user_version").fetchone()[0]
            if version != BLAME_SCHEMA_VERSION:
                raise ValueError(f"unsupported schema version {version}")
            self.conn.execute("SELECT 1 FROM files LIMIT 1").fetchone()
        except Exception as exc:
            print(f"[WARN] Ignoring blame metadata in {project_root}: {exc}", file=sys.stderr)
            self.close()

    def close(self):
        if self.conn is not None:
            self.conn.close()
            self.conn = None

    def load_file(self, rel_path, actual_path):
        if self.conn is None:
            return None
        db_path = display_path(rel_path)
        try:
            record = self.conn.execute(
                "SELECT line_count, sha256 FROM files WHERE path = ?", (db_path,)
            ).fetchone()
            if record is None:
                return None
            if file_sha256(actual_path) != record[1]:
                if db_path not in self.warned_files:
                    print(
                        f"[WARN] Ignoring stale blame metadata for {db_path} in {self.project_root}",
                        file=sys.stderr,
                    )
                    self.warned_files.add(db_path)
                return None
            rows = self.conn.execute(
                """
                SELECT br.final_start, br.line_count, br.original_start, br.original_path,
                       c.oid, c.kind, c.author_name, c.author_email, c.author_time,
                       c.author_tz, c.summary, c.boundary, r.remote_web,
                       r.commit_url_template
                FROM blame_ranges br
                JOIN commits c ON c.id = br.commit_id
                JOIN repositories r ON r.id = c.repository_id
                WHERE br.file_path = ?
                ORDER BY br.final_start
                """,
                (db_path,),
            ).fetchall()
            return FileBlame(rows)
        except (OSError, sqlite3.Error) as exc:
            if db_path not in self.warned_files:
                print(f"[WARN] Could not read blame metadata for {db_path}: {exc}", file=sys.stderr)
                self.warned_files.add(db_path)
            return None


class BlamePayloadBuilder:
    def __init__(self):
        self.commits = []
        self.commit_ids = {}
        self.records = []
        self.record_ids = {}

    def add(self, file_blame, line_number):
        if file_blame is None or line_number <= 0:
            return ""
        info = file_blame.lookup(line_number)
        if info is None:
            return ""
        commit_key = (
            info["oid"], info["kind"], info["author_name"], info["author_email"],
            info["author_time"], info["summary"], info["boundary"], info["url"],
        )
        commit_id = self.commit_ids.get(commit_key)
        if commit_id is None:
            commit_id = len(self.commits)
            self.commit_ids[commit_key] = commit_id
            self.commits.append(
                {
                    "oid": info["oid"],
                    "kind": info["kind"],
                    "author": info["author_name"],
                    "email": info["author_email"],
                    "time": info["author_time"],
                    "summary": info["summary"],
                    "boundary": info["boundary"],
                    "url": info["url"],
                }
            )
        record_key = (commit_id, info["original_path"], info["original_line"])
        record_id = self.record_ids.get(record_key)
        if record_id is None:
            record_id = len(self.records)
            self.record_ids[record_key] = record_id
            self.records.append(
                {"commit": commit_id, "path": info["original_path"], "line": info["original_line"]}
            )
        return str(record_id)

    def payload(self):
        return {"commits": self.commits, "records": self.records}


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


def render_code_line(text, line_number, diff_class, file_blame, blame_payload):
    blame_id = blame_payload.add(file_blame, line_number)
    classes = ["diff-line"]
    if diff_class:
        classes.append(f"diff-{diff_class}")
    if blame_id:
        classes.append("has-blame")
    attrs = f'class="{" ".join(classes)}"'
    if blame_id:
        attrs += f' data-blame="{blame_id}" tabindex="0"'
    return (
        f'<div {attrs}><span class="ln">{line_number}</span>'
        f'<span class="code">{escape_html(text)}</span></div>'
    )


def render_single_pane(lines, diff_class, file_blame, blame_payload):
    limited, truncated = collect_limited((line.rstrip("\n") for line in lines), MAX_DIFF_LINES)
    html_parts = []
    if truncated:
        html_parts.append(render_notice(f"Output truncated after {MAX_DIFF_LINES} lines."))
    for idx, line in enumerate(limited, 1):
        html_parts.append(render_code_line(line, idx, diff_class, file_blame, blame_payload))
    return '<div class="diff-pane single-pane">' + "\n".join(html_parts) + "</div>"


def render_diff_content(lines_a, lines_b, blame_a, blame_b, blame_payload):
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
            left_html.append(render_code_line(line[1:], left_ln, "del", blame_a, blame_payload))
            left_ln += 1
            right_html.append('<div class="diff-line diff-empty"><span class="ln">&nbsp;</span>&nbsp;</div>')
        elif line.startswith("+"):
            left_html.append('<div class="diff-line diff-empty"><span class="ln">&nbsp;</span>&nbsp;</div>')
            right_html.append(render_code_line(line[1:], right_ln, "add", blame_b, blame_payload))
            right_ln += 1
        elif line.startswith(" "):
            left_html.append(render_code_line(line[1:], left_ln, "", blame_a, blame_payload))
            right_html.append(render_code_line(line[1:], right_ln, "", blame_b, blame_payload))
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


def render_file_body(rel_path, status, proj_a, proj_b, blame_store_a, blame_store_b, blame_payload):
    file_a = os.path.join(proj_a, rel_path)
    file_b = os.path.join(proj_b, rel_path)
    blame_a = blame_store_a.load_file(rel_path, file_a) if os.path.isfile(file_a) else None
    blame_b = blame_store_b.load_file(rel_path, file_b) if os.path.isfile(file_b) else None

    if status == "added":
        return render_single_pane(read_file_lines(file_b), "add", blame_b, blame_payload)
    if status == "removed":
        return render_single_pane(read_file_lines(file_a), "del", blame_a, blame_payload)
    if status == "modified":
        return render_diff_content(
            read_file_lines(file_a), read_file_lines(file_b), blame_a, blame_b, blame_payload
        )
    return '<p class="diff-note">File content is identical.</p>'


def write_detail_page(path, rel_path, status, proj_a, proj_b, blame_store_a, blame_store_b):
    rel_display = display_path(rel_path)
    blame_payload = BlamePayloadBuilder()
    body = render_file_body(
        rel_path, status, proj_a, proj_b, blame_store_a, blame_store_b, blame_payload
    )
    blame_json = safe_json_dumps(blame_payload.payload())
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
.diff-line.has-blame {{ cursor: help; }}
.diff-line.has-blame:hover, .diff-line.has-blame:focus {{ outline: 1px solid #54aeff; outline-offset: -1px; }}
.diff-line.has-blame .ln::after {{ content: "•"; color: #0969da; margin-left: 4px; }}
.diff-add {{ background: #dafbe1; color: #116329; }}
.diff-del {{ background: #ffebe9; color: #82071e; }}
.diff-empty {{ background: #f6f8fa; }}
.diff-hunk-header {{ background: #ddf4ff; color: #0969da; padding: 2px 8px; font-weight: 700; }}
#blame-tooltip {{ display: none; position: fixed; z-index: 1000; max-width: min(620px, calc(100vw - 24px)); padding: 10px 12px; border: 1px solid #8c959f; border-radius: 7px; background: #24292f; color: #f6f8fa; box-shadow: 0 8px 24px rgba(140,149,159,.35); font: 12px/1.45 -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; overflow-wrap: anywhere; }}
#blame-tooltip.visible {{ display: block; }}
.blame-summary {{ font-weight: 700; font-size: 13px; margin-bottom: 7px; }}
.blame-row {{ display: grid; grid-template-columns: 70px minmax(0, 1fr); gap: 8px; margin-top: 3px; }}
.blame-label {{ color: #afb8c1; }}
#blame-tooltip a {{ color: #58a6ff; }}
</style>
</head>
<body>
<h3 class="diff-title"><span class="path">{escape_html(rel_display)}</span><span class="status status-{status}">{status_upper}</span></h3>
{body}
<div id="blame-tooltip" role="tooltip"></div>
<script id="blame-data" type="application/json">{blame_json}</script>
<script>
const blameData = JSON.parse(document.getElementById("blame-data").textContent);
const blameTooltip = document.getElementById("blame-tooltip");
let hideTimer = 0;

function addTooltipRow(label, value, href) {{
  if (!value) return;
  const row = document.createElement("div");
  row.className = "blame-row";
  const labelNode = document.createElement("span");
  labelNode.className = "blame-label";
  labelNode.textContent = label;
  const valueNode = href ? document.createElement("a") : document.createElement("span");
  valueNode.textContent = value;
  if (href) {{
    valueNode.href = href;
    valueNode.target = "_blank";
    valueNode.rel = "noopener noreferrer";
  }}
  row.append(labelNode, valueNode);
  blameTooltip.appendChild(row);
}}

function showBlame(line) {{
  window.clearTimeout(hideTimer);
  const record = blameData.records[Number(line.dataset.blame)];
  if (!record) return;
  const commit = blameData.commits[record.commit];
  if (!commit) return;
  blameTooltip.replaceChildren();
  const summary = document.createElement("div");
  summary.className = "blame-summary";
  summary.textContent = commit.kind === "uncommitted" ? "Not committed" : (commit.summary || "Commit");
  blameTooltip.appendChild(summary);
  if (commit.kind !== "uncommitted") {{
    addTooltipRow("Commit", commit.oid, commit.url);
    const author = commit.email ? `${{commit.author}} <${{commit.email}}>` : commit.author;
    addTooltipRow("Author", author, "");
    addTooltipRow("Time", commit.time, "");
  }}
  addTooltipRow("Original", `${{record.path}}:${{record.line}}`, "");
  if (commit.boundary) addTooltipRow("History", "Boundary commit", "");
  blameTooltip.classList.add("visible");
  blameTooltip.style.left = "12px";
  blameTooltip.style.top = "12px";
  const lineRect = line.getBoundingClientRect();
  const tipRect = blameTooltip.getBoundingClientRect();
  const left = Math.max(8, Math.min(lineRect.left + 58, window.innerWidth - tipRect.width - 8));
  let top = lineRect.bottom + 6;
  if (top + tipRect.height > window.innerHeight - 8) top = Math.max(8, lineRect.top - tipRect.height - 6);
  blameTooltip.style.left = `${{left}}px`;
  blameTooltip.style.top = `${{top}}px`;
}}

function scheduleHide() {{
  window.clearTimeout(hideTimer);
  hideTimer = window.setTimeout(() => blameTooltip.classList.remove("visible"), 120);
}}

document.addEventListener("mouseover", event => {{
  const line = event.target.closest(".diff-line.has-blame");
  if (line && !line.contains(event.relatedTarget)) showBlame(line);
}});
document.addEventListener("mouseout", event => {{
  const line = event.target.closest(".diff-line.has-blame");
  if (line && !line.contains(event.relatedTarget) && !blameTooltip.contains(event.relatedTarget)) scheduleHide();
}});
document.addEventListener("focusin", event => {{
  const line = event.target.closest(".diff-line.has-blame");
  if (line) showBlame(line);
}});
document.addEventListener("focusout", event => {{
  if (event.target.closest(".diff-line.has-blame")) scheduleHide();
}});
document.addEventListener("keydown", event => {{
  if (event.key === "Escape") blameTooltip.classList.remove("visible");
}});
blameTooltip.addEventListener("mouseenter", () => window.clearTimeout(hideTimer));
blameTooltip.addEventListener("mouseleave", scheduleHide);
</script>
</body>
</html>"""
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)


def write_index_page(output_html, chunks_dir, file_entries, counts, proj_a, proj_b):
    chunks_base = os.path.basename(chunks_dir)
    file_info_json = safe_json_dumps(file_entries)
    chunk_base_json = safe_json_dumps(chunks_base + "/")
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
const chunkBase = {chunk_base_json};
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
    blame_store_a = BlameStore(proj_a)
    blame_store_b = BlameStore(proj_b)
    try:
        for idx, rel_path in enumerate(diff_files):
            key = f"f{idx}"
            detail_name = f"{key}.html"
            write_detail_page(
                os.path.join(chunks_dir, detail_name),
                rel_path,
                status_map[rel_path],
                proj_a,
                proj_b,
                blame_store_a,
                blame_store_b,
            )
            file_entries.append(
                {
                    "key": key,
                    "path": display_path(rel_path),
                    "status": status_map[rel_path],
                    "detail": detail_name,
                }
            )
    finally:
        blame_store_a.close()
        blame_store_b.close()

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
