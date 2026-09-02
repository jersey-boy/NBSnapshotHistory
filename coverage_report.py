#!/usr/bin/env python3
"""
Coverage report across all backups HTML files.

Scans each downloadlinksYYYY.txt, extracts every row that has a download link
and a parseable date in its comment, maps each to its ISO (year, week), and
reports which ISO weeks in the overall span have NO snapshot of any kind.

This is a read-only reporting tool; it downloads nothing.
"""
import glob
import os
import re
from datetime import date, timedelta

from nb_backups import parse_rows

HERE = os.path.dirname(os.path.abspath(__file__))
# Listing HTML lives in downloadlinks\; fall back to root for older layouts.
LINKS_DIR = os.path.join(HERE, "downloadlinks")
if not os.path.isdir(LINKS_DIR):
    LINKS_DIR = HERE
DATE_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")

# Known source-date typos (literal -> corrected), mirroring the download tools.
FIX_DATES = {
    "2023-03-09": "2023-04-09",
    "205-03-21": "2025-03-21",  # handled specially below (3-digit year)
}


def extract_date(comment):
    c = (comment or "").strip()
    if not c:
        return None
    # Repair 3-digit-year typo like "205-03-21" -> 2025-03-21.
    m3 = re.match(r"^\s*(\d{3})-(\d{2})-(\d{2})\b", c)
    if m3 and m3.group(1) in ("205", "202", "225", "025"):
        c = "2025-" + m3.group(2) + "-" + m3.group(3)
    m = DATE_RE.search(c)
    if not m:
        return None
    raw = f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    raw = FIX_DATES.get(raw, raw)
    try:
        y, mo, d = map(int, raw.split("-"))
        return date(y, mo, d)
    except ValueError:
        return None


def iso_weeks_between(start, end):
    """Yield every (isoyear, isoweek) from start to end inclusive, by stepping weeks."""
    # Normalize to Monday of the start week.
    cur = start - timedelta(days=start.isoweekday() - 1)
    seen = []
    while cur <= end:
        iso = cur.isocalendar()
        seen.append((iso[0], iso[1]))
        cur += timedelta(days=7)
    return seen


def main():
    files = sorted(glob.glob(os.path.join(LINKS_DIR, "downloadlinks*.txt")))
    covered = {}  # (isoyear, isoweek) -> list of dates
    all_dates = []
    per_file = {}
    for path in files:
        rows = parse_rows(path)
        dated = 0
        for r in rows:
            d = extract_date(r.comment)
            if d:
                iso = d.isocalendar()
                covered.setdefault((iso[0], iso[1]), []).append(d)
                all_dates.append(d)
                dated += 1
        per_file[os.path.basename(path)] = (len(rows), dated)

    print("=" * 60)
    print("SNAPSHOT COVERAGE REPORT")
    print("=" * 60)
    print()
    print("Source files scanned:")
    for name, (total, dated) in per_file.items():
        print(f"  {name}: {total} download rows, {dated} with a parseable date")
    print()

    if not all_dates:
        print("No dated snapshots found.")
        return

    start, end = min(all_dates), max(all_dates)
    print(f"Overall span: {start.isoformat()} to {end.isoformat()}")
    all_weeks = iso_weeks_between(start, end)
    total_weeks = len(all_weeks)
    covered_weeks = [w for w in all_weeks if w in covered]
    missing_weeks = [w for w in all_weeks if w not in covered]

    print(f"ISO weeks in span: {total_weeks}")
    print(f"  covered by >=1 snapshot: {len(covered_weeks)}")
    print(f"  with NO snapshot at all: {len(missing_weeks)}")
    print()

    if missing_weeks:
        print("Weeks with ZERO coverage (year-Www, Monday date):")
        for (yy, ww) in missing_weeks:
            monday = date.fromisocalendar(yy, ww, 1)
            print(f"  {yy}-W{ww:02d}  (week of {monday.isoformat()})")
    else:
        print("Every week in the span has at least one snapshot.")


if __name__ == "__main__":
    main()
