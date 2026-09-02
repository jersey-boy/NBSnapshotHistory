<#
.SYNOPSIS
  Loop over every NationBuilder snapshot .dump, selectively restore the
  `signups` table into a throwaway PostgreSQL database, export the whole table
  to a per-snapshot CSV, then drop the database.

.DESCRIPTION
  For each nationbuilder-snapshot-*.dump in the snapshots\ subdirectory:
    1. Create a temporary database (unique name per snapshot).
    2. Pre-create the schemas/extension the signups table depends on
       (nbuild_democratsabroad, shared_extensions + hstore).
    3. pg_restore only the nbuild_democratsabroad.signups table.
    4. \copy the table to signuptables\signups-<date>.csv (UTF-8).
    5. Drop the temporary database.

  The script is resumable: a snapshot whose CSV already exists is skipped.
  On any per-file error it records the failure, drops the temp DB, and moves on.

.NOTES
  Credentials come from environment: PGPASSWORD must be set before running.
  Example:
    $env:PGPASSWORD = "<your-postgres-password>"
    .\extract_signups.ps1
#>

param(
    [string]$PgBin   = "C:\Program Files\PostgreSQL\16\bin",
    [string]$PgUser  = "postgres",
    [string]$PgHost  = "localhost",
    [string]$OutDir      = "signuptables",
    [string]$SnapshotDir = "snapshots",
    [string]$Schema  = "nbuild_democratsabroad",
    [string]$Table   = "signups",
    [int]   $Limit   = 0   # 0 = all; otherwise process only the first N snapshots
)

# Native tools (psql/dropdb) write harmless NOTICEs to stderr; do NOT let that
# abort the script. We check $LASTEXITCODE explicitly for real failures.
$ErrorActionPreference = "Continue"
if (-not $env:PGPASSWORD) {
    Write-Error "PGPASSWORD is not set. Run:  `$env:PGPASSWORD = '<password>'  before this script."
    exit 2
}
# Force UTF-8 so 4-byte characters (emoji, etc.) export cleanly on Windows.
$env:PGCLIENTENCODING = "UTF8"

$createdb  = Join-Path $PgBin "createdb.exe"
$dropdb    = Join-Path $PgBin "dropdb.exe"
$psql      = Join-Path $PgBin "psql.exe"
$pgrestore = Join-Path $PgBin "pg_restore.exe"

$root = $PSScriptRoot
if (-not $root) { $root = (Get-Location).Path }
$outPath = Join-Path $root $OutDir
New-Item -ItemType Directory -Force -Path $outPath | Out-Null

# Snapshots live in a subdirectory (default: snapshots\). Fall back to the
# project root for backward compatibility if the subdirectory is absent.
$snapPath = Join-Path $root $SnapshotDir
if (-not (Test-Path $snapPath)) { $snapPath = $root }
$dumps = Get-ChildItem -Path $snapPath -Filter "nationbuilder-snapshot-*.dump" | Sort-Object Name
if ($Limit -gt 0) { $dumps = $dumps | Select-Object -First $Limit }

Write-Host ("Found {0} snapshot(s) to process." -f $dumps.Count)
Write-Host ""

$done = 0; $skipped = 0; $failed = @()
$i = 0
foreach ($dump in $dumps) {
    $i++
    # Derive the date/time suffix from the filename:
    # nationbuilder-snapshot-2026-08-21.dump      -> 2026-08-21
    # nationbuilder-snapshot-2023-05-30-0900.dump -> 2023-05-30-0900
    $suffix = $dump.BaseName -replace '^nationbuilder-snapshot-', ''
    $csv = Join-Path $outPath ("signups-{0}.csv" -f $suffix)

    if (Test-Path $csv) {
        Write-Host ("[{0}/{1}] SKIP (csv exists): signups-{2}.csv" -f $i, $dumps.Count, $suffix)
        $skipped++
        continue
    }

    # Temp DB name: lowercase, underscores only (Postgres identifier friendly).
    $db = "nbtmp_" + ($suffix -replace '[^0-9]', '_')
    $ts = Get-Date -Format "HH:mm:ss"
    Write-Host ("[{0}/{1}] {2} {3} -> signups-{4}.csv" -f $i, $dumps.Count, $ts, $dump.Name, $suffix)

    try {
        & $dropdb -U $PgUser -h $PgHost --if-exists $db 2>&1 | Out-Null
        & $createdb -U $PgUser -h $PgHost $db 2>&1 | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "createdb failed (exit $LASTEXITCODE)" }

        # Dependencies the signups table needs before it can be created.
        $prep = "CREATE SCHEMA IF NOT EXISTS $Schema; " +
                "CREATE SCHEMA IF NOT EXISTS shared_extensions; " +
                "CREATE EXTENSION IF NOT EXISTS hstore SCHEMA shared_extensions;"
        & $psql -U $PgUser -h $PgHost -d $db -v ON_ERROR_STOP=1 -q -c $prep 2>&1 | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "schema/extension prep failed (exit $LASTEXITCODE)" }

        # Selective restore: just the one table. pg_restore may emit non-fatal
        # warnings; we validate success via the row-count query below instead.
        & $pgrestore -U $PgUser -h $PgHost -d $db `
            --schema=$Schema --table=$Table --no-owner --no-privileges `
            $dump.FullName 2>&1 | Out-Null

        # Confirm the table exists and get a row count (this is the real check).
        $count = (& $psql -U $PgUser -h $PgHost -d $db -t -A -v ON_ERROR_STOP=1 `
            -c "SELECT count(*) FROM $Schema.$Table;" 2>&1).Trim()
        if ($LASTEXITCODE -ne 0) { throw "row-count query failed; restore likely produced no $Table table" }

        # Export whole table to CSV (write to .partial then rename on success).
        $tmpCsv = "$csv.partial"
        $copySql = "\copy (SELECT * FROM $Schema.$Table) TO '$tmpCsv' WITH CSV HEADER"
        & $psql -U $PgUser -h $PgHost -d $db -v ON_ERROR_STOP=1 -c $copySql 2>&1 | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "CSV export failed (exit $LASTEXITCODE)" }
        if (-not (Test-Path $tmpCsv)) { throw "CSV was not created" }
        Move-Item -Force $tmpCsv $csv

        $sizeMB = "{0:N1}" -f ((Get-Item $csv).Length / 1MB)
        Write-Host ("    rows={0}  csv={1} MB" -f $count, $sizeMB)
        $done++
    }
    catch {
        Write-Host ("    FAILED: {0}" -f $_.Exception.Message) -ForegroundColor Red
        $failed += [pscustomobject]@{ Snapshot = $dump.Name; Error = $_.Exception.Message }
        if (Test-Path "$csv.partial") { Remove-Item -Force "$csv.partial" -ErrorAction SilentlyContinue }
    }
    finally {
        & $dropdb -U $PgUser -h $PgHost --if-exists $db 2>&1 | Out-Null
    }
}

Write-Host ""
Write-Host ("Done. extracted={0}  skipped={1}  failed={2}" -f $done, $skipped, $failed.Count)
if ($failed.Count -gt 0) {
    Write-Host "Failures:" -ForegroundColor Red
    $failed | ForEach-Object { Write-Host ("  - {0}: {1}" -f $_.Snapshot, $_.Error) }
    exit 1
}
