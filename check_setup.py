"""Quick health check: is the data in place, is the cache built, does a team report look sane?

    python check_setup.py            # default team: Cloud9 Kia
    python check_setup.py "T1"
"""

import sqlite3
import statistics
import sys

from config import CACHE_DB, DATA_DIR
from data_io import check_data


def main(team_query: str = "Cloud9"):
    print(f"Data folder: {DATA_DIR}")
    problems = check_data()
    if problems:
        print("Data problems:\n  " + "\n  ".join(problems))
        print("\nDownload the data first (see README.md, 'Setup').")
        return
    print("Data folder OK.")

    if not CACHE_DB.exists():
        print("\nCache not built yet. Run:  python build_cache.py")
        return

    con = sqlite3.connect(CACHE_DB)
    q = lambda sql, *a: con.execute(sql, a).fetchall()
    for table in ("series", "games", "roster", "draft", "objectives", "teams"):
        print(f"  {table:<11} {q(f'SELECT COUNT(*) FROM {table}')[0][0]:>7} rows")

    team = q("SELECT team_id, name FROM teams WHERE name LIKE ? ORDER BY series_count DESC LIMIT 1",
             f"%{team_query}%")
    if not team:
        print(f"\nNo team matches '{team_query}'.")
        return
    team_id, name = team[0]

    games = q("""SELECT game_id, winner_team_id = ?, CASE WHEN blue_team_id = ? THEN 'blue' ELSE 'red' END
                 FROM games WHERE blue_team_id = ? OR red_team_id = ? ORDER BY started_at DESC""",
              team_id, team_id, team_id, team_id)
    wins = sum(1 for g in games if g[1])
    print(f"\n{name}: {len(games)} games, {wins} wins ({wins / max(len(games), 1):.0%})")

    first_drake = 0
    for gid, _, _ in games:
        row = q("SELECT team_id FROM objectives WHERE game_id = ? AND kind = 'drake' ORDER BY game_seconds LIMIT 1", gid)
        first_drake += bool(row and row[0][0] == team_id)
    print(f"  First drake: {first_drake}/{len(games)} games")

    tower_times = [r[0] for r in q("""SELECT MIN(game_seconds) FROM objectives
                                       WHERE kind = 'tower' AND team_id = ? GROUP BY game_id""", team_id)]
    if tower_times:
        print(f"  Median time of their first tower: {statistics.median(tower_times) / 60:.1f} min")

    print("  Most played champions by role:")
    for role in ("TOP", "JNG", "MID", "BOT", "SUP"):
        rows = q("""SELECT champion, COUNT(*) n FROM roster WHERE team_id = ? AND role = ?
                    GROUP BY champion ORDER BY n DESC LIMIT 3""", team_id, role)
        print(f"    {role}: " + ", ".join(f"{c} ({n})" for c, n in rows))

    bans = q("""SELECT champion, COUNT(*) n FROM draft WHERE team_id = ? AND action = 'ban'
                GROUP BY champion ORDER BY n DESC LIMIT 5""", team_id)
    print("  Most banned by them: " + ", ".join(f"{c} ({n})" for c, n in bans))
    con.close()


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "Cloud9")
