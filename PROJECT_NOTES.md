# version_cmp Project Notes

This project is a small shell/Python toolkit for comparing two versions of a C/C++ style source project. It can:

- capture a `compile_commands.json` with `bear`
- extract source files plus header dependencies
- copy the participating files into a trimmed project tree
- generate preprocessed `.i` trees
- compare two trees and emit HTML or Markdown reports

The main entry point is:

```bash
./version_cmp.sh <subcommand> [args...]
```

Some existing Chinese help text in shell files is mojibake, but the command dispatch and current core behavior are usable.

## Command Map

| Subcommand | Implementation | Purpose |
| --- | --- | --- |
| `gen-db <build_cmd> <output_dir>` | `lib/gen_compile_db.sh` | Runs `bear --output <output_dir>/compile_commands.json -- <build_cmd>`. Requires `bear`. |
| `extract-src <compile_db> <output_list> [src_root]` | `lib/extract_sources.sh` | Reads compile DB entries, records source files, runs compiler with `-E -H` to collect headers, writes one absolute path per line. |
| `copy-proj [options] <src_root> <file_list> <dst_dir>` | `lib/copy_project.sh` | Copies files into a trimmed source tree and captures compact Git blame metadata by default. |
| `preprocess <src_root> <compile_db> <dst_dir>` | `lib/preprocess_project.sh` | Runs compiler preprocessing and writes `.i` files under `dst_dir`. |
| `diff <proj_a> <proj_b> <report_html>` | `lib/diff_report.py` | Generates an HTML report plus a sibling `<report>_chunks/` directory. |
| `diff-md <proj_a> <proj_b> <report_md>` | `lib/diff_report_md.py` | Generates a single Markdown diff report. |

## Typical Workflow

For each project version:

```bash
./version_cmp.sh gen-db "make -j8" ./db_a
./version_cmp.sh extract-src ./db_a/compile_commands.json ./src_files_a.txt /path/to/project_a
./version_cmp.sh copy-proj /path/to/project_a ./src_files_a.txt ./trimmed_a
./version_cmp.sh preprocess /path/to/project_a ./db_a/compile_commands.json ./preprocessed_a
```

Then compare either original trimmed source trees or preprocessed trees:

```bash
./version_cmp.sh diff ./trimmed_a ./trimmed_b ./report_src.html
./version_cmp.sh diff ./preprocessed_a ./preprocessed_b ./report_pp.html
./version_cmp.sh diff-md ./trimmed_a ./trimmed_b ./report_src.md
```

Use `diff` for browser review. Use `diff-md` when a single portable text artifact is easier to inspect.

## Important Path Rules

### `extract-src`

`extract-src` now follows these rules:

- It prefers `arguments` from `compile_commands.json`; otherwise it parses `command` with `shlex.split()`.
- If an entry's `file` is relative, it is resolved against that entry's `directory`, not the current shell directory.
- Header collection runs the compiler with `-E -H`.
- If `src_root` is provided, paths are filtered using `os.path.commonpath`, so a sibling like `/src2` is not treated as inside `/src`.
- A failed header collection for one compile entry does not abort the whole command. It prints warning counts and continues.

Recommended usage:

```bash
./version_cmp.sh extract-src ./db/compile_commands.json ./src_files.txt /absolute/project/root
```

Passing `src_root` is important if you want to avoid collecting system headers or files from neighboring projects.

For debugging header collection:

```bash
EXTRACT_SRC_DEBUG=1 ./version_cmp.sh extract-src ./db/compile_commands.json ./src_files.txt /project/root
```

### `copy-proj` and `__external__`

`copy-proj` preserves file identity for files outside `src_root`.

If a file in `src_files.txt` is under `src_root`, it is copied by project-relative path:

```text
/project/src/drivers/foo.c -> trimmed/drivers/foo.c
```

If a file is outside `src_root`, it is copied under `__external__`:

```text
/other/generated/config.h -> trimmed/__external__/other/generated/config.h
```

This is intentional. It prevents same-basename files from overwriting each other. Seeing `__external__` means either:

- the compile DB really references files outside `src_root`
- `extract-src` was run without the intended `src_root`
- `copy-proj` was given a different `src_root` from the one used for extraction

To inspect external entries:

```bash
grep -v "^/path/to/src_root/" src_files.txt | head -50
find trimmed/__external__ -type f | head -50
```

`copy-proj` does not clear `dst_dir` before copying. If file counts look too high, remove the destination first:

```bash
rm -rf ./trimmed_a
./version_cmp.sh copy-proj /project ./src_files.txt ./trimmed_a
```

### Lightweight Git blame metadata

`copy-proj` captures blame for tracked files inside `src_root` by default. It writes one sidecar database:

```text
trimmed/.version_cmp/blame.sqlite3
```

The database contains deduplicated commits and continuous line ranges from `git blame --incremental`; it never contains `.git` objects or another copy of the source. Blame uses the copied file as `--contents`, so committed lines point to their commit while local edits appear as `Not committed`. Files outside `src_root`, untracked files, and files without Git metadata are skipped without failing the copy.

Disable capture when it is not needed:

```bash
./version_cmp.sh copy-proj --no-blame /project ./src_files.txt ./trimmed
```

