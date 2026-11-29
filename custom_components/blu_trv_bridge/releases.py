# SPDX-License-Identifier: Apache-2.0
"""Look up TRV-specific entries in the manufacturer's mixed-device release notes."""

import re
from html.parser import HTMLParser

CHANGELOG = "https://shelly-api-docs.shelly.cloud/docs-ble/changelog_mg27/"


class ReleaseNotes(HTMLParser):
    def __init__(self):
        super().__init__()
        self.version = None
        self.tag = None
        self.parts = []
        self.versions = set()

    def handle_starttag(self, tag, attrs):
        if tag in {"h2", "li"}:
            self.tag = tag
            self.parts = []

    def handle_data(self, data):
        if self.tag:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if self.tag != tag:
            return
        text = "".join(self.parts).strip()
        if tag == "h2":
            match = re.match(r"\[(?:BLU_FW )?(\d+)\.(\d+)\.(\d+)\]", text)
            self.version = tuple(map(int, match.groups())) if match else None
        elif self.version and re.match(r"(?:Shelly BLU )?TRV\b", text):
            self.versions.add(self.version)
        self.tag = None


def published_release(html, installed):
    parser = ReleaseNotes()
    parser.feed(html)
    if not parser.versions:
        raise ValueError("Shelly's release notes contain no identifiable TRV version.")
    latest = max(parser.versions)
    match = re.search(r"(?:^|/)v?(\d+)\.(\d+)\.(\d+)(?:@|$)", installed or "")
    current = tuple(map(int, match.groups())) if match else None
    return {
        "published": ".".join(map(str, latest)),
        "newer": latest > current if current else None,
    }
