# Requirements: NationBuilder Snapshot History Downloader

## Introduction

Democrats Abroad maintains its member data in NationBuilder. NationBuilder's
admin backups page (`/admin/backups`) lists database snapshots as PostgreSQL
`pg_dump` custom-format archives, each behind an authenticated download link.
This project provides a set of Python tools to archive those snapshots locally
in a consistent, dated, verifiable form so the organization retains an
independent long-term history of its data.

Because the backups list is only reachable behind an authenticated browser
session, the workflow is: the operator saves the rendered HTML of each yearly
backups listing to a local file and supplies their session cookie; the tools
then parse the HTML, select the relevant rows, and download each archive with a
deterministic, date-based filename.

## Glossary

- **Snapshot**: a NationBuilder database backup, downloaded as a PostgreSQL
  `pg_dump` custom-format archive (magic bytes `PGDMP`), restored with
  `pg_restore`.
- **Weekly snapshot**: a snapshot whose Comment field contains the phrase
  "weekly snapshot" (case-insensitive).
- **Gap week**: an ISO calendar week (Mon-Sun) that has no weekly snapshot.
- **Listing HTML**: a locally saved copy of the rendered backups admin table
  for one year (e.g. `downloadlinks2025.txt`).

## Requirements

### Requirement 1: Parse the backups listing HTML

**User Story:** As an operator, I want the tool to read a saved backups listing
HTML file and extract each snapshot's download URL, requester, and comment, so
that I can process the list programmatically.

#### Acceptance Criteria

1. WHEN a listing HTML file is provided THEN the system SHALL extract, for each
   row containing a `/admin/backups/<id>/download` link, the download href, the
   Requester cell, and the Comment cell.
2. IF a row's opening `<tr>` tag is missing because the HTML was copied starting
   mid-row THEN the system SHALL still recover that row rather than dropping it.
3. IF the HTML ends without a closing `</tr>` THEN the system SHALL still emit
   the final row.
4. WHEN a row has no download link THEN the system SHALL ignore that row.

### Requirement 2: Select weekly snapshots

**User Story:** As an operator, I want to download only rows labeled as weekly
snapshots, so that ad-hoc and system backups are excluded.

#### Acceptance Criteria

1. WHEN selecting rows THEN the system SHALL include a row IF AND ONLY IF its
   Comment contains "weekly snapshot" (case-insensitive).
2. WHEN a matching comment contains additional text (e.g. "(delayed)",
   "2nd try", parenthetical notes) THEN the system SHALL still include it.
3. WHEN a comment reads "mid-week snapshot" or otherwise lacks the phrase
   "weekly snapshot" THEN the system SHALL exclude it.
4. WHEN the selection is complete THEN the system SHALL preserve the original
   top-to-bottom order of the listing.

### Requirement 3: Derive dated filenames

**User Story:** As an operator, I want each downloaded file named with the date
from its comment, so that the archive is self-describing and sorts naturally.

#### Acceptance Criteria

1. WHEN a comment begins with an ISO date (`YYYY-MM-DD`) THEN the system SHALL
   name the file `nationbuilder-snapshot-YYYY-MM-DD.dump`.
2. IF a comment's leading date is malformed by a dropped year digit (e.g.
   `205-03-21`) THEN the system SHALL repair it to the intended date
   (`2025-03-21`) for naming.
3. IF no parseable date is present THEN the system SHALL fall back to a
   sanitized, unique filename derived from the comment.
4. WHEN two selected snapshots share the same calendar date THEN the system
   SHALL append the comment's time (`HHMM`) to keep filenames unique.

### Requirement 4: Authenticated, resilient downloads

**User Story:** As an operator, I want downloads to use my session cookie and to
be safe to interrupt and resume, so that large multi-hour runs are reliable.

#### Acceptance Criteria

1. WHEN downloading THEN the system SHALL send the operator-supplied session
   cookie, provided via a cookie file, a CLI argument, or an environment
   variable.
