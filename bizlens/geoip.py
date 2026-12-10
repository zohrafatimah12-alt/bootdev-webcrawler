"""Offline country estimates for the Gemini free-tier eligibility check.

Data: DB-IP "IP to Country Lite" (https://db-ip.com), licensed under Creative
Commons Attribution 4.0 (https://creativecommons.org/licenses/by/4.0/). Pages
that use the result must link to DB-IP ("IP Geolocation by DB-IP"). BizLens
changes the data only by converting the monthly CSV into a compact, merged
lookup table. DB-IP describes the Lite data as having reduced accuracy.

- The file is downloaded while the container image is built (`fetch`), never
  committed to the repository, and read at start-up (`CountryTable.load`).
- Lookups need no network. An address that is missing, private, malformed or
  coded with anything but two letters gives "" (unknown), and unknown places
  get no AI requests (see bizlens.web.regions).

Commands:
  python -m bizlens.geoip fetch --out PATH      # download this or last month
  python -m bizlens.geoip build CSV.gz --out PATH
  python -m bizlens.geoip lookup PATH ADDRESS
"""

from __future__ import annotations

import argparse
import bisect
import csv
import gzip
import io
import ipaddress
import json
import os
import re
import struct
import sys
import tempfile
from array import array
from datetime import date
from pathlib import Path

ATTRIBUTION_URL = "https://db-ip.com"
LICENCE_URL = "https://creativecommons.org/licenses/by/4.0/"
DOWNLOAD = "https://download.db-ip.com/free/dbip-country-lite-{month}.csv.gz"
MAGIC = b"BZGEO1\n"
MAX_DOWNLOAD_BYTES = 100 * 1024 * 1024
MIN_RANGES = 50_000                   # a real monthly file has hundreds of thousands
CODE = re.compile(r"^[A-Z]{2}$")
V4_MAPPED = 0xFFFF << 32               # IPv4 addresses live at ::ffff:a.b.c.d


def _key(address: str) -> int | None:
    try:
        ip = ipaddress.ip_address(address.strip().split("%")[0])
    except ValueError:
        return None
    if ip.version == 4:
        return V4_MAPPED | int(ip)
    if ip.ipv4_mapped is not None:
        return V4_MAPPED | int(ip.ipv4_mapped)
    return int(ip)


def build_ranges(rows) -> list[tuple[int, int, str]]:
    """Sorted, merged (start, end, country) ranges from CSV rows."""
    ranges = []
    for row in rows:
        if len(row) < 3:
            continue
        start, end, country = _key(row[0]), _key(row[1]), row[2].strip().upper()
        if start is None or end is None or end < start or not CODE.match(country) \
                or country == "ZZ":
            continue
        ranges.append((start, end, country))
    ranges.sort()
    merged: list[tuple[int, int, str]] = []
    for start, end, country in ranges:
        if merged and merged[-1][2] == country and merged[-1][1] + 1 >= start:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end), country)
        elif merged and start <= merged[-1][1]:
            continue                       # overlapping data: keep the first range
        else:
            merged.append((start, end, country))
    return merged


def write_table(ranges, out: Path, source: str) -> None:
    starts_hi, starts_lo = array("Q"), array("Q")
    ends_hi, ends_lo = array("Q"), array("Q")
    codes = bytearray()
    for start, end, country in ranges:
        starts_hi.append(start >> 64), starts_lo.append(start & (2**64 - 1))
        ends_hi.append(end >> 64), ends_lo.append(end & (2**64 - 1))
        codes += country.encode("ascii")
    meta = json.dumps({"source": source, "ranges": len(ranges),
                       "licence": "CC BY 4.0", "attribution": ATTRIBUTION_URL}).encode()
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=out.parent, delete=False) as handle:
        handle.write(MAGIC + struct.pack("<II", len(meta), len(ranges)) + meta)
        for part in (starts_hi, starts_lo, ends_hi, ends_lo):
            handle.write(part.tobytes())
        handle.write(bytes(codes))
    # Temporary files are created owner-only (0600). The table is public data
    # and the app runs as another user than the build, so let everyone read it.
    os.chmod(handle.name, 0o644)
    Path(handle.name).replace(out)


