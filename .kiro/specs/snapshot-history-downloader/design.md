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

8. **`donor_match.py`** — donation-to-member country matcher
   - Reads the donations workbook, matches each transaction to the closest-dated
     `signups` snapshot, pulls `membership_country` from the member's
     `custom_values` hstore, converts the code to a country name, and writes
     `donor_match.csv`. See "Donor matching pipeline" below.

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
- The cookie file is git-ignored (a live credential), as are the two large data
  directories `signuptables/` and `snapshots/` and transient build/OS artifacts.
  The rest of the project (code, docs, `downloadlinks/`, `donations/`,
  `donor_match.csv`) is tracked so it travels with the private repository; see
  "Portability and machine migration" below.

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

## Donor matching pipeline (`donor_match.py`)

The matcher enriches each donation transaction with the donor's membership
country as recorded in the snapshot nearest the donation date.

```
build a date-sorted index of signuptables/signups-YYYY-MM-DD[-HHMM].csv
read donations/24to26_donationstrial.xlsx:
    for each transaction row:
        skip if NB Donor ID is blank
        donation date = Date cell with the time element removed
        choose the signups CSV whose date is closest (ties -> earlier)
        group the donor id under that chosen file
for each chosen snapshot file (parsed at most once):
    scan for the wanted donor ids; for a match, read membership_country
    from the custom_values hstore
write donor_match.csv:
    donation date, nb donor id, amount, country_from_donation_file,
    country_from_signup, snapshot_file
```

Key design points:

- **Closest-snapshot selection.** Each donation is matched to the snapshot with
  the smallest absolute day difference from the donation date; ties resolve to
  the earlier snapshot. The chosen filename is recorded in `snapshot_file`.
- **Two-pass, parse-each-file-once.** The signups CSVs total ~29 GB, so the
  matcher groups all donor ids by their chosen snapshot and parses each needed
  file only once, extracting the heavy `custom_values` hstore only for rows
  whose id is actually wanted (stopping early once all are found).
- **hstore parsing.** `membership_country` is pulled from the serialized
  `"key"=>"value"` hstore text with a regex that respects `\"` / `\\` escapes.
- **Code-to-name conversion.** `membership_country` is a numeric code specific
  to the Democrats Abroad nation (no name is stored in the data and no public
  NationBuilder table was verifiable). The `COUNTRY_CODES` table was derived and
  verified from this project's own data: each donation's known donor-country
  name paired with the matched member's code produced an unambiguous mapping for
  every code present. Unknown codes are emitted as `country code <n> (unknown)`
  rather than guessed, and the run prints any unmapped codes so the table can be
  extended.
- **Three distinct outcomes for `country_from_signup`:** a resolved country
  name; `id not found in signup` when the donor id is absent from the chosen
  snapshot; and blank when the member exists but has no `membership_country`
  set.
- **Dependency.** Reading the `.xlsx` requires `openpyxl`.

### How the country-code table was built

`membership_country` in the snapshot data is an opaque numeric code (e.g.
`83`), not a country name. Nothing in the snapshots maps a code to a name, and
no public NationBuilder reference table could be verified, so the
`COUNTRY_CODES` map was **reverse-engineered from the project's own data**
rather than assumed. The method:

1. Run the matcher once with an empty (or partial) `COUNTRY_CODES` map. For
   every matched donation we then have two facts side by side: the donation
   record's human-readable `Donor country` text (from the `.xlsx`) and the
   matched member's numeric `membership_country` code (from the snapshot).
2. Group those pairs by code. Because a member's donation-file country and
   their membership country agree in practice, each numeric code lined up with
   a single, consistent country name across all the donations that used it,
   giving an unambiguous code -> name mapping for every code present in the
   data.
3. Cross-check the result against NationBuilder's alphabetical country ordering
   as a sanity test (e.g. Germany=83, United Kingdom=235, United States=236,
   which fit an alphabetical 1-based index), and record the verified pairs in
   `COUNTRY_CODES`.
