#!/usr/bin/env python3
"""Capture compact Git blame metadata for a copied project tree."""

import argparse
import concurrent.futures
import hashlib
import os
import re
import shutil
import sqlite3
import string
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit


SCHEMA_VERSION = 1
ZERO_OID_RE = re.compile(r"^0+$")
BLAME_HEADER_RE = re.compile(r"^([0-9a-f]+) (\d+) (\d+)(?: (\d+))?$")
MAX_WORKERS = min(4, os.cpu_count() or 1)


def warn(message):
    print(f"[WARN] {message}", file=sys.stderr)


def run_git(repo, *args):
    return subprocess.run(
        ["git", "-C", repo, "-c", "core.quotePath=false", *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def is_under(path, root):
    try:
        return os.path.commonpath([os.path.realpath(path), root]) == root
    except ValueError:
        return False


def read_mapping(path):
    with open(path, "rb") as f:
        parts = f.read().split(b"\0")
    if parts and parts[-1] == b"":
        parts.pop()
    if len(parts) % 2:
        raise ValueError("copy mapping has an incomplete record")
    return [
        (os.fsdecode(parts[idx]), os.fsdecode(parts[idx + 1]))
        for idx in range(0, len(parts), 2)
    ]


def validate_template(template):
    if not template:
        return
    fields = set()
    try:
        for _, field, _, _ in string.Formatter().parse(template):
            if field:
                fields.add(field)
    except ValueError as exc:
        raise ValueError(f"invalid commit URL template: {exc}") from exc
    unknown = fields - {"remote", "commit"}
    if unknown:
        raise ValueError(f"unsupported commit URL placeholder(s): {', '.join(sorted(unknown))}")
    if "commit" not in fields:
        raise ValueError("commit URL template must contain {commit}")


def normalize_remote(raw):
    raw = raw.strip()
    if not raw:
        return ""

    host = ""
    path = ""
    if "://" not in raw:
        match = re.match(r"^(?:[^@/]+@)?([^:]+):(.+)$", raw)
        if not match:
            return ""
        host, path = match.groups()
    else:
        parsed = urlsplit(raw)
        if parsed.scheme not in {"http", "https", "ssh", "git"} or not parsed.hostname:
            return ""
        host = parsed.hostname
        try:
            port = parsed.port
        except ValueError:
            return ""
        if port and parsed.scheme in {"http", "https"}:
            host = f"{host}:{port}"
        path = parsed.path

    if host.lower() == "ssh.github.com":
        host = "github.com"
    path = path.strip("/")
    if path.endswith(".git"):
        path = path[:-4]
    if not path:
        return ""
    return f"https://{host}/{path}"


def automatic_url_template(remote):
    if not remote:
        return ""
    host = (urlsplit(remote).hostname or "").lower()
    if host in {"github.com", "gitee.com"}:
        return "{remote}/commit/{commit}"
    if host == "gitlab.com":
        return "{remote}/-/commit/{commit}"
    return ""


def decode_filename(value):
    if len(value) < 2 or not (value.startswith('"') and value.endswith('"')):
        return value
    source = value[1:-1]
    out = bytearray()
    idx = 0
    escapes = {
        "a": 7,
        "b": 8,
        "t": 9,
        "n": 10,
        "v": 11,
        "f": 12,
        "r": 13,
        "\\": 92,
        '"': 34,
    }
    while idx < len(source):
        char = source[idx]
        if char != "\\":
            out.extend(char.encode("utf-8", errors="replace"))
            idx += 1
            continue
        idx += 1
        if idx >= len(source):
            out.append(92)
            break
        char = source[idx]
        if char in escapes:
            out.append(escapes[char])
            idx += 1
        elif char in "01234567":
            end = idx + 1
            while end < min(idx + 3, len(source)) and source[end] in "01234567":
                end += 1
            out.append(int(source[idx:end], 8))
            idx = end
        else:
            out.extend(char.encode("utf-8", errors="replace"))
            idx += 1
    return out.decode("utf-8", errors="replace")


def parse_incremental(output):
    lines = output.splitlines()
    ranges = []
    commit_cache = {}
    idx = 0
    while idx < len(lines):
        header = BLAME_HEADER_RE.match(lines[idx])
        if not header:
            idx += 1
            continue
        oid, original_start, final_start, count = header.groups()
        idx += 1
        fields = {}
        original_path = ""
        while idx < len(lines) and not BLAME_HEADER_RE.match(lines[idx]):
            line = lines[idx]
            idx += 1
            if " " in line:
                key, value = line.split(" ", 1)
            else:
                key, value = line, ""
            if key == "filename":
                original_path = decode_filename(value)
                break
            fields[key] = value

        cached = commit_cache.setdefault(oid, {})
        cached.update(fields)
        if not original_path:
            original_path = cached.get("filename", "")
        else:
            cached["filename"] = original_path
        range_count = int(count or 1)
        ranges.append(
            {
                "oid": oid,
                "original_start": int(original_start),
                "final_start": int(final_start),
                "line_count": range_count,
                "original_path": original_path,
                "commit": dict(cached),
            }
        )
    ranges.sort(key=lambda item: item["final_start"])
    return ranges


def file_fingerprint(path):
    digest = hashlib.sha256()
    newline_count = 0
    size = 0
    last = b""
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
            newline_count += chunk.count(b"\n")
            size += len(chunk)
            last = chunk[-1:]
    line_count = newline_count + (1 if size and last != b"\n" else 0)
    return digest.hexdigest(), line_count


def discover_repo(source_path, src_root, cache):
    directory = os.path.dirname(source_path)
    probe = directory
    marker_root = ""
    while is_under(probe, src_root):
        if os.path.lexists(os.path.join(probe, ".git")):
            marker_root = probe
            break
        if probe == src_root:
            break
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent

    cache_key = marker_root or "__src_root_parent_repo__"
    if cache_key in cache:
        return cache[cache_key]
    start = marker_root or src_root
    result = run_git(start, "rev-parse", "--show-toplevel")
    if result.returncode:
        cache[cache_key] = ""
    else:
        cache[cache_key] = os.path.realpath(result.stdout.strip())
    return cache[cache_key]


def repository_info(repo, override_template):
    head_result = run_git(repo, "rev-parse", "HEAD")
    head = head_result.stdout.strip() if head_result.returncode == 0 else ""
    remote_result = run_git(repo, "config", "--get", "remote.origin.url")
    remote = normalize_remote(remote_result.stdout) if remote_result.returncode == 0 else ""
    template = override_template or automatic_url_template(remote)
    return {"root": repo, "head": head, "remote": remote, "template": template}


def capture_one(task):
    source_path = task["source_path"]
    copied_path = task["copied_path"]
    repo = task["repo"]["root"]
    repo_path = os.path.relpath(source_path, repo).replace(os.sep, "/")

    digest, line_count = file_fingerprint(copied_path)
    if line_count == 0:
        return {
            "status": "ok",
            "path": task["dest_path"],
            "repo": task["repo"],
            "repo_path": repo_path,
            "digest": digest,
            "line_count": 0,
            "ranges": [],
        }

    result = run_git(
        repo,
        "blame",
        "--incremental",
        "--contents",
        copied_path,
        "--",
        repo_path,
    )
    if result.returncode:
        detail = result.stderr.strip().splitlines()
        return {
            "status": "failed",
            "path": task["dest_path"],
            "error": detail[-1] if detail else f"git blame exited {result.returncode}",
        }

    ranges = parse_incremental(result.stdout)
    expected = 1
    for item in ranges:
        if item["final_start"] != expected:
            return {"status": "failed", "path": task["dest_path"], "error": "non-contiguous blame output"}
        expected += item["line_count"]
    if expected - 1 != line_count:
        return {"status": "failed", "path": task["dest_path"], "error": "blame line count mismatch"}

    return {
        "status": "ok",
        "path": task["dest_path"],
        "repo": task["repo"],
        "repo_path": repo_path,
        "digest": digest,
        "line_count": line_count,
        "ranges": ranges,
    }


def create_schema(conn):
    conn.executescript(
        """
        PRAGMA journal_mode=OFF;
        PRAGMA synchronous=OFF;
        PRAGMA foreign_keys=ON;
        CREATE TABLE meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        ) WITHOUT ROWID;
        CREATE TABLE repositories (
            id INTEGER PRIMARY KEY,
            head_commit TEXT NOT NULL,
            remote_web TEXT NOT NULL,
            commit_url_template TEXT NOT NULL
        );
        CREATE TABLE commits (
            id INTEGER PRIMARY KEY,
            repository_id INTEGER NOT NULL REFERENCES repositories(id),
            oid TEXT NOT NULL,
            kind TEXT NOT NULL,
            author_name TEXT NOT NULL,
            author_email TEXT NOT NULL,
            author_time INTEGER,
            author_tz TEXT NOT NULL,
            summary TEXT NOT NULL,
            boundary INTEGER NOT NULL DEFAULT 0,
            UNIQUE(repository_id, oid)
        );
        CREATE TABLE files (
            path TEXT PRIMARY KEY,
            repository_id INTEGER NOT NULL REFERENCES repositories(id),
            repository_path TEXT NOT NULL,
            line_count INTEGER NOT NULL,
            sha256 TEXT NOT NULL
        ) WITHOUT ROWID;
        CREATE TABLE blame_ranges (
            file_path TEXT NOT NULL REFERENCES files(path),
            final_start INTEGER NOT NULL,
            line_count INTEGER NOT NULL,
            commit_id INTEGER NOT NULL REFERENCES commits(id),
            original_start INTEGER NOT NULL,
            original_path TEXT NOT NULL,
            PRIMARY KEY(file_path, final_start)
        ) WITHOUT ROWID;
        """
    )
    conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
    conn.execute("INSERT INTO meta(key, value) VALUES('schema_version', ?)", (str(SCHEMA_VERSION),))


def insert_capture(conn, capture, repo_ids, commit_ids):
    repo_root = capture["repo"]["root"]
    repo_id = repo_ids[repo_root]
    conn.execute(
        "INSERT INTO files(path, repository_id, repository_path, line_count, sha256) VALUES(?, ?, ?, ?, ?)",
        (capture["path"], repo_id, capture["repo_path"], capture["line_count"], capture["digest"]),
    )
    for item in capture["ranges"]:
        oid = item["oid"]
        commit_key = (repo_id, oid)
        commit_id = commit_ids.get(commit_key)
        if commit_id is None:
            fields = item["commit"]
            is_uncommitted = bool(ZERO_OID_RE.match(oid))
            author_time = fields.get("author-time")
            try:
                author_time = int(author_time) if author_time else None
            except ValueError:
                author_time = None
            cursor = conn.execute(
                """
                INSERT INTO commits(
                    repository_id, oid, kind, author_name, author_email,
                    author_time, author_tz, summary, boundary
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    repo_id,
                    oid,
                    "uncommitted" if is_uncommitted else "commit",
                    "" if is_uncommitted else fields.get("author", ""),
                    "" if is_uncommitted else fields.get("author-mail", "").strip("<>"),
                    None if is_uncommitted else author_time,
                    "" if is_uncommitted else fields.get("author-tz", ""),
                    "Not committed" if is_uncommitted else fields.get("summary", ""),
                    1 if "boundary" in fields else 0,
                ),
            )
            commit_id = cursor.lastrowid
            commit_ids[commit_key] = commit_id
        conn.execute(
            """
            INSERT INTO blame_ranges(
                file_path, final_start, line_count, commit_id, original_start, original_path
            ) VALUES(?, ?, ?, ?, ?, ?)
            """,
            (
                capture["path"],
                item["final_start"],
                item["line_count"],
                commit_id,
                item["original_start"],
                item["original_path"] or capture["repo_path"],
            ),
        )


def build_store(args):
    src_root = os.path.realpath(args.src_root)
    dst_root = os.path.realpath(args.dst_root)
    mappings_by_dest = {}
    for source_path, dest_path in read_mapping(args.mapping):
        mappings_by_dest[dest_path] = source_path
    mappings = [(source_path, dest_path) for dest_path, source_path in mappings_by_dest.items()]
    candidates = []
    skipped_external = 0
    repo_cache = {}
    repos = {}

    for source_path, dest_path in mappings:
        source_path = os.path.realpath(source_path)
        copied_path = os.path.realpath(os.path.join(dst_root, dest_path))
        if not is_under(copied_path, dst_root):
            continue
        if not is_under(source_path, src_root):
            skipped_external += 1
            continue
        if not os.path.isfile(copied_path):
            continue
        repo_root = discover_repo(source_path, src_root, repo_cache)
        if not repo_root:
            continue
        if repo_root not in repos:
            repos[repo_root] = repository_info(repo_root, args.commit_url_template)
        candidates.append(
            {
                "source_path": source_path,
                "copied_path": copied_path,
                "dest_path": dest_path.replace(os.sep, "/"),
                "repo": repos[repo_root],
            }
        )

    tracked_by_repo = {}
    for repo_root in repos:
        result = run_git(repo_root, "ls-files", "-z")
        if result.returncode:
            tracked_by_repo[repo_root] = set()
        else:
            tracked_by_repo[repo_root] = {
                path.replace(os.sep, "/") for path in result.stdout.split("\0") if path
            }

    eligible = []
    untracked_count = 0
    for task in candidates:
        repo_root = task["repo"]["root"]
        repo_path = os.path.relpath(task["source_path"], repo_root).replace(os.sep, "/")
        if repo_path not in tracked_by_repo[repo_root]:
            untracked_count += 1
            continue
        eligible.append(task)

    if not eligible:
        print(
            "[OK] Git blame metadata: captured 0, "
            f"untracked {untracked_count}, external {skipped_external}, failed 0"
        )
        return

    output_dir = os.path.dirname(os.path.abspath(args.output))
    os.makedirs(output_dir, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(prefix="blame-", suffix=".sqlite3.tmp", dir=output_dir)
    os.close(fd)
    conn = None
    try:
        conn = sqlite3.connect(temp_path)
        create_schema(conn)
        repo_ids = {}
        for repo_root, repo in repos.items():
            cursor = conn.execute(
                "INSERT INTO repositories(head_commit, remote_web, commit_url_template) VALUES(?, ?, ?)",
                (repo["head"], repo["remote"], repo["template"]),
            )
            repo_ids[repo_root] = cursor.lastrowid

        ok_count = 0
        failed = []
        commit_ids = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
            futures = [executor.submit(capture_one, task) for task in eligible]
            for future in concurrent.futures.as_completed(futures):
                try:
                    result = future.result()
                except Exception as exc:
                    failed.append(("<unknown>", str(exc)))
                    continue
                if result["status"] == "ok":
                    insert_capture(conn, result, repo_ids, commit_ids)
                    ok_count += 1
                else:
                    failed.append((result["path"], result.get("error", "unknown error")))

        stats = {
            "eligible_files": len(eligible),
            "captured_files": ok_count,
            "untracked_files": untracked_count,
            "external_files": skipped_external,
            "failed_files": len(failed),
        }
        for key, value in stats.items():
            conn.execute("INSERT INTO meta(key, value) VALUES(?, ?)", (key, str(value)))
        conn.commit()
        conn.close()
        conn = None
        os.replace(temp_path, args.output)

        for path, error in failed[:20]:
            warn(f"blame failed for {path}: {error}")
        if len(failed) > 20:
            warn(f"{len(failed) - 20} additional blame failures omitted")
        print(
            "[OK] Git blame metadata: "
            f"captured {ok_count}, untracked {untracked_count}, "
            f"external {skipped_external}, failed {len(failed)}"
        )
    finally:
        if conn is not None:
            conn.close()
        if os.path.exists(temp_path):
            os.unlink(temp_path)


def main():
    parser = argparse.ArgumentParser(description="Capture compact Git blame metadata")
    parser.add_argument("--src-root", required=True)
    parser.add_argument("--dst-root", required=True)
    parser.add_argument("--mapping", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--commit-url-template", default="")
    args = parser.parse_args()

    try:
        validate_template(args.commit_url_template)
    except ValueError as exc:
        parser.error(str(exc))

    if shutil.which("git") is None:
        warn("git is not available; blame metadata was not generated")
        return

    try:
        build_store(args)
    except Exception as exc:
        warn(f"could not generate blame metadata: {exc}")
        sys.exit(1)


if __name__ == "__main__":
    main()
