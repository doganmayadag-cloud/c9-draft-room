"""Project-wide paths and constants for C9 Draft Room.

The GRID hackathon data lives NEXT TO this project, never inside it:

    hackathon/
    ├── grid-data/        <- stl-hackathon-2026-grid-starter (lol + meta)
    └── c9-draft-room/    <- this repository

Set the STL_DATA_DIR environment variable to point somewhere else.
"""

import os
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("STL_DATA_DIR", PROJECT_DIR.parent / "grid-data")).resolve()
LOL_DIR = DATA_DIR / "lol"
META_DIR = DATA_DIR / "meta"

# Derived data built from the GRID files. It contains licensed data,
# so the whole folder is git-ignored and must never be committed.
CACHE_DIR = PROJECT_DIR / "cache"
CACHE_DB = CACHE_DIR / "lol_games.sqlite"

# Rosters in meta/rosters.csv list each team's five players in role order.
ROLES = ["TOP", "JNG", "MID", "BOT", "SUP"]

# Objective event names (player-completed-<name>) we keep, grouped for analysis.
DRAKE_PREFIX = "slay"
DRAKE_SUFFIX = "Drake"
OBJECTIVE_GROUPS = {
    "slayVoidGrub": "voidgrub",
    "slayRiftHerald": "herald",
    "slayBaron": "baron",
    "slayVoraciousAtakhan": "atakhan",
    "slayRuinousAtakhan": "atakhan",
    "slayElderDragon": "elder",
}
