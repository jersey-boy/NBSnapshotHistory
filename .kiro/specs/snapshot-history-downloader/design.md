# Design: NationBuilder Snapshot History Downloader

## Overview

The system is a small set of standalone Python 3 scripts that share a common
HTML-parsing approach. They operate on locally saved copies of NationBuilder's
backups admin listing (one HTML file per year) and download the referenced
`pg_dump` archives using the operator's browser session cookie.

The design favors zero third-party dependencies beyond `requests`, standard
library parsing (`html.parser`), deterministic filenames, and interrupt-safe
downloads. There is no server component and no persistent state beyond the
downloaded files themselves; "resume" is achieved simply by skipping filenames
that already exist on disk.

## Architecture

```
                saved HTML (downloadlinksYYYY.txt)
                             |
                             v
                   +---------------------+
                   |  HTML table parser  |   html.parser.HTMLParser
                   |  (rows: href,       |
                   |   requester,        |
                   |   comment)          |
                   +----------+----------+
                              |
        +---------------------+----------------------+
        |                     |                      |
        v                     v                      v
+----------------+  +-------------------+  +---------------------+
| download_      |  | gapfill.py        |  | coverage_report.py  |
| snapshots.py   |  | (one file per     |  | (read-only ISO-week |
| (weekly select)|  |  missing week)    |  |  coverage report)   |
+-------+--------+  +---------+---------+  +----------+----------+
        |                     |                       (no download)
        +----------+----------+
                   v
        authenticated GET (Cookie header)
        -> follows redirect to S3 signed URL
        -> stream to .part -> rename to .dump
```

### Components

1. **HTML table parser** (present in each script)
   - Subclasses `html.parser.HTMLParser`.
   - Tracks the current `<tr>`, the index of each `<td>`, and the `<td>` that
     holds the download `<a>`.
   - Derives the Requester as the cell before the download cell and the Comment
     as the cell after it.
   - Robustness: starting a row on a bare `<td>` (recovers HTML copied mid-row)
     and flushing a pending row at end-of-input (recovers a missing `</tr>`).

2. **`download_snapshots.py`** — the primary tool
   - Selects rows whose comment contains "weekly snapshot".
   - Derives `nationbuilder-snapshot-YYYY-MM-DD.dump` filenames, repairing a
     3-digit-year typo when present.
   - Supports `--dry-run`, `--limit N`, `--html`, `--out`, and cookie via
     `--cookie-file` / `--cookie` / `$NB_COOKIE`.

3. **`gapfill.py`** — supplementary tool
   - Computes ISO weeks already covered by weekly snapshots.
   - For each uncovered week, selects the earliest Shari Temple ad-hoc snapshot.
   - Appends `HHMM` to filenames when a comment carries a time.

4. **`coverage_report.py`** — read-only reporting
   - Scans all `downloadlinks*.txt`, maps every dated row to an ISO week, and
     lists weeks in the overall span with zero coverage.

5. **`analyze_shari.py`** — ad-hoc investigation helper
   - Lists rows by requester to scope gap-filling. Retained for reference.

6. **`extract_signups.py`** — per-snapshot single-table extractor (cross-platform)
   - Loops over every `nationbuilder-snapshot-*.dump`, restores only the
     `signups` table into a throwaway database, exports it to a per-date CSV in
     `signuptables/`, then drops the database. See "Extraction pipeline" below.
   - Drives the PostgreSQL CLIs (`createdb`, `pg_restore`, `psql`, `dropdb`) via
     `subprocess`, resolving them from `PATH` or from a `--pg-bin` directory, so
     it runs on macOS, Linux, and Windows.
   - `extract_signups.ps1` is the original Windows-only PowerShell version,
     retained for reference; the Python script is the supported implementation.

7. **`verify_signups_csvs.py`** — read-only CSV verifier
   - Confirms one CSV per dump, consistent headers, and reports row-count
     statistics across all extracted CSVs.

## Data model

A parsed row is:

```
Row {
  requester:     str | None   # e.g. "Shari Temple"
  download_href: str          # "/admin/backups/<id>/download"
  comment:       str | None   # e.g. "2025-08-21 weekly snapshot"
}
```

Selection produces tuples of `(download_href, comment, date)` for the primary
tool, and `(iso_week, date, time, row, corrected_date)` for gap filling.

## Filename derivation

| Case | Example comment | Filename |
|------|-----------------|----------|
| Clean ISO date | `2025-08-21 weekly snapshot` | `nationbuilder-snapshot-2025-08-21.dump` |
| Dropped year digit | `205-03-21 weekly snapshot` | `nationbuilder-snapshot-2025-03-21.dump` |
| Same-day collision | `2023-05-30 9:00 snapshot` | `nationbuilder-snapshot-2023-05-30-0900.dump` |
| Known misplaced date | `2023-03-09 9:00 snapshot` (a gap week) | corrected to `2023-04-09` via override map |
| No date | free-text comment | sanitized fallback name |

## Download flow

1. Build an absolute URL: `https://democratsabroad.nationbuilder.com` + href.
2. Issue a streaming `GET` with the `Cookie` header; allow redirects (the
   endpoint 302s to a short-lived S3 signed URL).
3. If the response `Content-Type` is `text/html`, raise an auth error (a login
   page was returned instead of a binary).
4. Stream the body to `<name>.dump.part`, printing progress at each 10%.
5. On success, `os.replace()` the `.part` file to `<name>.dump` (atomic within
   the same volume).

