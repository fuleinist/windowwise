"""Postcode lookup from the bundled table.

The table covers 58 Australian suburbs across all states and territories.
It is small on purpose. A complete postcode file would be 3000 rows and
would still not say which street the user lives on.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

DATA_FILE = Path(__file__).resolve().parent.parent / "data" / "postcodes.csv"


@dataclass(frozen=True)
class Location:
    postcode: str
    suburb: str
    state: str
    lat: float
    lon: float

    @property
    def label(self) -> str:
        return f"{self.suburb}, {self.state} {self.postcode}"


class UnknownPostcode(LookupError):
    """Raised when a postcode is not in the bundled table."""


@lru_cache(maxsize=1)
def _table() -> tuple[Location, ...]:
    rows: list[Location] = []
    with DATA_FILE.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            rows.append(
                Location(
                    postcode=str(row["postcode"]).strip().zfill(4),
                    suburb=str(row["suburb"]).strip(),
                    state=str(row["state"]).strip(),
                    lat=float(row["lat"]),
                    lon=float(row["lon"]),
                )
            )
    return tuple(rows)


def lookup(postcode: str) -> Location:
    """Resolve a postcode. Raise UnknownPostcode when absent."""

    want = str(postcode).strip().zfill(4)
    for row in _table():
        if row.postcode == want:
            return row
    raise UnknownPostcode(
        f"Postcode {want} is not in the built-in table. "
        f"Use latitude and longitude instead."
    )


def search(query: str, limit: int = 12) -> list[Location]:
    """Search by postcode prefix, suburb name or state code."""

    text = (query or "").strip().lower()
    if not text:
        return []
    hits = [
        row
        for row in _table()
        if row.postcode.startswith(text)
        or text in row.suburb.lower()
        or row.state.lower() == text
    ]
    hits.sort(key=lambda r: (not r.postcode.startswith(text), r.suburb))
    return hits[:limit]


def all_locations() -> list[Location]:
    return list(_table())