#!/usr/bin/env python3
"""
Download NationBuilder "weekly snapshot" backups listed in a saved HTML file.

- Parses the backups admin HTML (saved locally).
- Selects rows whose Comment contains "weekly snapshot" (case-insensitive)
  AND begins with an ISO date (YYYY-MM-DD).
- Downloads each matching backup, saving into this directory with the date
  appended to the filename.

Authentication: NationBuilder's /admin pages require a logged-in session.
Provide your browser session cookie via the --cookie option or the
NB_COOKIE environment variable. See instructions printed by --help-cookie.
"""

import argparse
import os
import re
import sys

from nb_backups import BASE_URL, parse_rows

HTML_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "downloadlinks", "downloadlinks2026.txt")
OUT_DIR = os.path.dirname(os.path.abspath(__file__))

# Comment must contain this phrase (case-insensitive) to be selected.
MATCH_PHRASE = "weekly snapshot"
# Leading ISO date used for the filename suffix.
DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")


# Matches a malformed leading date where the 4-digit year lost one digit,
# e.g. "205-03-21" (intended 2025-03-21). Year must look like 20x / 2x5 etc.
MALFORMED_DATE_RE = re.compile(r"^\s*(\d{3})-(\d{2})-(\d{2})\b")


def repair_date(comment):
    """Attempt to recover an ISO date from a comment whose leading date is
    malformed. Returns YYYY-MM-DD or None. Currently handles a 3-digit year
    that is missing one digit, reconstructing it against 2025 (the file's year)."""
    m = MALFORMED_DATE_RE.match(comment)
    if not m:
        return None
    yyy, mm, dd = m.group(1), m.group(2), m.group(3)
    # "205" -> insert the missing digit to reach a plausible 2025 year.
    # We assume the intended year is 2025 for this dataset.
    if yyy in ("205", "225", "202", "025"):
        year = "2025"
    else:
        return None
    if not (1 <= int(mm) <= 12 and 1 <= int(dd) <= 31):
        return None
    return f"{year}-{mm}-{dd}"


def select_weekly(rows):
    selected = []
    for r in rows:
        comment = (r.comment or "").strip()
        if MATCH_PHRASE in comment.lower():
            m = DATE_RE.search(comment)
            date = m.group(1) if m else repair_date(comment)
            selected.append((r.download_href, comment, date))
    return selected


def build_filename(date, comment, index):
    # NationBuilder snapshots are PostgreSQL pg_dump custom-format archives
    # (magic bytes "PGDM"), restored with pg_restore. Use the .dump extension.
    if date:
        return f"nationbuilder-snapshot-{date}.dump"
    # Fallback: no ISO date found in comment; use index to stay unique.
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", comment)[:40] or f"row{index}"
    return f"nationbuilder-snapshot-{safe}.dump"


def human(n):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


def download(url, cookie, dest):
    import requests
    headers = {
        "Cookie": cookie,
        "User-Agent": "Mozilla/5.0 (snapshot-downloader)",
    }
    with requests.get(url, headers=headers, stream=True, allow_redirects=True) as resp:
        ctype = resp.headers.get("Content-Type", "")
        # If we got HTML back, we're almost certainly looking at a login page.
        if "text/html" in ctype.lower():
            raise RuntimeError(
                f"Server returned HTML (Content-Type: {ctype}). "
                "The session cookie is likely missing, expired, or invalid."
            )
        resp.raise_for_status()
        total = int(resp.headers.get("Content-Length", 0))
        written = 0
        last_pct = -1
        tmp = dest + ".part"
        with open(tmp, "wb") as f:
            for chunk in resp.iter_content(chunk_size=1024 * 1024):
                if chunk:
                    f.write(chunk)
                    written += len(chunk)
                    if total:
                        pct = written * 100 // total
                        # Print progress only at each new 10% milestone to keep logs readable.
                        if pct >= last_pct + 10:
                            last_pct = pct - (pct % 10)
                            print(f"    {human(written)} / {human(total)} ({pct}%)", flush=True)
        os.replace(tmp, dest)
        return written


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cookie", default=os.environ.get("NB_COOKIE"),
                    help="NationBuilder session cookie header value. Defaults to $NB_COOKIE.")
    ap.add_argument("--cookie-file",
                    help="Path to a file containing the cookie header string.")
    ap.add_argument("--html", default=HTML_FILE, help="Path to saved backups HTML.")
    ap.add_argument("--out", default=OUT_DIR, help="Output directory.")
    ap.add_argument("--limit", type=int, default=None,
                    help="Only download the first N matching snapshots (from the top).")
    ap.add_argument("--dry-run", action="store_true",
                    help="List what would be downloaded without downloading.")
    args = ap.parse_args()

    # Resolve cookie: --cookie-file takes precedence over --cookie/env.
    if args.cookie_file:
        with open(args.cookie_file, "r", encoding="utf-8") as f:
            args.cookie = f.read().strip()

    rows = parse_rows(args.html)
    selected = select_weekly(rows)

    total_matched = len(selected)
    if args.limit is not None:
        selected = selected[: args.limit]

    print(f"Parsed {len(rows)} rows with download links.")
    if args.limit is not None:
        print(f"Matched {total_matched} rows containing '{MATCH_PHRASE}'; "
              f"limited to first {len(selected)}:\n")
    else:
        print(f"Matched {total_matched} rows containing '{MATCH_PHRASE}':\n")
    for i, (href, comment, date) in enumerate(selected, 1):
        fname = build_filename(date, comment, i)
        print(f"  {i:2d}. {date or '(no date)':10}  {fname}")
        print(f"      comment: {comment}")
        print(f"      url:     {BASE_URL}{href}")
    print()

    if args.dry_run:
        print("Dry run only. No files downloaded.")
        return 0

    if not args.cookie:
        print("ERROR: No session cookie provided. Re-run with --dry-run to preview, "
              "or provide --cookie / set $NB_COOKIE to download.", file=sys.stderr)
        return 2

    os.makedirs(args.out, exist_ok=True)
    failures = []
    for i, (href, comment, date) in enumerate(selected, 1):
        fname = build_filename(date, comment, i)
        dest = os.path.join(args.out, fname)
        url = f"{BASE_URL}{href}"
        if os.path.exists(dest):
            print(f"[{i}/{len(selected)}] SKIP (exists): {fname}")
            continue
        from datetime import datetime
        ts = datetime.now().strftime("%H:%M:%S")
        print(f"[{i}/{len(selected)}] {ts} Downloading {fname}", flush=True)
        try:
            size = download(url, args.cookie, dest)
            done = datetime.now().strftime("%H:%M:%S")
            print(f"    {done} saved {human(size)} -> {dest}", flush=True)
        except Exception as e:
            print(f"    FAILED: {e}", file=sys.stderr)
            failures.append((fname, str(e)))

    print()
    if failures:
        print(f"Completed with {len(failures)} failure(s):")
        for fname, err in failures:
            print(f"  - {fname}: {err}")
        return 1
    print("All matching snapshots downloaded successfully.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