GitHub, GitLab.com, and Gitee commit links are inferred from `origin`. For a self-hosted service, provide a template containing `{commit}` and optionally `{remote}`:

```bash
./version_cmp.sh copy-proj \
  --commit-url-template '{remote}/-/commit/{commit}' \
  /project ./src_files.txt ./trimmed
```

HTML diff reports automatically read the sidecars from both projects. Hover or focus a code line with a blue blame marker to see its full commit, summary, author, time, and original location. Reports remain usable when either side has no blame database. Markdown reports ignore the internal metadata but do not render blame details.

## Cross Compilation

Both `extract-src` header collection and `preprocess` share the same compiler selection behavior:

1. `PREPROCESS_CC` wins if set.
2. `CROSS_COMPILE` is used as a prefix for common compiler names:
   - `gcc` or `cc` -> `${CROSS_COMPILE}gcc`
   - `g++` or `c++` -> `${CROSS_COMPILE}g++`
   - `clang` -> `${CROSS_COMPILE}clang`
   - `clang++` -> `${CROSS_COMPILE}clang++`
3. Otherwise the compiler recorded in `compile_commands.json` is used.

Example:

```bash
CROSS_COMPILE=/opt/toolchain/bin/aarch64-linux-gnu- \
  ./version_cmp.sh preprocess /project ./db/compile_commands.json ./preprocessed
```

Use `PREPROCESS_CC` when the desired compiler is not expressible as a simple prefix:

```bash
PREPROCESS_CC=/opt/custom/bin/my-gcc \
  ./version_cmp.sh extract-src ./db/compile_commands.json ./src_files.txt /project
```

## Diff Reports

### HTML

`diff` writes:

```text
report.html
report_chunks/f0.html
report_chunks/f1.html
...
```

Keep the HTML file and its `_chunks` directory together. The main HTML contains only the summary, filters, path search, and changed-file index. Per-file diff details are loaded one at a time in an iframe from the `_chunks` directory, so large reports do not force the browser to parse every diff at once.

The changed-file list renders in batches and supports status filtering, path regex search, and path regex exclusion. Search and exclusion are applied together. Single-file details are truncated after 2000 diff/output lines by default to keep individual pages responsive.

Internal HTML keys are stable unique IDs like `f0`, `f1`, etc. This avoids collisions between paths such as:

```text
a-b.c
a_b.c
a/b.c
```

Displayed paths are unchanged.

### Markdown

`diff-md` writes an index Markdown file plus a sibling detail directory:

```text
report.md
report_files/f0.md
report_files/f1.md
...
```

Keep the Markdown file and its `_files` directory together. The index contains the summary and links to one child Markdown file per changed file. Modified-file diffs are truncated after 2000 diff lines by default. Added or removed file previews are truncated after 5000 characters by default.

## Lightweight Tests

Fast regression entry point:

```bash
bash test/test_smoke.sh
```

It runs:

- `test_extract_sources_paths.sh`
- `test_extract_sources_cross.sh`
- `test_copy_project_no_collision.sh`
- `test_preprocess_no_false_skip.sh`
- `test_cross_preprocess.sh`
- `test_diff_key_collision.sh`
- `test_git_blame.sh`
- a small `diff-md` smoke
- a small `gen-db` smoke if `bear` is installed, otherwise it prints skip

Syntax and Python compile checks:

```bash
bash -n lib/extract_sources.sh test/test_*.sh
python3 -m py_compile lib/diff_report.py lib/diff_report_md.py
```

On this Windows workspace, Bash commands may need to be run through WSL:

```powershell
wsl.exe bash -lc 'cd /mnt/d/code/version_cmp && bash test/test_smoke.sh'
```

## Known Caveats

- The working directory currently has no `.git` metadata, so use file-level inspection rather than git history.
- Some old large workspaces exist under names like `test_workspace*` and `kernel_test*`; avoid broad recursive searches from repo root unless excluding those directories.
- Existing long-running scripts `test/test_with_linux.sh` and `test/test_with_zlib.sh` are integration-style tests and can do large IO. Prefer `test/test_smoke.sh` for normal regression.
- Several shell help strings are mojibake. The newer notes and tests use plain ASCII/UTF-8 text.
- `gen-db` requires `bear`; the smoke test skips it when unavailable.

## Quick Troubleshooting

File count in copied tree is larger than `src_files.txt`:

- Check whether destination was reused without clearing.
- Inspect `__external__`.
- Confirm `extract-src` and `copy-proj` used the same `src_root`.

Headers are missing from `src_files.txt`:

- Run with `EXTRACT_SRC_DEBUG=1`.
- Check whether the recorded compiler can preprocess that file.
- Check include paths in `compile_commands.json`.
- If cross compiling, set `CROSS_COMPILE` or `PREPROCESS_CC`.

Preprocessed output has unexpected `__external__`:

- The compile DB contains source files outside `src_root`.
- Verify `directory` and `file` fields in `compile_commands.json`.

HTML report opens but diffs do not load:

- Make sure the sibling `<report>_chunks/` directory is next to the HTML file.
- If moving the report, move both the HTML and chunk directory.