def build(csv_gz: Path, out: Path) -> int:
    with gzip.open(csv_gz, "rt", encoding="utf-8", newline="") as handle:
        ranges = build_ranges(csv.reader(handle))
    if len(ranges) < MIN_RANGES:
        raise ValueError(f"Only {len(ranges)} usable ranges; refusing a damaged file.")
    write_table(ranges, out, csv_gz.name)
    return len(ranges)


class CountryTable:
    def __init__(self, starts_hi, starts_lo, ends_hi, ends_lo, codes: bytes, meta: dict):
        self.starts = [(h << 64) | l for h, l in zip(starts_hi, starts_lo)]
        self.ends_hi, self.ends_lo, self.codes, self.meta = ends_hi, ends_lo, codes, meta

    @classmethod
    def load(cls, path: str | Path) -> "CountryTable":
        data = Path(path).read_bytes()
        if not data.startswith(MAGIC):
            raise ValueError("Not a BizLens country table.")
        meta_size, count = struct.unpack_from("<II", data, len(MAGIC))
        offset = len(MAGIC) + 8
        meta = json.loads(data[offset:offset + meta_size])
        offset += meta_size
        parts = []
        for _ in range(4):
            part = array("Q")
            part.frombytes(data[offset:offset + 8 * count])
            parts.append(part)
            offset += 8 * count
        codes = data[offset:offset + 2 * count]
        if len(codes) != 2 * count:
            raise ValueError("Country table is truncated.")
        return cls(*parts, codes, meta)

    def __len__(self) -> int:
        return len(self.starts)

    def country(self, address: str) -> str:
        key = _key(address or "")
        if key is None:
            return ""
        i = bisect.bisect_right(self.starts, key) - 1
        if i < 0 or key > ((self.ends_hi[i] << 64) | self.ends_lo[i]):
            return ""
        return self.codes[2 * i:2 * i + 2].decode("ascii")


def _months(today: date) -> list[str]:
    previous = date(today.year - (today.month == 1), (today.month - 2) % 12 + 1, 1)
    return [today.strftime("%Y-%m"), previous.strftime("%Y-%m")]


def fetch(out: Path, session=None, today: date | None = None) -> str:
    """Download this month's file (or last month's, early in a month) and build
    the table. Used only while building the container image."""
    import requests
    session = session or requests.Session()
    problems = []
    for month in _months(today or date.today()):
        url = DOWNLOAD.format(month=month)
        response = session.get(url, timeout=(10, 120), stream=True)
        if response.status_code != 200:
            problems.append(f"{month}: HTTP {response.status_code}")
            continue
        body = io.BytesIO()
        for chunk in response.iter_content(1 << 20):
            body.write(chunk)
            if body.tell() > MAX_DOWNLOAD_BYTES:
                raise ValueError("The country file is unexpectedly large.")
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / f"dbip-country-lite-{month}.csv.gz"
            source.write_bytes(body.getvalue())
            count = build(source, out)
        return f"Built {out} from {source.name}: {count:,} ranges."
    raise RuntimeError("Could not download the DB-IP country file: " + "; ".join(problems))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="action", required=True)
    f = sub.add_parser("fetch")
    f.add_argument("--out", required=True, type=Path)
    b = sub.add_parser("build")
    b.add_argument("csv", type=Path)
    b.add_argument("--out", required=True, type=Path)
    look = sub.add_parser("lookup")
    look.add_argument("table", type=Path)
    look.add_argument("address")
    args = parser.parse_args(argv)
    if args.action == "fetch":
        print(fetch(args.out))
    elif args.action == "build":
        print(f"{build(args.csv, args.out):,} ranges")
    else:
        print(CountryTable.load(args.table).country(args.address) or "unknown")
    return 0


if __name__ == "__main__":
    sys.exit(main())
