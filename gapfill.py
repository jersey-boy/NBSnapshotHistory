#!/usr/bin/env python3
"""
Fill gaps in the weekly-snapshot series for a given backups HTML file.

Definition of a "gap": an ISO calendar week that has NO row whose comment
contains "weekly snapshot". For each such missing week, we download exactly
ONE Shari Temple ad-hoc snapshot from that week (the earliest by date/time).

Filenames:
  - Weekly-covered weeks are skipped (already downloaded elsewhere).
  - Gap fillers are saved as nationbuilder-snapshot-YYYY-MM-DD.dump, and if
    the comment carries a time (e.g. "9:00"), it is appended to avoid
    same-day collisions: nationbuilder-snapshot-YYYY-MM-DD-HHMM.dump

Typo correction: a leading date whose month/position is clearly wrong relative
to its neighbors is handled by a small manual override map (see FIX_DATES).

Auth: same as download_snapshots.py (cookie via --cookie-file / --cookie / env).
"""
import argparse
import os
import re
import sys
from datetime import date, datetime

from nb_backups import BASE_URL, parse_rows

OUT_DIR = os.path.dirname(os.path.abspath(__file__))
MATCH_PHRASE = "weekly snapshot"
DATE_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
TIME_RE = re.compile(r"\b(\d{1,2}):(\d{2})\b")

# Manual date corrections for known source typos: literal_comment_date -> real.
# 2023-03-09 sits between 2023-04-10 and 2023-04-08 in the list => 2023-04-09.
FIX_DATES = {
    "2023-03-09": "2023-04-09",
}


def comment_date(comment):
    """Return (date, corrected_str) or (None, None)."""
    m = DATE_RE.search(comment or "")
    if not m:
        return None, None
    raw = f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    fixed = FIX_DATES.get(raw, raw)
    try:
        y, mo, d = map(int, fixed.split("-"))
        return date(y, mo, d), fixed
    except ValueError:
        return None, None


def comment_time(comment):
    """Return HHMM string if a time is present, else None."""
    m = TIME_RE.search(comment or "")
    if not m:
        return None
    hh = int(m.group(1))
    mm = int(m.group(2))
    if 0 <= hh <= 23 and 0 <= mm <= 59:
        return f"{hh:02d}{mm:02d}"
    return None


def human(n):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


def compute_gap_fillers(rows):
    weekly = []
    shari_other = []
    for r in rows:
        comment = (r.comment or "").strip()
        req = (r.requester or "").strip()
        if MATCH_PHRASE in comment.lower():
            weekly.append(r)
        elif req == "Shari Temple":
            shari_other.append(r)

    # Weeks covered by a weekly snapshot (ISO year-week).
    covered_weeks = set()
    for r in weekly:
        d, _ = comment_date(r.comment)
        if d:
            iso = d.isocalendar()
            covered_weeks.add((iso[0], iso[1]))

    # Candidates in weeks NOT covered; pick earliest per missing week.
    by_week = {}  # (isoyear, isoweek) -> (date, time, row, fixed_str)
    for r in shari_other:
        d, fixed = comment_date(r.comment)
        if not d:
            continue
        iso = d.isocalendar()
        wk = (iso[0], iso[1])
        if wk in covered_weeks:
            continue
        t = comment_time(r.comment)
        key = (d, t or "9999")
        if wk not in by_week or key < by_week[wk][0:2]:
            by_week[wk] = (d, t or "9999", r, fixed)

    fillers = []
    for wk in sorted(by_week):
        d, t, r, fixed = by_week[wk]
        real_time = comment_time(r.comment)
        fillers.append((wk, d, real_time, r, fixed))
    return weekly, covered_weeks, fillers


def build_filename(fixed_date_str, hhmm):
    if hhmm:
        return f"nationbuilder-snapshot-{fixed_date_str}-{hhmm}.dump"
    return f"nationbuilder-snapshot-{fixed_date_str}.dump"


def download(url, cookie, dest):
    import requests
    headers = {"Cookie": cookie, "User-Agent": "Mozilla/5.0 (snapshot-downloader)"}
    with requests.get(url, headers=headers, stream=True, allow_redirects=True) as resp:
        ctype = resp.headers.get("Content-Type", "")
        if "text/html" in ctype.lower():
            raise RuntimeError(f"Server returned HTML (Content-Type: {ctype}); cookie likely invalid.")
        resp.raise_for_status()
        total = int(resp.headers.get("Content-Length", 0))
        written = 0
        last = -1
        tmp = dest + ".part"
        with open(tmp, "wb") as f:
            for chunk in resp.iter_content(chunk_size=1024 * 1024):
                if chunk:
                    f.write(chunk)
                    written += len(chunk)
                    if total:
                        pct = written * 100 // total
                        if pct >= last + 10:
                            last = pct - (pct % 10)
                            print(f"    {human(written)} / {human(total)} ({pct}%)", flush=True)
        os.replace(tmp, dest)
        return written


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--html", required=True)
    ap.add_argument("--cookie", default=os.environ.get("NB_COOKIE"))
    ap.add_argument("--cookie-file")
    ap.add_argument("--out", default=OUT_DIR)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    if args.cookie_file:
        with open(args.cookie_file, encoding="utf-8") as f:
            args.cookie = f.read().strip()

    rows = parse_rows(args.html)
    weekly, covered, fillers = compute_gap_fillers(rows)

    print(f"Weekly snapshots found: {len(weekly)} (covering {len(covered)} ISO weeks)")
    print(f"Gap weeks to fill (no weekly snapshot, filled by one Shari ad-hoc): {len(fillers)}\n")
    for wk, d, t, r, fixed in fillers:
        fname = build_filename(fixed, t)
        note = ""
        orig = DATE_RE.search(r.comment).group(0) if DATE_RE.search(r.comment) else ""
        if orig and orig != fixed:
            note = f"  (date corrected from {orig})"
        print(f"  ISO {wk[0]}-W{wk[1]:02d}  {fname}{note}")
        print(f"      comment: {r.comment!r}")
        print(f"      url:     {BASE_URL}{r.download_href}")
    print()

    if args.dry_run:
        print("Dry run only. No files downloaded.")
        return 0
    if not args.cookie:
        print("ERROR: no cookie provided.", file=sys.stderr)
        return 2

    os.makedirs(args.out, exist_ok=True)
    failures = []
    for i, (wk, d, t, r, fixed) in enumerate(fillers, 1):
        fname = build_filename(fixed, t)
        dest = os.path.join(args.out, fname)
        url = f"{BASE_URL}{r.download_href}"
        if os.path.exists(dest):
            print(f"[{i}/{len(fillers)}] SKIP (exists): {fname}")
            continue
        ts = datetime.now().strftime("%H:%M:%S")
        print(f"[{i}/{len(fillers)}] {ts} Downloading {fname}", flush=True)
        try:
            size = download(url, args.cookie, dest)
            print(f"    {datetime.now():%H:%M:%S} saved {human(size)} -> {dest}", flush=True)
        except Exception as e:
            print(f"    FAILED: {e}", file=sys.stderr)
            failures.append((fname, str(e)))

    print()
    if failures:
        print(f"Completed with {len(failures)} failure(s):")
        for fn, err in failures:
            print(f"  - {fn}: {err}")
        return 1
    print("All gap-filler snapshots downloaded successfully.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
