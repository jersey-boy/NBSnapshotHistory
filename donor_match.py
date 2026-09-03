#!/usr/bin/env python3
"""
Match NationBuilder donation transactions to the member's membership_country
as recorded in the closest-dated signups snapshot.

Process (per instructions.docx):
  1. Open donations/24to26_donationstrial.xlsx.
  2. Loop through the transactions. For each one build a record:
       - donation date : the "Date" column with the time element removed
       - nb donor id   : the "NB Donor ID" column (skip the row if blank)
       - amount        : the "Amount" column
       - donor country : the "Donor country" column
  3. Find the signups CSV in signuptables/ whose date is closest to the
     donation date, open it, and find the row whose `id` == nb donor id.
  4. From that row's `custom_values` hstore, pull the value for the
     "membership_country" key, convert the numeric code to a country name,
     and store it in "country_from_signup".
  5. Write every record to donor_match.csv.

Output columns:
  - donation date
  - nb donor id
  - amount
  - country_from_donation_file : the donation record's own "Donor country"
  - country_from_signup        : the member's membership_country as a name
  - snapshot_file              : the signups CSV used for the lookup

membership_country is stored in NationBuilder as a numeric code. The
COUNTRY_CODES table below maps codes to names. It was derived and verified
from this project's own data (every donation's known "Donor country" name
paired with the matched member's membership_country code) and cross-checked
against NationBuilder's alphabetical country ordering. A code with no entry
is emitted as 'country code <n> (unknown)' so it is never silently mislabeled.

If the donor id is not found in the chosen snapshot, country_from_signup is
set to "id not found in signup". If the member exists but has no
membership_country value, it is left blank.

Usage:
    python3 donor_match.py
"""

import csv
import glob
import os
import re
import sys
from datetime import date, datetime

HERE = os.path.dirname(os.path.abspath(__file__))
XLSX = os.path.join(HERE, "donations", "24to26_donationstrial.xlsx")
SIGNUP_DIR = os.path.join(HERE, "signuptables")
OUT_CSV = os.path.join(HERE, "donor_match.csv")

# signups-YYYY-MM-DD.csv  or  signups-YYYY-MM-DD-HHMM.csv
SIGNUP_RE = re.compile(r"signups-(\d{4})-(\d{2})-(\d{2})(?:-\d{4})?\.csv$")

# hstore text: "key"=>"value", with \" and \\ escapes inside quotes.
HSTORE_PAIR_RE = re.compile(r'"((?:[^"\\]|\\.)*)"\s*=>\s*"((?:[^"\\]|\\.)*)"')

# custom_values can be very large; allow big CSV fields.
csv.field_size_limit(50 * 1024 * 1024)

# Sentinel written when the donor id is absent from the chosen snapshot.
ID_NOT_FOUND = "id not found in signup"

# NationBuilder membership_country code -> country name.
# Verified from this project's data: every code below was observed paired with
# a consistent "Donor country" name in the matched donation records. The set
# also fits NationBuilder's alphabetical country ordering (e.g. Germany=83,
# United Kingdom=235, United States=236). Codes not listed here are emitted as
# "country code <n> (unknown)" rather than guessed.
COUNTRY_CODES = {
    "15": "Austria",
    "22": "Belgium",
    "46": "China",
    "61": "Denmark",
    "76": "France",
    "83": "Germany",
    "110": "Italy",
    "155": "Netherlands",
    "209": "Spain",
    "215": "Sweden",
    "216": "Switzerland",
    "228": "Turkey",
    "234": "United Arab Emirates",
    "235": "United Kingdom",
    "236": "United States",
}


def country_name(code):
    """Convert a membership_country code to a country name.

    Empty code -> "" (member has no membership_country set).
    Known code -> mapped name.
    Unknown code -> "country code <n> (unknown)" so it is never mislabeled."""
    code = (code or "").strip()
    if not code:
        return ""
    if code in COUNTRY_CODES:
        return COUNTRY_CODES[code]
    return f"country code {code} (unknown)"


