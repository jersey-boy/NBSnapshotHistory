#!/usr/bin/env python3
"""
Quick sanity check for the extracted signups CSVs in signuptables/.

For every signups-*.csv it verifies:
  - the file is non-empty and has a header row
  - the header matches the header of the first CSV (column set/order consistent)
  - the data row count (CSV records, honoring quoted newlines) is reported

It also reports:
  - one expected CSV per snapshot .dump (flags any missing or extra CSVs)
  - min/max/total data-row counts across all CSVs

This is read-only; it does not touch PostgreSQL or the dump files.
"""
import csv
import glob
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CSV_DIR = os.path.join(HERE, "signuptables")
# Snapshots live in snapshots\; fall back to the project root for older layouts.
SNAPSHOT_DIR = os.path.join(HERE, "snapshots")
if not os.path.isdir(SNAPSHOT_DIR):
    SNAPSHOT_DIR = HERE

# Allow very large fields (profile text, hstore custom_values, etc.).
csv.field_size_limit(1 << 30)

CSV_RE = re.compile(r"^signups-(.+)\.csv$")
DUMP_RE = re.compile(r"^nationbuilder-snapshot-(.+)\.dump$")


def csv_suffixes():
    out = {}
    for path in glob.glob(os.path.join(CSV_DIR, "signups-*.csv")):
        m = CSV_RE.match(os.path.basename(path))
        if m:
            out[m.group(1)] = path
    return out


def dump_suffixes():
    out = set()
    for path in glob.glob(os.path.join(SNAPSHOT_DIR, "nationbuilder-snapshot-*.dump")):
        m = DUMP_RE.match(os.path.basename(path))
        if m:
            out.add(m.group(1))
    return out


def inspect_csv(path):
    """Return (header_tuple, data_row_count) or raises on structural problems."""
    with open(path, "r", encoding="utf-8", newline="") as f:
        reader = csv.reader(f)
        try:
            header = next(reader)
        except StopIteration:
            raise ValueError("empty file (no header)")
        rows = sum(1 for _ in reader)
    return tuple(header), rows


def main():
    if not os.path.isdir(CSV_DIR):
        print(f"ERROR: {CSV_DIR} does not exist.", file=sys.stderr)
        return 2

    csvs = csv_suffixes()
    dumps = dump_suffixes()

    print("=" * 60)
    print("SIGNUPS CSV VERIFICATION")
    print("=" * 60)
    print(f"CSV files found:  {len(csvs)}")
    print(f"Dump files found: {len(dumps)}")
    print()

    # Coverage: one CSV per dump.
    missing = sorted(dumps - set(csvs))
    extra = sorted(set(csvs) - dumps)
    if missing:
        print(f"MISSING CSV for {len(missing)} dump(s):")
        for s in missing:
            print(f"  - signups-{s}.csv (dump exists, no CSV)")
    if extra:
        print(f"EXTRA CSV with no matching dump ({len(extra)}):")
        for s in extra:
            print(f"  - signups-{s}.csv")
    if not missing and not extra:
        print("Coverage OK: exactly one CSV per dump.")
    print()

    # Structural checks.
    reference_header = None
    reference_from = None
    header_mismatches = []
    empty_files = []
    counts = {}
    ncols = None

    for suffix in sorted(csvs):
        path = csvs[suffix]
        try:
            header, nrows = inspect_csv(path)
        except Exception as e:
            empty_files.append((suffix, str(e)))
            continue
        counts[suffix] = nrows
        if reference_header is None:
            reference_header = header
            reference_from = suffix
            ncols = len(header)
        elif header != reference_header:
            header_mismatches.append((suffix, len(header)))

    if reference_header is not None:
        print(f"Reference header: {ncols} columns (from signups-{reference_from}.csv)")
    if empty_files:
        print(f"EMPTY/UNREADABLE files ({len(empty_files)}):")
        for s, err in empty_files:
            print(f"  - signups-{s}.csv: {err}")
    if header_mismatches:
        print(f"HEADER MISMATCHES ({len(header_mismatches)}):")
        for s, n in header_mismatches:
            print(f"  - signups-{s}.csv: {n} columns (expected {ncols})")
    else:
        print("Header consistency OK: all CSVs share the same columns.")
    print()

    # Row-count summary.
    if counts:
        items = sorted(counts.items())
        total = sum(counts.values())
        lo_s, lo = min(items, key=lambda kv: kv[1])
        hi_s, hi = max(items, key=lambda kv: kv[1])
        print("Data-row counts (excluding header):")
        print(f"  files:  {len(counts)}")
        print(f"  total:  {total:,}")
        print(f"  min:    {lo:,}  (signups-{lo_s}.csv)")
        print(f"  max:    {hi:,}  (signups-{hi_s}.csv)")
        print(f"  mean:   {total // len(counts):,}")
    print()

    problems = len(missing) + len(header_mismatches) + len(empty_files)
    if problems == 0:
        print("RESULT: all checks passed.")
        return 0
    print(f"RESULT: {problems} problem(s) found.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
