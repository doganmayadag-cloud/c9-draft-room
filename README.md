# C9 Draft Room

Macro scouting and Fearless Draft room for League of Legends coaches.
Built for the **Cloud9 x JetBrains: Sky's The Limit Hackathon 2026** (Category 2: LoL Macro Scouting & Draft Management).

> Work in progress. Phase 1: data layer.

## What it does (target)

1. **Scouting report**: pick an opponent and the last N games. See their objective habits (first drake, first tower, void grubs, herald), side win rates, champion pools by role and draft tendencies. Every insight shows the numbers behind it.
2. **Fearless Draft room**: plan a Bo3/Bo5 series. Champions used earlier in the series are locked for both teams, and the tool warns you what spending a champion now costs you later.
3. **Match prep note**: a one-page summary for the players.

## Data

Official esports data by [GRID](https://grid.gg), from the hackathon's
[starter repository](https://github.com/cloud9esports/stl-hackathon-2026-grid-starter):
745 LoL series (LCK, LEC, LTA, LCS, 2025-2026).

The data is licensed only for this hackathon. **It is not included in this repository** and must never be committed.
The project reads it from a folder next to the project and builds a local cache that is also git-ignored.

## Setup

Requires Python 3.14 (or 3.10+ with the `zstandard` package) and Git.

```bash
mkdir hackathon && cd hackathon

# 1. Data, next to the project (only the LoL and meta folders, about 360 MB)
git clone --filter=blob:none --sparse https://github.com/cloud9esports/stl-hackathon-2026-grid-starter.git grid-data
cd grid-data && git sparse-checkout set lol meta && cd ..

# 2. This project
git clone https://github.com/doganmayadag-cloud/c9-draft-room.git
cd c9-draft-room
pip install -r requirements.txt

# 3. Build the local cache (about 3 minutes) and check it
python build_cache.py
python check_setup.py
```

The data folder can be anywhere: set `STL_DATA_DIR` to its path.

## Project layout

| File | Role |
| --- | --- |
| `config.py` | Paths and constants |
| `data_io.py` | Readers for the compressed GRID feeds and meta tables |
| `roles.py` | Infers each player's role from early-game map positions (GRID feeds have no role labels) |
| `build_cache.py` | Turns 745 feeds into a small SQLite cache: games, rosters with roles, draft actions in order, objectives with game time |
| `check_setup.py` | Health check and a sample team summary |

## Built with JetBrains tools

PyCharm and Junie (details will be added as the project grows).

## License

Code: MIT. Data: GRID, hackathon-only license (not redistributed here).