2. WHEN the server responds with `Content-Type: text/html` THEN the system SHALL
   treat it as an authentication failure and record an error for that file
   rather than saving the HTML.
3. WHILE downloading a file THE system SHALL write to a temporary `.part` file
   and rename it to the final name only upon successful completion.
4. WHEN a target filename already exists THEN the system SHALL skip that file so
   that re-running resumes without re-downloading.
5. IF a single download fails THEN the system SHALL continue with the remaining
   files and report all failures in a summary at the end.

### Requirement 5: Verifiability

**User Story:** As an operator, I want to confirm each downloaded file is a real
snapshot, so that I trust the archive.

#### Acceptance Criteria

1. WHEN a download completes THEN the file SHALL begin with the `PGDMP` magic
   bytes of a PostgreSQL `pg_dump` custom-format archive.
2. WHEN a run completes THEN the system SHALL report per-file progress and a
   final success/failure summary.

### Requirement 6: Preview mode

**User Story:** As an operator, I want to preview what would be downloaded, so
that I can validate selection and naming before committing to a large run.

#### Acceptance Criteria

1. WHEN run in dry-run mode THEN the system SHALL list the matched rows, their
   derived filenames, and URLs WITHOUT downloading anything.
2. WHEN run with a limit THEN the system SHALL process only the first N matches.

### Requirement 7: Gap analysis and gap filling

**User Story:** As an operator, I want to identify weeks with no weekly snapshot
and optionally fill each with one ad-hoc snapshot, so that the weekly series is
as complete as the source data allows.

#### Acceptance Criteria

1. WHEN computing coverage THEN the system SHALL map every dated snapshot to its
   ISO (year, week) and report which weeks in the overall span have zero
   coverage.
2. WHEN filling gaps THEN the system SHALL, for each ISO week that has no weekly
   snapshot, select exactly one Shari Temple ad-hoc snapshot from that week (the
   earliest by date and time).
3. WHEN a gap-filler shares a date with another THEN the system SHALL append the
   time to the filename to avoid collisions.
4. WHEN filling gaps THEN the system SHALL NOT download more than one file per
   missing week.

### Requirement 8: Local-archive hygiene

**User Story:** As an operator, I want credentials and the bulkiest binaries
kept out of version control, while still letting the rest of the project travel
in a private repository, so that secrets and oversized data are never committed
but the code and small supporting data move together.

#### Acceptance Criteria

1. THE repository SHALL ignore session cookie files (`cookie*.ini` /
   `cookie*.txt`), because they are live credentials.
2. THE repository SHALL ignore the two large data directories `signuptables/`
   and `snapshots/`, because their contents exceed GitHub's per-file limit and
   are far too large for a repository.
3. THE repository SHALL ignore transient build and OS artifacts
   (`__pycache__/`, `*.pyc`, `*.csv.partial`, `*.part`, macOS `._*` AppleDouble
   files, `.DS_Store`).
4. THE repository SHALL track the remaining project files, including the saved
   listing HTML (`downloadlinks/`), the donation workbooks (`donations/`), the
   donor-match output (`donor_match.csv`), and the notes/transcripts
   (`*.docx`), so the project can be moved between machines via the repo.

### Requirement 9: Per-snapshot single-table extraction

**User Story:** As an operator, I want to extract one table (`signups`) from
every snapshot into its own CSV, restoring only what I need and reclaiming the
space immediately, so that I get a per-date dataset without keeping large
databases around.

#### Acceptance Criteria

1. WHEN processing a snapshot THEN the system SHALL create a throwaway database,
   selectively restore only the target table, export it, and then drop that
   database, so that at most one restored table exists on disk at a time.
2. WHEN restoring THEN the system SHALL pre-create the schema the table lives in
   (`nbuild_democratsabroad`) and any dependency it requires (the
   `shared_extensions` schema and the `hstore` extension) BEFORE the restore.
