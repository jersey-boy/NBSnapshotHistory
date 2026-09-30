# Implementation Plan: NationBuilder Snapshot History Downloader

- [x] 1. Build the HTML table parser
  - Implement an `html.parser.HTMLParser` subclass that extracts, per row,
    the download href, requester, and comment.
  - Handle rows missing an opening `<tr>` (HTML copied mid-row) and a missing
    trailing `</tr>` at end of input.
  - _Requirements: 1.1, 1.2, 1.3, 1.4_

- [x] 2. Implement weekly-snapshot selection
  - Match rows whose comment contains "weekly snapshot" (case-insensitive),
    including parenthetical/extra text; exclude non-matching comments.
  - Preserve top-to-bottom listing order.
  - _Requirements: 2.1, 2.2, 2.3, 2.4_

- [x] 3. Implement dated filename derivation
  - Name files `nationbuilder-snapshot-YYYY-MM-DD.dump` from the leading ISO
    date in the comment.
  - Repair a dropped-year-digit typo (e.g. `205-03-21` -> `2025-03-21`).
  - Provide a sanitized fallback name when no date is present.
  - _Requirements: 3.1, 3.2, 3.3_

- [x] 4. Implement authenticated, resilient downloading
  - Read the cookie from `--cookie-file`, `--cookie`, or `$NB_COOKIE`.
  - Stream to a `.part` file and atomically rename on success.
  - Skip existing target files so re-runs resume.
  - Detect `text/html` responses as auth failures.
  - Continue past per-file failures and print a final summary.
  - _Requirements: 4.1, 4.2, 4.3, 4.4, 4.5_

- [x] 5. Add preview and limit modes
  - `--dry-run` lists matches, filenames, and URLs without downloading.
  - `--limit N` processes only the first N matches.
  - _Requirements: 6.1, 6.2_

- [x] 6. Add readable progress output
  - Print progress at each 10% and timestamped start/finish lines per file.
  - _Requirements: 5.2_

- [x] 7. Implement gap analysis and gap filling (`gapfill.py`)
  - Compute ISO weeks covered by weekly snapshots.
  - For each uncovered week, pick the earliest Shari Temple ad-hoc snapshot.
  - Append `HHMM` for same-day collisions; apply the date-typo override map.
  - Download at most one file per missing week.
  - _Requirements: 7.2, 7.3, 7.4_

- [x] 8. Implement the coverage report (`coverage_report.py`)
  - Scan all `downloadlinks*.txt`, map dated rows to ISO weeks, and list weeks
    in the overall span with zero coverage.
  - _Requirements: 7.1_

- [x] 9. Add repository hygiene
  - `.gitignore` for cookie files, `.dump`, `.part`, and listing HTML.
  - _Requirements: 8.1_

- [x] 10. Execute archival runs and verify
  - Download weekly snapshots for 2023, 2024, 2025, 2026.
  - Fill 2023 weekly gaps with one ad-hoc snapshot per missing week.
  - Verify counts, absence of `.part` files, and `PGDMP` magic bytes.
  - _Requirements: 5.1, 5.2_

- [x] 11a. Implement per-snapshot signups extraction (`extract_signups.ps1`)
  - Loop dumps; create throwaway DB; pre-create `nbuild_democratsabroad` and
    `shared_extensions` schemas plus the `hstore` extension.
  - Selective restore of `nbuild_democratsabroad.signups`; validate via row
    count; `\copy` to `signuptables/signups-<suffix>.csv` with UTF-8.
  - Write to `.partial` then rename; skip existing CSVs; drop the DB in all
    cases; continue past per-file failures with a final summary.
  - _Requirements: 9.1, 9.2, 9.3, 9.4, 9.5, 9.6, 9.7_

- [x] 11b. Implement CSV verification (`verify_signups_csvs.py`)
  - Confirm one CSV per dump; confirm consistent headers; report per-file and
    total data-row counts honoring quoted newlines.
  - _Requirements: 10.1, 10.2, 10.3_

- [x] 11c. Run extraction and verification end to end
  - Extracted 181 CSVs (one per snapshot) into `signuptables/`.
  - Verified: 181/181 coverage, identical 243-column header across all files,
    ~33.8M total rows, no empty files, no leftover temp databases.
  - _Requirements: 9.*, 10.*_

