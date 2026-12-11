"""Build the local SQLite cache from the GRID LoL feeds and meta tables.

Run once after downloading the data (takes a few minutes):

    python build_cache.py

The cache holds licensed GRID data, so cache/ is git-ignored.
"""

import os
import sqlite3
import sys
import time

from config import CACHE_DB, CACHE_DIR, OBJECTIVE_GROUPS, ROLES
from data_io import check_data, feed_path, iter_envelopes, read_meta, read_series_index
from roles import GameSamples, settle_roles

SCHEMA = """
CREATE TABLE series (
    series_id TEXT PRIMARY KEY, event TEXT, stage TEXT, scheduled_start TEXT, teams TEXT
);
CREATE TABLE games (
    game_id TEXT PRIMARY KEY, series_id TEXT, game_number INTEGER, patch TEXT, started_at TEXT,
    winner_team_id TEXT, blue_team_id TEXT, blue_team_name TEXT, red_team_id TEXT, red_team_name TEXT,
    duration_s INTEGER
);
CREATE TABLE roster (
    game_id TEXT, series_id TEXT, game_number INTEGER, team_id TEXT, team_name TEXT, side TEXT,
    player_id TEXT, player_name TEXT, role TEXT, champion TEXT
);
CREATE TABLE draft (
    series_id TEXT, game_number INTEGER, game_id TEXT, seq INTEGER, team_id TEXT, team_name TEXT,
    side TEXT, action TEXT, champion TEXT
);
CREATE TABLE objectives (
    series_id TEXT, game_number INTEGER, game_id TEXT, team_id TEXT, side TEXT,
    kind TEXT, detail TEXT, game_seconds INTEGER
);
CREATE TABLE teams (team_id TEXT PRIMARY KEY, name TEXT, series_count INTEGER, events TEXT, last_seen TEXT);
CREATE TABLE player_stats (
    game_id TEXT, player_id TEXT, team_id TEXT, kills INTEGER, deaths INTEGER, assists INTEGER,
    cs INTEGER, gold INTEGER, damage_share REAL, damage_taken INTEGER, vision REAL, wards_killed INTEGER,
    gold10 INTEGER, gold15 INTEGER
);
CREATE TABLE kills (
    game_id TEXT, game_seconds INTEGER, killer_id TEXT, killer_team TEXT,
    victim_id TEXT, victim_team TEXT, x REAL, y REAL, assists TEXT
);
CREATE TABLE gold_timeline (game_id TEXT, minute INTEGER, team_id TEXT, gold INTEGER);
CREATE TABLE kill_snap (
    game_id TEXT, game_seconds INTEGER, victim_id TEXT, player_id TEXT, team_id TEXT, x REAL, y REAL, alive INTEGER
);
CREATE TABLE abilities (game_id TEXT, game_seconds INTEGER, player_id TEXT, team_id TEXT, ability TEXT);
CREATE TABLE purchases (game_id TEXT, game_seconds INTEGER, player_id TEXT, team_id TEXT, item TEXT);
CREATE TABLE positions (game_id TEXT, t INTEGER, player_id TEXT, team_id TEXT, x REAL, y REAL, alive INTEGER);
CREATE INDEX idx_roster_team ON roster(team_id);
CREATE INDEX idx_draft_team ON draft(team_id);
CREATE INDEX idx_obj_game ON objectives(game_id);
CREATE INDEX idx_ps_game ON player_stats(game_id);
CREATE INDEX idx_kills_game ON kills(game_id);
CREATE INDEX idx_gold_game ON gold_timeline(game_id);
CREATE INDEX idx_snap_game ON kill_snap(game_id);
CREATE INDEX idx_abil_game ON abilities(game_id);
CREATE INDEX idx_buy_game ON purchases(game_id);
CREATE INDEX idx_pos_game ON positions(game_id);
"""


def current_game(state: dict) -> dict:
    """The game the event happened in: the last game listed in the series state."""
    games = (state or {}).get("games") or []
    return games[-1] if games else {}


def game_clock(state: dict):
    clock = current_game(state).get("clock") or {}
    return clock.get("currentSeconds")


def _players(game_state: dict):
    for team in game_state.get("teams") or []:
        for p in team.get("players") or []:
            yield team, p


def _final_player_rows(gid: str, game_state: dict, snaps: dict) -> list:
    """End-of-game stats for every player, from the last full game state."""
    rows = []
    for team, p in _players(game_state):
        units = {u.get("unitName"): u.get("count", 0) for u in (p.get("unitKills") or [])}
        pid = p.get("id")
        rows.append((
            gid, pid, team.get("id"), p.get("kills"), p.get("deaths"), p.get("killAssistsGiven"),
            units.get("minion", 0) + units.get("neutralMinion", 0), p.get("totalMoneyEarned"),
            p.get("damagePercentage"), p.get("damageTaken"), p.get("visionScore"), units.get("ward", 0),
            snaps.get(600, {}).get(pid), snaps.get(900, {}).get(pid),
        ))
    return rows