4. Keep the mapping honest going forward: any code **not** in the table is
   emitted as `country code <n> (unknown)` and the run prints the set of
   unmapped codes, so a new code is surfaced explicitly instead of being
   guessed or silently mislabeled. Extending the table is a matter of adding
   the newly surfaced code once its country is confirmed the same way.

This is why the map is data-derived and self-verifying rather than a hard-coded
guess, and why the code deliberately refuses to invent a name for an unknown
code.

### Other build-time details encoded in the matcher

- **Excel date cells.** The `Date` column arrives either as a real
  `datetime`/`date` object or as text with a non-breaking space between the
  date and time (`2024-07-01\xa004:49:00`). `parse_donation_date` normalizes
  the non-breaking space, takes the leading date token, and tries
  `%Y-%m-%d`, `%m/%d/%Y`, and `%d/%m/%Y` so mixed formats all resolve to a
  plain date (the time element is intentionally dropped).
- **Workbook read mode.** The `.xlsx` is opened `read_only=True,
  data_only=True` so openpyxl streams rows without loading the whole workbook
  and returns computed cell values rather than formulas.
- **Large CSV fields.** `custom_values` hstore blobs can be very large, so the
  matcher raises `csv.field_size_limit` to 50 MB; the default limit would raise
  `field larger than field limit` on some rows.
- **Early stop.** `load_membership_countries` tracks the set of still-wanted
  ids for a snapshot and breaks out of the row scan as soon as all of them are
  found, avoiding a full pass over a ~160 MB CSV when the wanted ids appear
  early.

## Portability and machine migration

The project was originally built on Windows, ported to macOS, and is now
cross-platform. The extractor drives the PostgreSQL CLIs via `subprocess`,
resolving them from `PATH` or a `--pg-bin` directory, so no OS-specific paths
are baked in (`extract_signups.ps1` is kept for reference only).

Moving to another machine (any OS):

- **Code and small data** travel in the private git repository (code, specs,
  `README.md`, `downloadlinks/`, `donations/`, `donor_match.csv`).
- **The two large data directories** (`signuptables/` ~29 GB, `snapshots/`) are
  git-ignored and copied directly (external drive, `rsync`, or `robocopy`),
  because individual signups CSVs exceed GitHub's 100 MB per-file limit.
- **The session cookie** is copied manually (git-ignored credential).
- **Dependencies** on the new machine: `requests` and `openpyxl` (pip), plus
  PostgreSQL 16 for the extractor.
- **exFAT caveat (macOS only).** When the working copy is on an exFAT/FAT volume
  *and* accessed from macOS, macOS writes AppleDouble `._*` sidecar files
  everywhere, including inside `.git/objects/`, which can corrupt a push
  (observed as HTTP 400). The fix is `find .git -name '._*' -delete` before
  retrying; `.gitignore` already excludes `._*` from the working tree. Windows
  does not create these files.

### Migrating to Windows (current target)

The next host is a Windows machine. The Python tools run unchanged; the
differences are environmental, and are documented in the README's
"Running on Windows" section:

- **Python command** is `python` / the `py` launcher rather than `python3`.
- **PostgreSQL 16** comes from the EnterpriseDB installer, not Homebrew; its
  client tools live at `C:\Program Files\PostgreSQL\16\bin`, which is the value
  to pass to `--pg-bin`. The installer runs the server as a Windows service, so
  no manual server start is needed.
- **The PowerShell extractor** (`extract_signups.ps1`) is native to Windows and
  still works there; `extract_signups.py` remains the supported implementation
  and behaves identically. Either is acceptable on Windows.
- **Large-folder copy** uses `robocopy` (or File Explorer) in place of `rsync`.
- **Pre-existing `._*` files** carried over from macOS on the shared drive can
  be removed once on Windows with a PowerShell one-liner (Windows itself never
  creates them); the git push-corruption issue does not occur on Windows.
- **Line endings**: the scripts and CSVs are text; git's normal LF/CRLF handling
  is fine and any checkout CRLF warning is harmless.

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