- [x] 12. Extract the shared parser into a single module
  - Moved the duplicated `HTMLParser` subclass into `nb_backups.py`
    (`BackupRow`, `BackupsParser`, `parse_rows`, `BASE_URL`), imported by
    download_snapshots.py, gapfill.py, and coverage_report.py.
  - Unified parser captures href, requester, and comment for all callers.
  - Verified selections and coverage output unchanged after refactor.
  - _Requirements: 1.1-1.4_

- [x] 12b. Make the toolchain cross-platform for macOS
  - Ported `extract_signups.ps1` to `extract_signups.py`, driving the
    PostgreSQL CLIs via `subprocess` (resolved from `PATH` or `--pg-bin`), so
    extraction runs on macOS/Linux/Windows. Kept `PGCLIENTENCODING=UTF8`,
    resumable `.partial` rename + skip-existing, validate-via-row-count, and
    drop-DB-in-`finally` with a final summary.
  - Documented the PostgreSQL 16 requirement for restoring the current dumps
    (use the Homebrew `postgresql@16` bin via `--pg-bin`; pg14 cannot read
    newer archives). Verified the full restore -> CSV export -> drop pipeline
    end to end against a throwaway pg16 server.
  - Added macOS filesystem cruft (`._*`, `.DS_Store`) to `.gitignore` and
    removed the AppleDouble sidecar files created on the exFAT drive.
  - _Requirements: 9.*, 10.*, 12.1, 12.2_

- [x] 12c. Implement donation-to-member country matching (`donor_match.py`)
  - Read `donations/24to26_donationstrial.xlsx` with openpyxl
    (`read_only`/`data_only`); skip blank donor ids; normalize the `Date` cell
    (real datetime or text with a non-breaking space; multiple date formats)
    down to a plain date; capture amount and the donation record's own donor
    country (`country_from_donation_file`).
  - Match each transaction to the closest-dated signups snapshot (ties -> earlier)
    and record the snapshot filename. Two-pass design: group wanted donor ids by
    their chosen snapshot, then parse each needed CSV at most once, extracting
    `membership_country` from the `custom_values` hstore only for wanted ids and
    stopping early once all are found. Raise `csv.field_size_limit` to 50 MB for
    the large hstore fields.
  - Build the `COUNTRY_CODES` map by reverse-engineering it from the data:
    run the matcher, pair each donation's known `Donor country` name with the
    matched member's numeric `membership_country` code, confirm each code maps
    to a single consistent name, and cross-check against NationBuilder's
    alphabetical country order. Emit `country code <n> (unknown)` for any
    unmapped code (and print the unmapped set) rather than guessing; emit
    `id not found in signup` when the donor id is absent from the snapshot.
  - Write `donor_match.csv` (`donation date, nb donor id, amount,
    country_from_donation_file, country_from_signup, snapshot_file`).
  - Verified end to end on Windows (pg16 machine): 1,960 transactions read,
    26 blank ids skipped, 1,865 matched, 69 unmatched, no unmapped codes.
  - _Requirements: 11.1-11.7_

- [x] 12d. Add README and finalize repo portability
  - Rewrote `.gitignore` to ignore only the cookie, the two large data dirs
    (`signuptables/`, `snapshots/`), and transient build/OS artifacts; began
    tracking `downloadlinks/`, `donations/`, `donor_match.csv`, and the `*.docx`
    notes so they travel in the private repo.
  - Added `README.md` covering the tools, usage, dependencies (`requests`,
    `openpyxl`, PostgreSQL 16), and machine-migration steps, including the exFAT
    AppleDouble/`.git` push-corruption fix.
  - _Requirements: 8.1-8.4, 12.3, 12.4_

## Follow-up tasks (not yet implemented)

- [ ] 13. Add an automated post-download verifier for dumps
  - A script that checks every `*.dump` for the `PGDMP` header, reports total
    size and any zero-byte or short files, replacing the manual shell checks.
  - _Requirements: 5.1_

- [ ] 14. Generalize the date-typo handling
  - Replace the hard-coded `FIX_DATES` override with a positional heuristic
    (infer the intended date from neighboring rows) plus an explicit override
    file, so new source typos do not require code edits.
  - _Requirements: 3.2_

- [ ] 15. Parameterize the requester used for gap filling
  - Make the gap-fill requester (currently "Shari Temple") a CLI option so the
    tool works if the weekly-snapshot owner changes.
  - _Requirements: 7.2_
