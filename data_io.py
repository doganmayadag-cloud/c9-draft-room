"""Low-level readers for the GRID hackathon data (compressed event feeds + meta CSVs)."""

import csv
import io
import json
from pathlib import Path
from typing import Iterator

from config import LOL_DIR, META_DIR, DATA_DIR


def open_zst_text(path: Path):
    """Open a .jsonl.zst file as a text stream (Python 3.14 stdlib, or the zstandard package)."""
    try:
        from compression import zstd  # Python 3.14+
        return zstd.open(path, "rt", encoding="utf-8")
    except ImportError:
        import zstandard  # Python <= 3.13: pip install zstandard
        return zstandard.open(path, "rt", encoding="utf-8")


def iter_envelopes(path: Path) -> Iterator[dict]:
    """Yield every envelope (one JSON line) of a series feed."""
    with open_zst_text(path) as fh:
        for line in fh:
            line = line.strip()
            if line:
                yield json.loads(line)


def read_csv(path: Path, title: str = "lol") -> list[dict]:
    """Read a CSV into dicts, keeping only rows for one game title when a 'title' column exists."""
    with open(path, encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    if rows and "title" in rows[0]:
        rows = [r for r in rows if r["title"] == title]
    return rows


def read_meta(name: str) -> list[dict]:
    """Read one of the meta tables: teams, players, tournaments, characters, games, rosters."""
    return read_csv(META_DIR / f"{name}.csv")


def read_series_index() -> list[dict]:
    """lol/series.csv: one row per series with event, stage, date, teams and feed file."""
    return read_csv(LOL_DIR / "series.csv")


def feed_path(series_row: dict) -> Path:
    """Absolute path of a series feed from its series.csv row."""
    return DATA_DIR / series_row["file"]


def check_data() -> list[str]:
    """Return a list of problems with the data folder (empty list = all good)."""
    problems = []
    if not LOL_DIR.exists():
        problems.append(f"LoL folder not found: {LOL_DIR}")
    elif not (LOL_DIR / "series.csv").exists():
        problems.append(f"series.csv not found in {LOL_DIR}")
    for name in ("games", "rosters", "teams", "players"):
        if not (META_DIR / f"{name}.csv").exists():
            problems.append(f"meta table missing: {META_DIR / (name + '.csv')}")
    return problems
