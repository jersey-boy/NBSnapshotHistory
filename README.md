# NationBuilder Snapshot History

Tools for archiving NationBuilder database snapshots for Democrats Abroad,
extracting the `signups` table from each snapshot, and matching donation
transactions to member data.

The pipeline runs on macOS, Linux, and Windows. It was originally built on
Windows (the PowerShell extractor) and is now cross-platform via Python.

## What's here

| File | Purpose |
|------|---------|
| `nb_backups.py` | Shared HTML parser for the NationBuilder backups admin page. |
| `download_snapshots.py` | Downloads the "weekly snapshot" backups listed in a saved admin HTML file. |
| `gapfill.py` | Fills weeks with no weekly snapshot by downloading one ad-hoc snapshot for that week. |
| `coverage_report.py` | Read-only: reports which ISO weeks have no snapshot of any kind. |
| `analyze_shari.py` | Read-only: lists backup rows by requester, for planning gap-fills. |
| `extract_signups.py` | Restores just the `signups` table from each `.dump` into a throwaway Postgres DB and exports it to a per-date CSV. Cross-platform. |
| `extract_signups.ps1` | Original Windows-only PowerShell version of the extractor. Kept for reference; use the `.py` version. |
| `verify_signups_csvs.py` | Read-only: sanity-checks the extracted CSVs (headers, row counts, one CSV per dump). |
| `donor_match.py` | Matches donation transactions to each member's `membership_country` from the closest-dated signups snapshot, converting codes to country names. |
| `.kiro/specs/snapshot-history-downloader/` | Requirements, design, and tasks for the project. |

## Directory layout

```
downloadlinks/     saved backups-admin HTML, one per year (tracked in git)
snapshots/         downloaded .dump files            (NOT in git - see below)
signuptables/      extracted signups-*.csv files     (NOT in git - see below)
donations/         donation/revenue .xlsx workbooks  (tracked in git)
```

`snapshots/` and `signuptables/` are intentionally **not** stored in git:
`signuptables/` alone is ~29 GB and individual CSVs exceed GitHub's 100 MB
per-file limit. Move those two folders between machines by copying the folders
directly (external drive or `rsync`), not through the repo.

The live NationBuilder session cookie (`cookie*.ini`) is also kept out of git
because it is an active credential.

## Requirements

- Python 3 (developed on 3.13)
- `requests` — for the download tools
- `openpyxl` — for `donor_match.py` (reads the donations `.xlsx`)
- PostgreSQL **16** client tools — for `extract_signups.py`. The dumps are
  produced by a PostgreSQL 16 server, so an older `pg_restore` (e.g. 14)
  cannot read them.

Install the Python deps:

```bash
python3 -m pip install requests openpyxl
```

## Usage

### Download snapshots
Requires a logged-in NationBuilder session cookie, passed via `--cookie` or the
`NB_COOKIE` environment variable (run with `--help-cookie` for how to obtain it).

```bash
python3 download_snapshots.py --cookie "<session-cookie>"
python3 gapfill.py --html downloadlinks/downloadlinks2026.txt --cookie "<session-cookie>"
```

The cookie can also come from `--cookie-file <path>` or `$NB_COOKIE`.
`download_snapshots.py` defaults `--html` to `downloadlinks/downloadlinks2026.txt`;
`gapfill.py` requires `--html` explicitly.

### Report coverage (read-only)
```bash
python3 coverage_report.py
```

### Extract the signups table from each dump
Needs a running PostgreSQL 16 server and the pg16 client tools. Set the
password via `PGPASSWORD` (or a `~/.pgpass` entry). On a Homebrew Mac with both
pg14 and pg16 installed, point `--pg-bin` at the pg16 tools so the newer dumps
restore correctly:

```bash
PGPASSWORD='<postgres-password>' python3 extract_signups.py \
  --pg-bin /opt/homebrew/opt/postgresql@16/bin
```

