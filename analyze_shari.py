#!/usr/bin/env python3
"""Read-only analysis: list all rows in a backups HTML by requester, so we can
plan the 'fill the gaps' download of Shari Temple's non-weekly rows.

Reuses the parser from download_snapshots.py but also captures the Requester
column (the td immediately BEFORE the File/download td).
"""
import re
import sys
from html.parser import HTMLParser

MATCH_PHRASE = "weekly snapshot"
DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")


class Row:
    def __init__(self):
        self.requester = None
        self.download_href = None
        self.comment = None


class P(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = []
        self.in_row = False
        self.cur = None
        self.td_index = -1
        self.file_td = None
        self.in_td = False
        self.buf = []
        self.td_texts = {}

    def _start(self):
        if self.in_row and self.cur and self.cur.download_href:
            self.rows.append(self.cur)
        self.in_row = True
        self.cur = Row()
        self.td_index = -1
        self.file_td = None
        self.td_texts = {}

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "tr":
            self._start()
        elif tag == "td":
            if not self.in_row:
                self._start()
            self.td_index += 1
            self.in_td = True
            self.buf = []
        elif tag == "a" and self.in_row:
            href = attrs.get("href", "")
            if re.search(r"/admin/backups/[0-9a-f]+/download", href):
                if self.cur.download_href is None:
                    self.cur.download_href = href
                    self.file_td = self.td_index

    def handle_endtag(self, tag):
        if tag == "td" and self.in_row:
            self.td_texts[self.td_index] = "".join(self.buf).strip()
            self.in_td = False
        elif tag == "tr" and self.in_row:
            self._finish()

    def _finish(self):
        if self.cur and self.cur.download_href:
            if self.file_td is not None:
                self.cur.requester = self.td_texts.get(self.file_td - 1)
                self.cur.comment = self.td_texts.get(self.file_td + 1)
            self.rows.append(self.cur)
        self.in_row = False
        self.cur = None

    def feed_done(self):
        if self.in_row and self.cur and self.cur.download_href:
            if self.file_td is not None:
                self.cur.requester = self.td_texts.get(self.file_td - 1)
                self.cur.comment = self.td_texts.get(self.file_td + 1)
            self.rows.append(self.cur)
            self.in_row = False

    def handle_data(self, data):
        if self.in_td:
            self.buf.append(data)


def main():
    path = sys.argv[1]
    with open(path, encoding="utf-8") as f:
        html = f.read()
    p = P()
    p.feed(html)
    p.feed_done()

    total = len(p.rows)
    shari = [r for r in p.rows if (r.requester or "").strip() == "Shari Temple"]
    shari_weekly = [r for r in shari if MATCH_PHRASE in (r.comment or "").lower()]
    shari_nonweekly = [r for r in shari if MATCH_PHRASE not in (r.comment or "").lower()]

    print(f"Total rows with download link: {total}")
    print(f"Shari Temple rows: {len(shari)}")
    print(f"  - already covered (weekly snapshot): {len(shari_weekly)}")
    print(f"  - NOT covered (gap candidates): {len(shari_nonweekly)}")
    print()
    print("Shari Temple rows WITHOUT 'weekly snapshot' (the gap candidates):")
    for i, r in enumerate(shari_nonweekly, 1):
        c = (r.comment or "").strip()
        has_date = bool(DATE_RE.search(c))
        print(f"  {i:2d}. date_in_comment={'Y' if has_date else 'N'}  comment={c!r}")


if __name__ == "__main__":
    main()
