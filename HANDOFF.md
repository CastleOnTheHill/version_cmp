# Git Blame HTML Integration Handoff

## Status

Implementation is complete and regression-tested. `copy-proj` now captures compact Git blame metadata for the copied source snapshot, and `diff` exposes that metadata through per-line hover/focus details in the generated HTML report.

## User-facing behavior

Blame capture is enabled by default:

```bash
./version_cmp.sh copy-proj /project ./src_files.txt ./trimmed
```

The generated project contains one internal sidecar:

```text
trimmed/.version_cmp/blame.sqlite3
```

No `.git` directory, Git object, or duplicate source content is stored. Disable capture when required:

```bash
./version_cmp.sh copy-proj --no-blame /project ./src_files.txt ./trimmed
```

GitHub, GitLab.com, and Gitee commit links are inferred from `origin`. Self-hosted services can provide a template:

```bash
./version_cmp.sh copy-proj \
  --commit-url-template '{remote}/-/commit/{commit}' \
  /project ./src_files.txt ./trimmed
```

The template must contain `{commit}` and may contain `{remote}`.

## Implementation design

- `lib/git_blame_store.py` receives the exact successful source-to-destination mapping from `copy_project.sh` through a NUL-delimited temporary file.
- It runs `git blame --incremental --contents <copied-file>` with at most four workers. This associates blame with the copied snapshot instead of a potentially changing working tree.
- Committed lines reference their full commit SHA. Locally modified lines use an explicit `uncommitted` record.
- Files outside `src_root` and untracked files are copied normally but omitted from blame. Nested repositories inside `src_root` are detected and captured independently.
- Repository URLs are normalized and stripped of credentials before storage. No network request is made to verify that a commit exists remotely.
- SQLite stores repositories, deduplicated commits, copied files, SHA-256 fingerprints, and continuous blame ranges. The schema version is recorded with `PRAGMA user_version = 1`.
- The sidecar is built in a temporary database and atomically installed. Reusing a destination removes old metadata first, so stale rows cannot survive a new `copy-proj` run.

## HTML integration

- `lib/diff_report.py` opens each sidecar read-only and validates its schema.
- A copied file's SHA-256 must match the stored fingerprint before its blame is used. Missing, corrupt, unsupported, or stale metadata only produces a warning; normal diff generation continues.
- Old and New panes use their respective blame databases. Added files use B and removed files use A.
- Only blame records referenced by rendered diff lines are embedded in each lazy-loaded HTML chunk.
- Lines with blame have a blue gutter marker. Mouse hover or keyboard focus shows full SHA, summary, author, author time, original path/line, boundary state, and a commit link when available.
- Commit metadata is serialized with script-safe JSON and rendered through DOM `textContent`. Generated links are restricted to HTTP(S).
- Both HTML and Markdown scanners exclude the root `.version_cmp/` directory from comparison counts and output.

## Compatibility and failure policy

- Existing positional `copy-proj <src_root> <file_list> <dst_dir>` calls remain valid.
- Git absence, non-Git projects, untracked files, and individual blame failures do not fail source copying.
- `.version_cmp/` is reserved for tool metadata.
- Preprocessed `.i` projects do not receive blame mappings; the feature applies only to copied original-source projects.
- Markdown reports ignore the metadata and do not render blame details.

## Tests and verification

The new `test/test_git_blame.sh` covers:

- compact range storage and commit deduplication;
- committed and dirty lines;
- nested repositories, untracked files, empty files, and external files;
- automatic GitLab URLs and custom URL templates;
- safe serialization of a commit summary containing `</script>`;
- HTML hover payloads and exclusion from HTML/Markdown counts;
- SHA-256 stale-metadata rejection;
- `--no-blame` cleanup and invalid-template rejection.

Final verification completed successfully:

```bash
bash test/test_smoke.sh
bash -n version_cmp.sh lib/*.sh test/test_*.sh
python3 -m py_compile lib/diff_report.py lib/diff_report_md.py lib/git_blame_store.py
git diff --check
```

The smoke suite's existing Bear test needs permission to create its local gRPC socket; it passed when run outside the restricted socket sandbox.

## Main files changed

- `lib/git_blame_store.py`: blame capture, normalization, storage, and schema.
- `lib/copy_project.sh`: new options, copy mapping, metadata lifecycle, and best-effort invocation.
- `lib/diff_report.py`: sidecar reader, fingerprint checks, line mapping, safe payload, and tooltip UI.
- `lib/diff_report_md.py`: internal metadata exclusion.
- `test/test_git_blame.sh` and `test/test_smoke.sh`: regression coverage.
- `version_cmp.sh`, `lib/common.sh`, and `PROJECT_NOTES.md`: CLI help and documentation.
