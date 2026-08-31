#!/usr/bin/env python3
"""
Shared parsing utilities for the NationBuilder snapshot tools.

This module holds the single implementation of the backups-listing HTML parser
used by download_snapshots.py, gapfill.py, and coverage_report.py. Each parsed
row exposes the download href, the requester, and the comment.

The parser is deliberately tolerant of imperfect saved HTML:
  - It starts a new row on a bare <td> when no <tr> is open, recovering HTML
    that was copied starting mid-row.
  - It flushes a pending row at end of input, recovering a missing </tr>.
"""

import re
from html.parser import HTMLParser

BASE_URL = "https://democratsabroad.nationbuilder.com"

# A download link looks like /admin/backups/<hex id>/download.
DOWNLOAD_HREF_RE = re.compile(r"/admin/backups/[0-9a-f]+/download")


class BackupRow:
    """One row of the backups table that has a download link."""

    __slots__ = ("download_href", "requester", "comment")

    def __init__(self):
        self.download_href = None
        self.requester = None
        self.comment = None

    def __repr__(self):
        return (f"BackupRow(requester={self.requester!r}, "
                f"comment={self.comment!r}, href={self.download_href!r})")


class BackupsParser(HTMLParser):
    """
    Walk the backups table and collect one BackupRow per row that contains a
    download link.

    Column mapping is derived from position rather than hard-coded indexes:
    the download <a> lives in the "File" cell; the Requester is the cell
    immediately before it, and the Comment is the cell immediately after it.
    """

    def __init__(self):
        super().__init__()
        self.rows = []
        self.in_row = False
        self.current = None
        self.td_index = -1
        self.file_td_index = None
        self.in_td = False
        self.text_buf = []
        self.td_texts = {}

    def _start_row(self):
        # Flush any pending row first (handles a row missing its </tr>, e.g.
        # HTML copied starting mid-<tr>).
        if self.in_row:
            self._commit_row()
        self.in_row = True
        self.current = BackupRow()
        self.td_index = -1
        self.file_td_index = None
        self.td_texts = {}

    def _commit_row(self):
        if self.current and self.current.download_href and self.file_td_index is not None:
            self.current.requester = self.td_texts.get(self.file_td_index - 1)
            self.current.comment = self.td_texts.get(self.file_td_index + 1)
            self.rows.append(self.current)
        self.current = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "tr":
            self._start_row()
        elif tag == "td":
            # A <td> outside any <tr> means the HTML began mid-row; start one so
            # the first entry is not lost.
            if not self.in_row:
                self._start_row()
            self.td_index += 1
            self.in_td = True
            self.text_buf = []
        elif tag == "a" and self.in_row:
            href = attrs.get("href", "")
            if DOWNLOAD_HREF_RE.search(href) and self.current.download_href is None:
                self.current.download_href = href
                self.file_td_index = self.td_index

    def handle_endtag(self, tag):
        if tag == "td" and self.in_row:
            self.td_texts[self.td_index] = "".join(self.text_buf).strip()
            self.in_td = False
        elif tag == "tr" and self.in_row:
            self._commit_row()
            self.in_row = False

    def handle_data(self, data):
        if self.in_td:
            self.text_buf.append(data)

    def close(self):
        # Flush a trailing row if the HTML ends without a closing </tr>.
        super().close()
        if self.in_row:
            self._commit_row()
            self.in_row = False


def parse_rows(html_path):
    """Parse a saved backups listing HTML file into a list of BackupRow."""
    with open(html_path, "r", encoding="utf-8") as f:
        html = f.read()
    parser = BackupsParser()
    parser.feed(html)
    parser.close()
    return parser.rows
