# C9 Draft Room

Macro scouting and Fearless Draft room for League of Legends coaches.
Built for the **Cloud9 x JetBrains: Sky's The Limit Hackathon 2026** (Category 2: LoL Macro Scouting & Draft Management).

> Work in progress. Done: data layer, opponent scouting, own-team review, match plan with fight replays. Next: the Fearless Draft room.

## What it does (target)

1. **Scouting report**: pick an opponent and the last N games. See their objective habits (first drake, first tower, void grubs, herald), side win rates, every player's numbers and champion pool, teamfight record and draft tendencies. Every number shows the games behind it.
2. **Team review**: the same view for your own team, plus review points: first deaths in teamfights, deaths followed by an enemy objective, games lost after a gold lead, gold difference over time with every fight marked. The tool shows numbers, not verdicts: the coach decides what is a plan and what is a problem.
3. **Match plan**: pick your team and the next opponent. The tool compares the two and writes suggestions such as *"they take first drake at 6:30, we take ours at 8:10: have bot-side priority before 5:45"*, each with its numbers and a strength label based on sample size. A fight replay on the map shows the moments behind each point.
4. **Fearless Draft room**: plan a Bo3/Bo5 series. Champions used earlier in the series are locked for both teams, and the tool warns you what spending a champion now costs you later.
5. **Match prep note**: a one-page summary for the players.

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

# 4. Open the app in your browser
python -m streamlit run app.py
```

The data folder can be anywhere: set `STL_DATA_DIR` to its path.

## Project layout

| File | Role |
| --- | --- |
| `config.py` | Paths and constants |
| `data_io.py` | Readers for the compressed GRID feeds and meta tables |
| `roles.py` | Infers each player's role from early-game map positions (GRID feeds have no role labels) |
| `build_cache.py` | Turns 745 feeds into a small SQLite cache: games, rosters with roles, draft actions in order, objectives, every kill with time and map position, end-of-game player stats, gold per minute |
| `check_setup.py` | Health check and a sample team summary |
| `analytics.py` | Scouting metrics: objectives vs league average, champion pools, draft tendencies, plain-language takeaways. Every number carries its sample size |
| `review.py` | Player stats (KDA, CS, gold diff vs lane opponent, damage share, vision), teamfight detection, death maps, gold-lead review |
| `matchplan.py` | Match plan: objective race, objective fights, teamfight presence (was each player at the first kill?), ultimates in fights, anti-heal, closing games, and data-backed suggestions with a strength label |
| `replay.py` | Animated teamfight replay on a schematic map, with late/absent players, first death and deaths without R marked |
| `app.py` | Streamlit app with three views: *Match plan*, *Scout an opponent* and *Review my team* |
| `tests/` | Unit tests (`python -m pytest`) |

## Built with JetBrains tools

- **PyCharm** (All Products Pack) for the whole project.
- **Junie** (JetBrains AI Ultimate) wrote the unit tests for role inference (`tests/test_roles.py`).

More details will be added as the project grows.

## License

Code: MIT. Data: GRID, hackathon-only license (not redistributed here).
