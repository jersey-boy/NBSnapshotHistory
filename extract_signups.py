#!/usr/bin/env python3
"""
Loop over every NationBuilder snapshot .dump, selectively restore the
`signups` table into a throwaway PostgreSQL database, export the whole table
to a per-snapshot CSV, then drop the database.

This is the cross-platform (macOS/Linux/Windows) port of extract_signups.ps1.
It drives the PostgreSQL command-line tools (createdb, pg_restore, psql,
dropdb) via subprocess, resolving them from PATH by default or from --pg-bin.

For each nationbuilder-snapshot-*.dump in the snapshots/ subdirectory:
  1. Create a temporary database (unique name per snapshot).
  2. Pre-create the schemas/extension the signups table depends on
     (nbuild_democratsabroad, shared_extensions + hstore).
  3. pg_restore only the nbuild_democratsabroad.signups table.
  4. \\copy the table to signuptables/signups-<suffix>.csv (UTF-8).
  5. Drop the temporary database.

The script is resumable: a snapshot whose CSV already exists is skipped.
On any per-file error it records the failure, drops the temp DB, and moves on.

Credentials come from the environment: set PGPASSWORD before running (or rely
on a ~/.pgpass entry / trust auth for a local socket). Example:

    PGPASSWORD='<your-postgres-password>' python3 extract_signups.py
"""

import argparse
import os
import re
import subprocess
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))

SNAPSHOT_RE = re.compile(r"^nationbuilder-snapshot-(.+)\.dump$")


def tool(pg_bin, name):
    """Resolve a PostgreSQL CLI: <pg_bin>/<name> if a bin dir is given, else
    the bare name so it is found on PATH."""
    return os.path.join(pg_bin, name) if pg_bin else name


def run(cmd, env):
    """Run a command, capturing output. Returns a CompletedProcess.
    Native tools write harmless NOTICEs to stderr; callers decide what counts
    as a real failure based on returncode (and ON_ERROR_STOP for psql)."""
    return subprocess.run(
        cmd, env=env, capture_output=True, text=True
    )


def human_mb(num_bytes):
    return f"{num_bytes / (1024 * 1024):.1f}"