The script is resumable (it skips any snapshot whose CSV already exists) and
drops each throwaway database when done. Run `--help` for all options.

Then verify the output:

```bash
python3 verify_signups_csvs.py
```

### Match donations to member country
Reads `donations/24to26_donationstrial.xlsx`, finds each donor in the
closest-dated signups snapshot, and writes `donor_match.csv`:

```bash
python3 donor_match.py
```

Because it scans ~29 GB of signups CSVs, a full run takes a few minutes.
Output columns: `donation date, nb donor id, amount,
country_from_donation_file, country_from_signup, snapshot_file`.
`country_from_signup` is `id not found in signup` when the donor id is absent
from the chosen snapshot, and blank when the member is found but has no
`membership_country` set. The code-to-name table (`COUNTRY_CODES` in the
script) was derived and verified from this project's own data; unknown codes
are emitted as `country code <n> (unknown)` rather than guessed.

## Moving the project to another machine

1. **Clone the repo** (brings all code, docs, `downloadlinks/`, `donations/`):
   ```bash
   git clone https://github.com/jersey-boy/NBSnapshotHistory.git
   ```
2. **Copy the large data folders separately** — they are not in git. Copy
   `snapshots/` and `signuptables/` into the cloned directory via an external
   drive or `rsync`.
3. **Copy `cookie*.ini`** manually if you need to run the download tools
   (it is a credential and is not in git).
4. **Install dependencies** on the new machine:
   ```bash
   python3 -m pip install requests openpyxl
   ```
   For extraction, install PostgreSQL 16 (e.g. `brew install postgresql@16`)
   and start a server before running `extract_signups.py`.

### exFAT drive note (macOS only)

This applies only while working on macOS. If the project lives on an exFAT/FAT
external drive, macOS scatters AppleDouble `._*` sidecar files everywhere,
including inside `.git/`. These are ignored by `.gitignore`, but ones written
into `.git/objects/` can corrupt a push (HTTP 400). If a git push fails on a Mac
using such a drive, clear them and retry:

```bash
find .git -name '._*' -delete
```

Windows does not create these files (see the Windows section for a one-time
cleanup of any left over from macOS).

## Running on Windows

The project is cross-platform; a few things differ on Windows.

- **Python command.** Use `python` (or the `py` launcher) instead of `python3`:
  ```powershell
  python -m pip install requests openpyxl
  python donor_match.py
  ```

- **PostgreSQL 16.** There is no Homebrew. Install PostgreSQL 16 from the
  EnterpriseDB installer; its client tools land in something like
  `C:\Program Files\PostgreSQL\16\bin`. Pass that as `--pg-bin`:
  ```powershell
  $env:PGPASSWORD = "<postgres-password>"
  python extract_signups.py --pg-bin "C:\Program Files\PostgreSQL\16\bin"
  ```
  The EnterpriseDB installer sets up and starts the server as a Windows service,
  so no manual `pg_ctl start` is needed.

- **PowerShell extractor.** `extract_signups.ps1` is the original Windows
  extractor and still works there, but `extract_signups.py` is the supported
  version and behaves identically. Either is fine on Windows.

- **Large data folders.** Copy `snapshots/` and `signuptables/` over with
  `robocopy` (or File Explorer / the external drive) instead of `rsync`:
  ```powershell
  robocopy E:\NBSnapshotHistory\signuptables .\signuptables /E
  ```

- **Line endings.** These are plain Python scripts and CSVs; let git handle
  line endings normally. Do not run them through an editor that rewrites LF to
  CRLF in bulk. If git warns about CRLF on checkout, it is harmless here.

- **AppleDouble `._*` files.** Windows does not create these, so the push
  corruption issue above is macOS-only. But if the external drive already
  carries `._*` files from macOS, remove them once on Windows:
  ```powershell
  Get-ChildItem -Recurse -Force -Filter "._*" | Remove-Item -Force
  ```
  (Run from the project root; `.gitignore` already keeps them untracked.)