3. WHEN exporting THEN the system SHALL write the full table to
   `signuptables/signups-<suffix>.csv` with a header row, where `<suffix>`
   is the snapshot's date (and time, when the source filename carries one).
4. WHEN exporting THEN the system SHALL force UTF-8 client encoding (on every
   platform) so that 4-byte characters (e.g. emoji) are preserved rather than
   failing.
5. WHILE exporting THE system SHALL write to a temporary file and rename it to
   the final CSV only on success.
6. WHEN a target CSV already exists THEN the system SHALL skip that snapshot so
   that re-running resumes.
7. IF a single snapshot fails THEN the system SHALL drop its temporary database,
   record the failure, and continue with the remaining snapshots.

### Requirement 10: CSV verification

**User Story:** As an operator, I want to confirm the extracted CSVs are
complete and consistent, so that I trust the derived dataset.

#### Acceptance Criteria

1. WHEN verifying THEN the system SHALL confirm there is exactly one CSV per
   snapshot dump, reporting any missing or extra files.
2. WHEN verifying THEN the system SHALL confirm every CSV has a header and that
   all CSVs share the same column set, reporting any mismatch.
3. WHEN verifying THEN the system SHALL report per-file and total data-row
   counts, honoring quoted embedded newlines.

### Requirement 11: Donation-to-member country matching

**User Story:** As an operator, I want to enrich each donation transaction with
the donor's membership country as recorded in the snapshot closest to the
donation date, so that I can analyze donations by member country over time.

#### Acceptance Criteria

1. WHEN reading the donations workbook
   (`donations/24to26_donationstrial.xlsx`) THEN the system SHALL, for each
   transaction, take the donation date (with the time element removed), the NB
   Donor ID, the amount, and the donation record's own donor country.
2. IF a transaction's NB Donor ID is blank THEN the system SHALL skip that
   transaction.
3. WHEN matching a transaction THEN the system SHALL select the `signups`
   snapshot whose date is closest to the donation date, resolving ties to the
   earlier snapshot, and record that snapshot's filename.
4. WHEN a matching snapshot is chosen THEN the system SHALL find the row whose
   `id` equals the NB Donor ID and read the `membership_country` value from
   that row's `custom_values` hstore.
5. WHEN a `membership_country` code is found THEN the system SHALL convert it to
   a country name using a verified code-to-name table, emitting
   `country code <n> (unknown)` for any code not in the table rather than
   guessing a name.
6. IF the NB Donor ID is not present in the chosen snapshot THEN the system
   SHALL record `id not found in signup` for the member country; IF the member
   is present but has no `membership_country` THEN the field SHALL be left
   blank.
7. WHEN complete THEN the system SHALL write `donor_match.csv` with the columns
   `donation date, nb donor id, amount, country_from_donation_file,
   country_from_signup, snapshot_file`, and report matched/unmatched counts and
   any unmapped country codes.

### Requirement 12: Cross-platform operation and portability

**User Story:** As an operator, I want the toolchain to run on macOS, Linux, and
Windows and to move cleanly between machines, so that the project is not tied to
the original Windows environment.

#### Acceptance Criteria

1. WHEN running the extractor on any supported OS THEN the system SHALL resolve
   the PostgreSQL command-line tools from `PATH` or from an operator-supplied
   `--pg-bin` directory, without hard-coded platform-specific paths.
2. WHEN restoring dumps produced by a newer PostgreSQL server THEN the system
   SHALL use a matching-or-newer `pg_restore` (PostgreSQL 16 for the current
   dumps), which the operator selects via `--pg-bin`.
3. THE repository SHALL include a README documenting the tools, their usage, the
   dependencies, and the steps to move the project (including the separately
   copied large data folders and the cookie) to another machine.
4. WHERE the working copy lives on an exFAT/FAT volume THE documentation SHALL
   describe clearing macOS AppleDouble (`._*`) files, including from `.git/`,
   to recover from a corrupted push.