def main():
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument(
        "--pg-bin", default="",
        help="Directory containing the PostgreSQL CLIs (createdb, pg_restore, "
             "psql, dropdb). Default: empty, meaning resolve from PATH. On a "
             "Homebrew pg16 install this is typically "
             "/opt/homebrew/opt/postgresql@16/bin.")
    ap.add_argument("--pg-user", default="postgres", help="PostgreSQL user.")
    ap.add_argument("--pg-host", default="localhost", help="PostgreSQL host.")
    ap.add_argument("--pg-port", default="", help="PostgreSQL port (optional).")
    ap.add_argument("--out-dir", default="signuptables",
                    help="Directory for the exported CSVs.")
    ap.add_argument("--snapshot-dir", default="snapshots",
                    help="Directory containing the snapshot .dump files.")
    ap.add_argument("--schema", default="nbuild_democratsabroad",
                    help="Schema the target table lives in.")
    ap.add_argument("--table", default="signups", help="Table to extract.")
    ap.add_argument("--limit", type=int, default=0,
                    help="Process only the first N snapshots (0 = all).")
    args = ap.parse_args()

    if not os.environ.get("PGPASSWORD") and not os.environ.get("PGPASSFILE"):
        # Not fatal: a local trust/peer auth setup may not need a password.
        print("WARNING: PGPASSWORD is not set. If your server requires a "
              "password, set it (PGPASSWORD='...') or use a ~/.pgpass file.",
              file=sys.stderr)

    # Force UTF-8 client encoding so 4-byte characters (emoji, etc.) in member
    # data export cleanly regardless of the platform's default encoding.
    env = dict(os.environ)
    env["PGCLIENTENCODING"] = "UTF8"

    createdb = tool(args.pg_bin, "createdb")
    dropdb = tool(args.pg_bin, "dropdb")
    psql = tool(args.pg_bin, "psql")
    pg_restore = tool(args.pg_bin, "pg_restore")

    # Common connection flags shared by every invocation.
    conn = ["-U", args.pg_user, "-h", args.pg_host]
    if args.pg_port:
        conn += ["-p", args.pg_port]

    out_path = os.path.join(HERE, args.out_dir)
    os.makedirs(out_path, exist_ok=True)

    # Snapshots live in a subdirectory (default: snapshots/). Fall back to the
    # project root for backward compatibility if the subdirectory is absent.
    snap_path = os.path.join(HERE, args.snapshot_dir)
    if not os.path.isdir(snap_path):
        snap_path = HERE

    dumps = sorted(
        f for f in os.listdir(snap_path) if SNAPSHOT_RE.match(f)
    )
    if args.limit > 0:
        dumps = dumps[: args.limit]

    print(f"Found {len(dumps)} snapshot(s) to process.")
    print()

    done = 0
    skipped = 0
    failures = []

    for i, dump_name in enumerate(dumps, 1):
        # Derive the date/time suffix from the filename:
        #   nationbuilder-snapshot-2026-08-21.dump      -> 2026-08-21
        #   nationbuilder-snapshot-2023-05-30-0900.dump -> 2023-05-30-0900
        suffix = SNAPSHOT_RE.match(dump_name).group(1)
        csv_path = os.path.join(out_path, f"signups-{suffix}.csv")
        dump_full = os.path.join(snap_path, dump_name)

        if os.path.exists(csv_path):
            print(f"[{i}/{len(dumps)}] SKIP (csv exists): signups-{suffix}.csv")
            skipped += 1
            continue

        # Temp DB name: lowercase, digits/underscores only (identifier-friendly).
        db = "nbtmp_" + re.sub(r"[^0-9]", "_", suffix)
        ts = datetime.now().strftime("%H:%M:%S")
        print(f"[{i}/{len(dumps)}] {ts} {dump_name} -> signups-{suffix}.csv",
              flush=True)

        try:
            # Best-effort drop of any stale temp DB, then create a fresh one.
            run([dropdb] + conn + ["--if-exists", db], env)
            r = run([createdb] + conn + [db], env)
            if r.returncode != 0:
                raise RuntimeError(f"createdb failed: {r.stderr.strip()}")

            # Dependencies the signups table needs before it can be created.
            prep = (
                f"CREATE SCHEMA IF NOT EXISTS {args.schema}; "
                f"CREATE SCHEMA IF NOT EXISTS shared_extensions; "
                f"CREATE EXTENSION IF NOT EXISTS hstore SCHEMA shared_extensions;"
            )
            r = run([psql] + conn + ["-d", db, "-v", "ON_ERROR_STOP=1",
                                     "-q", "-c", prep], env)
            if r.returncode != 0:
                raise RuntimeError(
                    f"schema/extension prep failed: {r.stderr.strip()}")

            # Selective restore: just the one table. pg_restore may emit
            # non-fatal warnings; success is validated via the row count below.
            run([pg_restore] + conn + [
                "-d", db,
                f"--schema={args.schema}",
                f"--table={args.table}",
                "--no-owner", "--no-privileges",
                dump_full,
            ], env)

            # Confirm the table exists and get a row count (the real check).
            r = run([psql] + conn + [
                "-d", db, "-t", "-A", "-v", "ON_ERROR_STOP=1",
                "-c", f"SELECT count(*) FROM {args.schema}.{args.table};",
            ], env)
            if r.returncode != 0:
                raise RuntimeError(
                    "row-count query failed; restore likely produced no "
                    f"{args.table} table: {r.stderr.strip()}")
            count = r.stdout.strip()

            # Export whole table to CSV (write to .partial, rename on success).
            tmp_csv = csv_path + ".partial"
            copy_sql = (
                f"\\copy (SELECT * FROM {args.schema}.{args.table}) "
                f"TO '{tmp_csv}' WITH CSV HEADER"
            )
            r = run([psql] + conn + [
                "-d", db, "-v", "ON_ERROR_STOP=1", "-c", copy_sql,
            ], env)
            if r.returncode != 0:
                raise RuntimeError(f"CSV export failed: {r.stderr.strip()}")
            if not os.path.exists(tmp_csv):
                raise RuntimeError("CSV was not created")
            os.replace(tmp_csv, csv_path)

            size_mb = human_mb(os.path.getsize(csv_path))
            print(f"    rows={count}  csv={size_mb} MB", flush=True)
            done += 1

        except Exception as e:
            print(f"    FAILED: {e}", file=sys.stderr)
            failures.append((dump_name, str(e)))
            partial = csv_path + ".partial"
            if os.path.exists(partial):
                try:
                    os.remove(partial)
                except OSError:
                    pass
        finally:
            run([dropdb] + conn + ["--if-exists", db], env)

    print()
    print(f"Done. extracted={done}  skipped={skipped}  failed={len(failures)}")
    if failures:
        print("Failures:")
        for name, err in failures:
            print(f"  - {name}: {err}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