### Failure handling

- Any per-file exception is caught, recorded, and reported in a final summary;
  the run continues with remaining files.
- Because only a completed download is renamed off `.part`, an interrupted or
  failed transfer never leaves a file that looks complete.
- Re-running the same command skips existing `.dump` files, so recovery from a
  transient failure (e.g. a DNS blip reaching S3) is a plain re-run.

## Authentication and secrets

- The session cookie is supplied by the operator and treated as a live
  credential. It is read from a file (`cookie2026.ini`), a CLI argument, or the
  `NB_COOKIE` environment variable.
- The cookie file, `.dump` archives, `.part` files, and listing HTML are all
  git-ignored.

## Verification

- Downloaded files are expected to begin with the ASCII bytes `PGDMP`.
- Post-run checks (performed via shell) count files, confirm no `.part` files
  remain, sum total size, and validate the magic bytes.

## Extraction pipeline (`extract_signups.py`)

The extractor turns each archived snapshot into a per-date CSV of the `signups`
table without ever holding more than one restored table on disk.

```
for each nationbuilder-snapshot-<suffix>.dump:
    if signuptables/signups-<suffix>.csv exists: skip        # resumable
    createdb nbtmp_<suffix>
    psql: CREATE SCHEMA nbuild_democratsabroad;
          CREATE SCHEMA shared_extensions;
          CREATE EXTENSION hstore SCHEMA shared_extensions;   # dependencies
    pg_restore --schema=nbuild_democratsabroad --table=signups
               --no-owner --no-privileges  <dump>             # selective
    psql: SELECT count(*) FROM nbuild_democratsabroad.signups # validates restore
    psql \copy (SELECT * FROM ...) TO signups-<suffix>.csv.partial WITH CSV HEADER
    rename .partial -> .csv                                    # atomic-ish
    dropdb nbtmp_<suffix>                                      # reclaim space
```

Key facts discovered during bring-up and encoded in the script:

- **Non-public schema.** The `signups` table lives in schema
  `nbuild_democratsabroad`, so `--schema` plus `--table` is required, and the
  schema must be created before the restore.
- **hstore dependency.** `signups.custom_values` has type
  `shared_extensions.hstore`; the `shared_extensions` schema and the `hstore`
  extension must exist first, or the CREATE TABLE fails.
- **Forced UTF-8 client encoding.** `psql` can default to a non-UTF-8 encoding
  (e.g. WIN1252 on Windows) and abort on 4-byte UTF-8 (emoji in member data).
  The extractor sets `PGCLIENTENCODING=UTF8` on every platform.
- **stderr is not failure.** Native tools emit NOTICEs to stderr; the extractor
  does not treat stderr as fatal. It checks each command's exit code (with
  `ON_ERROR_STOP=1` for psql) and validates the restore via a row count.
- **PostgreSQL major version.** NationBuilder dumps are produced by a newer
  server, so restoring them requires a matching-or-newer `pg_restore`
  (PostgreSQL 16 for the current dumps). On a Mac with both `postgresql@14` and
  `postgresql@16` installed, point `--pg-bin` at the pg16 bin directory
  (`/opt/homebrew/opt/postgresql@16/bin`) and run against a pg16 server; the
  older `pg_restore` refuses archives from a newer server version.
- **Validation via row count.** Rather than parsing `pg_restore` warnings, the
  script confirms success by counting rows in the restored table.

Credentials come from `PGPASSWORD` in the environment; connection defaults
(`postgres`@`localhost`, bin path, schema, table, output dir, `-Limit`) are
script parameters.

### Verification (`verify_signups_csvs.py`)

A read-only Python check that confirms exactly one CSV per dump, that all CSVs
share the same column header, and that reports per-file and total data-row
counts (using the `csv` module so quoted embedded newlines are counted as part
of their record, not as extra rows).

## Design decisions and trade-offs

- **Standard-library HTML parsing** over BeautifulSoup: avoids a dependency for
  a simple, well-structured table.
- **Filename-based resume** over a state file: the archive itself is the state;
  simplest possible recovery model.
- **One file per gap week** over downloading all ad-hoc snapshots: matches the
  operator's intent to fill weekly gaps without ballooning storage (~55 daily
  files reduced to the minimal set of missing weeks).
- **Sequential downloads** over parallel: keeps server load modest and logs
  readable; total runtime is acceptable for an archival task.
- **Selective restore into a throwaway DB** over full restore or in-place data
  archive: restores only the `signups` table (~6s/file) and drops the database
  immediately, so peak disk stays low while still allowing normal SQL export.
- **Python `subprocess` for the extractor** over PowerShell: the pipeline is a
  thin orchestration of the PostgreSQL CLIs (`createdb`, `pg_restore`, `psql`,
  `dropdb`). The original `extract_signups.ps1` hard-coded the Windows binary
  paths and `.exe` names; `extract_signups.py` drives the same tools through
  `subprocess`, resolving them from `PATH` (or a `--pg-bin` directory), so the
  project runs unchanged on macOS, Linux, and Windows with no extra deps.

## Limitations

- Cannot reach the authenticated admin page directly; relies on operator-saved
  HTML and a copied session cookie, which expires.
- Coverage is computed strictly by ISO week; a backup taken a day late lands in
  the following week and can appear as a gap even though a snapshot exists
  nearby.
- Seven weeks in the 2023-2026 span have no snapshot in the source data and
  therefore cannot be filled.