POS_STEP = 2                 # seconds between position samples kept for fight replays
POS_BEFORE, POS_AFTER = 20, 8  # replay window around every kill


def _positions_near_kills(gid: str, samples: list, kill_times: list) -> list:
    """Keep only position samples that fall in a replay window around a kill."""
    if not kill_times:
        return []
    kill_times = sorted(kill_times)
    rows, k = [], 0
    for t, players in samples:
        while k < len(kill_times) and kill_times[k] + POS_AFTER < t:
            k += 1
        if k < len(kill_times) and kill_times[k] - POS_BEFORE <= t:
            rows += [(gid, t, pid, tid, x, y, alive) for pid, tid, x, y, alive in players]
    return rows


def parse_feed(series_row: dict, game_ids: dict):
    """Extract draft actions, objectives and durations from one series feed.

    game_ids maps (series_id, game_number) -> game_id from meta/games.csv.
    """
    sid = series_row["series_id"]
    draft_rows, obj_rows, durations = [], [], {}
    samples = {}  # game_id -> GameSamples (for role inference)
    game_no = 1          # draft actions before a game belong to the upcoming game
    draft_seq = 0
    first_blood_done = set()
    towers_seen = set()
    kill_rows, player_rows, gold_rows = [], [], []
    snaps = {}        # game_id -> {600: {pid: gold}, 900: {...}}
    last_minute = {}  # game_id -> last minute written to gold_timeline
    last_full = {}    # game_id -> latest game state that has full player stats
    snap_rows, ability_rows, buy_rows, pos_rows = [], [], [], []
    pos_samples = {}  # game_id -> [(t, [(pid, team, x, y, alive)])]
    kill_times = {}   # game_id -> [seconds]
    dead = {}         # game_id -> set of player ids currently dead

    for env in iter_envelopes(feed_path(series_row)):
        for ev in env.get("events", []):
            etype = ev.get("type", "")
            actor = ev.get("actor") or {}
            astate = actor.get("state") or {}
            target = ev.get("target") or {}
            sstate = ev.get("seriesState") or {}

            if etype in ("team-banned-character", "team-picked-character"):
                draft_seq += 1
                draft_rows.append((
                    sid, game_no, game_ids.get((sid, game_no)), draft_seq,
                    actor.get("id"), astate.get("name"), astate.get("side"),
                    "ban" if "banned" in etype else "pick",
                    (target.get("state") or {}).get("name"),
                ))
                continue

            if etype == "series-ended-game":
                g_end = current_game(sstate)
                gid_end = g_end.get("id") or game_ids.get((sid, game_no))
                if gid_end:
                    final = g_end if any(p.get("unitKills") is not None for _, p in _players(g_end)) \
                        else last_full.get(gid_end, g_end)
                    player_rows += _final_player_rows(gid_end, final, snaps.get(gid_end, {}))
                    pos_rows += _positions_near_kills(gid_end, pos_samples.pop(gid_end, []),
                                                      kill_times.get(gid_end, []))
                game_no += 1
                draft_seq = 0
                continue

            g = current_game(sstate)
            gno = g.get("sequenceNumber") or game_no
            gid = g.get("id") or game_ids.get((sid, gno))
            secs = game_clock(sstate)
            if gid:
                gs = samples.setdefault(gid, GameSamples())
                gs.add_state(g, secs)
                if etype == "player-purchased-item":
                    gs.add_purchase(actor.get("id"), (target.get("state") or {}).get("name"))
                if etype == "player-used-ability" and secs is not None:
                    ability_rows.append((gid, secs, actor.get("id"), astate.get("teamId"),
                                         (target.get("state") or {}).get("name") or target.get("id")))
                elif etype == "player-purchased-item" and secs is not None:
                    buy_rows.append((gid, secs, actor.get("id"), astate.get("teamId"),
                                     (target.get("state") or {}).get("name") or target.get("id")))
                elif etype == "game-respawned-player":
                    for side in (actor, target):
                        if side.get("type") == "player":
                            dead.setdefault(gid, set()).discard(side.get("id"))
                if g.get("teams") and secs is not None and secs >= 0:
                    plist = pos_samples.setdefault(gid, [])
                    if not plist or secs - plist[-1][0] >= POS_STEP:
                        gone = dead.get(gid, set())
                        snap = [(p.get("id"), team.get("id"), (p.get("position") or {}).get("x"),
                                 (p.get("position") or {}).get("y"), 0 if p.get("id") in gone else 1)
                                for team, p in _players(g) if p.get("position")]
                        if len(snap) == 10:
                            plist.append((secs, snap))
                if g.get("teams"):
                    if any(p.get("unitKills") is not None for _, p in _players(g)):
                        last_full[gid] = g
                    if secs is not None and secs >= 0:
                        gold = {p.get("id"): p.get("totalMoneyEarned") for _, p in _players(g)}
                        game_snaps = snaps.setdefault(gid, {})
                        for mark in (600, 900):
                            if secs >= mark and mark not in game_snaps and None not in gold.values():
                                game_snaps[mark] = gold
                        minute = int(secs // 60)
                        if minute > last_minute.get(gid, -1) and None not in gold.values():
                            last_minute[gid] = minute
                            team_gold = {}
                            for team, p in _players(g):
                                tid = team.get("id")
                                team_gold[tid] = team_gold.get(tid, 0) + (p.get("totalMoneyEarned") or 0)
                            gold_rows += [(gid, minute, tid, v) for tid, v in team_gold.items()]

            if etype == "team-won-game":
                clock = ((target.get("state") or {}).get("clock") or {}).get("currentSeconds")
                durations[gid] = clock if clock is not None else secs
                continue

            if etype.startswith("player-completed-slay"):
                name = etype[len("player-completed-"):]
                if name.endswith("Drake"):
                    kind, detail = "drake", name[len("slay"):-len("Drake")]
                elif name in OBJECTIVE_GROUPS:
                    kind, detail = OBJECTIVE_GROUPS[name], ""
                else:
                    continue  # scuttlers and other minor camps
                obj_rows.append((sid, gno, gid, astate.get("teamId"), astate.get("side"), kind, detail, secs))
            elif etype in ("team-destroyed-tower", "player-destroyed-tower"):
                # A tower can be credited to a team, to a player, or to both: keep it once.
                tower_id = target.get("id", "")
                key = (gid, tower_id)
                if key in towers_seen:
                    continue
                towers_seen.add(key)
                team_id = actor.get("id") if actor.get("type") == "team" else astate.get("teamId")
                obj_rows.append((sid, gno, gid, team_id, astate.get("side"), "tower", tower_id, secs))
            elif etype == "player-killed-player":
                tstate = target.get("state") or {}
                pos = (tstate.get("game") or {}).get("position") or {}
                helpers = ((actor.get("stateDelta") or {}).get("game") or {}).get("killAssistsReceivedFromPlayer") or []
                kill_rows.append((gid, secs, actor.get("id"), astate.get("teamId"), target.get("id"),
                                  tstate.get("teamId"), pos.get("x"), pos.get("y"),
                                  ",".join(h.get("playerId", "") for h in helpers)))
                if gid and secs is not None:
                    kill_times.setdefault(gid, []).append(secs)
                    gone = dead.setdefault(gid, set())
                    for team, p in _players(g):
                        pp = p.get("position") or {}
                        snap_rows.append((gid, secs, target.get("id"), p.get("id"), team.get("id"),
                                          pp.get("x"), pp.get("y"), 0 if p.get("id") in gone else 1))
                    gone.add(target.get("id"))
                if gid not in first_blood_done:
                    first_blood_done.add(gid)
                    obj_rows.append((sid, gno, gid, astate.get("teamId"), astate.get("side"), "first_blood",
                                     astate.get("name", ""), secs))

    roles = {(gid, pid): role for gid, gs in samples.items() for pid, role in gs.infer().items()}
    extra = {"kill_snap": snap_rows, "abilities": ability_rows, "purchases": buy_rows, "positions": pos_rows}
    return draft_rows, obj_rows, durations, roles, kill_rows, player_rows, gold_rows, extra


def build():
    problems = check_data()
    if problems:
        print("Data problems:\n  " + "\n  ".join(problems))
        sys.exit(1)

    CACHE_DIR.mkdir(exist_ok=True)
    # Build into a separate file, so a running app keeps reading the old cache undisturbed.
    for old in CACHE_DIR.glob("*.building*.sqlite"):
        try:
            old.unlink()          # leftovers from an earlier, interrupted build
        except OSError:
            pass                  # still held by another process; it does no harm
    building = CACHE_DB.with_name(f"{CACHE_DB.stem}.building-{os.getpid()}.sqlite")
    con = sqlite3.connect(building)
    con.executescript(SCHEMA)

    series = read_series_index()
    con.executemany("INSERT INTO series VALUES (?,?,?,?,?)",
                    [(s["series_id"], s["event"], s["stage"], s["scheduled_start"], s["teams"]) for s in series])

    games = read_meta("games")
    game_ids = {(g["series_id"], int(g["game_number"])): g["game_id"] for g in games}
    game_rows = {}
    for g in games:
        blue, red = ("team1", "team2") if g["team1_side"] == "blue" else ("team2", "team1")
        game_rows[g["game_id"]] = [
            g["game_id"], g["series_id"], int(g["game_number"]), g["patch"], g["started_at"],
            g["winner_team_id"], g[f"{blue}_id"], g[f"{blue}_name"], g[f"{red}_id"], g[f"{red}_name"], None,
        ]

    roster_rows, slot = [], {}
    for r in read_meta("rosters"):
        if r["participation_status"] != "active":
            continue
        key = (r["game_id"], r["team_id"])
        idx = slot.get(key, 0)
        slot[key] = idx + 1
        roster_rows.append([r["game_id"], r["series_id"], int(r["game_number"]), r["team_id"], r["team_name"],
                            r["side"], r["player_id"], r["player_name"], None, r["character_name"]])

    con.executemany("INSERT INTO teams VALUES (?,?,?,?,?)",
                    [(t["team_id"], t["name"], int(t["series_count"] or 0), t["events"], t["last_seen"])
                     for t in read_meta("teams")])

    start = time.time()
    failed = []
    game_roles = {}
    for i, s in enumerate(series, 1):
        try:
            draft_rows, obj_rows, durations, roles, kill_rows, player_rows, gold_rows, extra = parse_feed(s, game_ids)
            game_roles.update(roles)
        except Exception as exc:  # a broken feed must not stop the whole build
            failed.append((s["series_id"], repr(exc)))
            continue
        con.executemany("INSERT INTO draft VALUES (?,?,?,?,?,?,?,?,?)", draft_rows)
        con.executemany("INSERT INTO objectives VALUES (?,?,?,?,?,?,?,?)", obj_rows)
        con.executemany("INSERT INTO kills VALUES (?,?,?,?,?,?,?,?,?)", kill_rows)
        con.executemany("INSERT INTO player_stats VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", player_rows)
        con.executemany("INSERT INTO gold_timeline VALUES (?,?,?,?)", gold_rows)
        con.executemany("INSERT INTO kill_snap VALUES (?,?,?,?,?,?,?,?)", extra["kill_snap"])
        con.executemany("INSERT INTO abilities VALUES (?,?,?,?,?)", extra["abilities"])
        con.executemany("INSERT INTO purchases VALUES (?,?,?,?,?)", extra["purchases"])
        con.executemany("INSERT INTO positions VALUES (?,?,?,?,?,?,?)", extra["positions"])
        for gid, dur in durations.items():
            if gid in game_rows:
                game_rows[gid][-1] = dur
        if i % 50 == 0 or i == len(series):
            print(f"  {i}/{len(series)} series read ({time.time() - start:.0f}s)")

    con.executemany("INSERT INTO games VALUES (?,?,?,?,?,?,?,?,?,?,?)", list(game_rows.values()))

    # Roles: each player's usual role, unless that would give two players the same role in one team.
    settled = settle_roles(game_roles)
    by_team_game = {}
    for row in roster_rows:
        by_team_game.setdefault((row[0], row[3]), []).append(row)
    unknown = 0
    for (gid, _), rows in by_team_game.items():
        chosen = [settled.get((gid, r[6])) for r in rows]
        if len(set(chosen)) != len(chosen) or None in chosen:
            chosen = [game_roles.get((gid, r[6])) for r in rows]
        for r, role in zip(rows, chosen):
            r[8] = role or "UNKNOWN"
            unknown += role is None
    con.executemany("INSERT INTO roster VALUES (?,?,?,?,?,?,?,?,?,?)", roster_rows)
    print(f"Roles inferred; {unknown} roster rows without a role.")
    con.commit()

    counts = {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
              for t in ("series", "games", "roster", "draft", "objectives", "teams",
                        "player_stats", "kills", "gold_timeline", "kill_snap", "abilities",
                        "purchases", "positions")}
    con.close()
    try:
        os.replace(building, CACHE_DB)
    except PermissionError:
        print(f"\nThe new cache is ready, but {CACHE_DB.name} is in use (is the app still running?).")
        print("Stop the app with Ctrl+C and run `python build_cache.py` again.")
        sys.exit(1)
    print("\nCache built:", CACHE_DB)
    for t, n in counts.items():
        print(f"  {t:<11} {n:>7} rows")
    if failed:
        print(f"\n{len(failed)} feeds could not be read:")
        for sid, err in failed[:10]:
            print(f"  {sid}: {err}")


if __name__ == "__main__":
    build()