def parse_donation_date(value):
    """Return a date from the Excel 'Date' cell, dropping any time element.

    Handles datetime objects and strings like '2024-07-01\xa004:49:00'
    (date, non-breaking space, time) or ISO 'YYYY-MM-DD ...'."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).replace("\xa0", " ").strip()
    # Take the leading date token (before the first space).
    token = text.split(" ", 1)[0]
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(token, fmt).date()
        except ValueError:
            continue
    return None


def build_snapshot_index():
    """Return a sorted list of (date, path) for every signups CSV."""
    idx = []
    for path in glob.glob(os.path.join(SIGNUP_DIR, "signups-*.csv")):
        m = SIGNUP_RE.search(os.path.basename(path))
        if not m:
            continue
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            idx.append((date(y, mo, d), path))
        except ValueError:
            continue
    idx.sort(key=lambda t: t[0])
    return idx


def closest_snapshot(snapshots, target):
    """Return the path of the snapshot whose date is closest to target.
    Ties resolve to the earlier snapshot (snapshots is date-sorted)."""
    best_path = None
    best_delta = None
    for snap_date, path in snapshots:
        delta = abs((snap_date - target).days)
        if best_delta is None or delta < best_delta:
            best_delta = delta
            best_path = path
    return best_path


def extract_membership_country(cv):
    """Pull the membership_country value out of an hstore text field.
    Returns "" if the key is absent."""
    if "membership_country" not in cv:
        return ""
    for key, val in HSTORE_PAIR_RE.findall(cv):
        if key == "membership_country":
            return val.replace('\\"', '"').replace("\\\\", "\\")
    return ""


def load_membership_countries(csv_path, wanted_ids):
    """Return {id: membership_country} for the given ids in one snapshot.

    Only rows whose id is in wanted_ids are examined, and the expensive
    hstore parse runs only for those rows. Stops early once all wanted ids
    are found."""
    result = {}
    remaining = set(wanted_ids)
    if not remaining:
        return result
    with open(csv_path, newline="", encoding="utf-8") as fh:
        reader = csv.reader(fh)
        header = next(reader)
        try:
            id_i = header.index("id")
            cv_i = header.index("custom_values")
        except ValueError:
            return result
        hi = max(id_i, cv_i)
        for row in reader:
            if len(row) <= hi:
                continue
            rid = row[id_i].strip()
            if rid not in remaining:
                continue
            result[rid] = extract_membership_country(row[cv_i])
            remaining.discard(rid)
            if not remaining:
                break
    return result


def main():
    try:
        import openpyxl
    except ImportError:
        print("ERROR: openpyxl is required. Install with: "
              "python3 -m pip install openpyxl", file=sys.stderr)
        return 1

    if not os.path.exists(XLSX):
        print(f"ERROR: donations workbook not found: {XLSX}", file=sys.stderr)
        return 1

    snapshots = build_snapshot_index()
    if not snapshots:
        print(f"ERROR: no signups CSVs found in {SIGNUP_DIR}", file=sys.stderr)
        return 1
    print(f"Indexed {len(snapshots)} signups snapshots "
          f"({snapshots[0][0]} .. {snapshots[-1][0]}).")

    wb = openpyxl.load_workbook(XLSX, read_only=True, data_only=True)
    ws = wb.active
    rows = ws.iter_rows(values_only=True)
    header = list(next(rows))

    def col(name):
        return header.index(name)

    try:
        c_date = col("Date")
        c_donor = col("NB Donor ID")
        c_amount = col("Amount")
        c_country = col("Donor country")  # -> country_from_donation_file
    except ValueError as e:
        print(f"ERROR: expected column missing in workbook: {e}",
              file=sys.stderr)
        return 1

    # Pass 1: read all transactions (there are only a couple thousand), build
    # the output records, and group the donor ids needed per snapshot file so
    # each large CSV is parsed at most once.
    records = []          # ordered output rows (country filled in pass 2)
    total = 0
    skipped_blank = 0
    ids_by_file = {}      # snapshot path -> set of donor ids to look up

    for raw in rows:
        total += 1
        donor_id = raw[c_donor]
        donor_id = "" if donor_id is None else str(donor_id).strip()
        if not donor_id:
            skipped_blank += 1
            continue

        don_date = parse_donation_date(raw[c_date])
        amount = raw[c_amount]
        donor_country = raw[c_country]
        donor_country = "" if donor_country is None else str(donor_country)

        snap_path = closest_snapshot(snapshots, don_date) if don_date else None
        if snap_path is not None:
            ids_by_file.setdefault(snap_path, set()).add(donor_id)

        records.append({
            "date": don_date,
            "donor_id": donor_id,
            "amount": amount,
            "donor_country": donor_country,
            "snap_path": snap_path,
            "country": "",
        })

    # Pass 2: for each needed snapshot, resolve membership_country for just the
    # donor ids that map to it.
    resolved = {}   # (snap_path, donor_id) -> country
    files = sorted(ids_by_file)
    print(f"Resolving {len(records)} records across {len(files)} snapshot "
          f"files...")
    for n, path in enumerate(files, 1):
        wanted = ids_by_file[path]
        found = load_membership_countries(path, wanted)
        for did, country in found.items():
            resolved[(path, did)] = country
        print(f"  [{n}/{len(files)}] {os.path.basename(path)}: "
              f"{len(found)}/{len(wanted)} ids found", flush=True)

    matched = 0
    unmatched = 0
    unknown_codes = set()
    with open(OUT_CSV, "w", newline="", encoding="utf-8") as out:
        writer = csv.writer(out)
        writer.writerow(
            ["donation date", "nb donor id", "amount",
             "country_from_donation_file", "country_from_signup",
             "snapshot_file"])
        for rec in records:
            snap_path = rec["snap_path"]
            snap_name = os.path.basename(snap_path) if snap_path else ""

            if snap_path is None:
                # No usable donation date, so no snapshot could be chosen.
                country_from_signup = ID_NOT_FOUND
                unmatched += 1
            else:
                key = (snap_path, rec["donor_id"])
                if key in resolved:
                    code = resolved[key]
                    country_from_signup = country_name(code)
                    if code and code not in COUNTRY_CODES:
                        unknown_codes.add(code)
                    matched += 1
                else:
                    country_from_signup = ID_NOT_FOUND
                    unmatched += 1

            writer.writerow([
                rec["date"].isoformat() if rec["date"] else "",
                rec["donor_id"],
                "" if rec["amount"] is None else rec["amount"],
                rec["donor_country"],
                country_from_signup,
                snap_name,
            ])

    print()
    print(f"Transactions read : {total}")
    print(f"Skipped (blank id): {skipped_blank}")
    print(f"Donor id matched  : {matched}")
    print(f"Donor id unmatched: {unmatched}")
    if unknown_codes:
        print(f"Unmapped country codes seen: "
              f"{', '.join(sorted(unknown_codes, key=lambda c: int(c) if c.isdigit() else 0))}")
        print("  (add these to COUNTRY_CODES to give them names)")
    print(f"Output written to : {OUT_CSV}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
