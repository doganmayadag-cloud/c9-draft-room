"""Player and teamfight review on top of the local cache.

Used both for scouting an opponent and for reviewing your own team.
Everything here is descriptive: numbers and the games they come from, no verdicts.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field

import pandas as pd

from config import ROLES
from roles import zone

FIGHT_GAP_S = 15          # kills closer than this belong to the same fight
FIGHT_MIN_DEATHS = 3      # a fight needs at least this many deaths in total
FOLLOW_UP_S = 90          # objective window after a fight
DEATH_FOLLOW_UP_S = 60    # objective window after a single death
EARLY_S = 15 * 60
BIG_OBJECTIVES = ("drake", "baron", "herald", "atakhan", "elder")
LEAD_GOLD = 2500          # gold lead that counts as "ahead"

OBJECTIVE_NAMES = {
    "drake": "Drake", "baron": "Baron", "herald": "Herald", "atakhan": "Atakhan",
    "elder": "Elder", "tower": "Tower", "voidgrub": "Void grubs",
}


def _marks(ids: list[str]) -> str:
    return ",".join("?" * len(ids))


def _load(conn: sqlite3.Connection, table: str, ids: list[str], cols: str = "*", order: str = "") -> pd.DataFrame:
    if not ids:
        return pd.DataFrame()
    sql = f"SELECT {cols} FROM {table} WHERE game_id IN ({_marks(ids)}) {order}"
    return pd.read_sql_query(sql, conn, params=ids)


# --------------------------------------------------------------------------- #
# Teamfights
# --------------------------------------------------------------------------- #

@dataclass
class Fight:
    game_id: str
    start: int
    end: int
    kills_for: int
    kills_against: int
    first_death_team: str
    first_victim: str
    first_kill_team: str
    zone: str
    follow_up_for: list[str] = field(default_factory=list)
    follow_up_against: list[str] = field(default_factory=list)
    our_victims: list[str] = field(default_factory=list)
    x: float | None = None
    y: float | None = None
    kills: list[tuple] = field(default_factory=list)  # (seconds, killer, killer_team, victim, victim_team, x, y)

    @property
    def result(self) -> str:
        if self.kills_for > self.kills_against:
            return "won"
        if self.kills_for < self.kills_against:
            return "lost"
        return "even"

    @property
    def phase(self) -> str:
        m = self.start / 60
        return "0-15 min" if m < 15 else "15-25 min" if m < 25 else "25+ min"


def find_fights(kills: pd.DataFrame, objectives: pd.DataFrame, team_id: str) -> list[Fight]:
    """Group kills into fights and attach what each side took right after."""
    fights: list[Fight] = []
    if kills.empty:
        return fights
    obj_by_game = {gid: g for gid, g in objectives.groupby("game_id")} if not objectives.empty else {}
    for gid, g in kills.sort_values(["game_id", "game_seconds"]).groupby("game_id"):
        rows = list(g.itertuples(index=False))
        groups, cur = [], [rows[0]]
        for r in rows[1:]:
            if r.game_seconds - cur[-1].game_seconds <= FIGHT_GAP_S:
                cur.append(r)
            else:
                groups.append(cur)
                cur = [r]
        groups.append(cur)
        for grp in groups:
            if len(grp) < FIGHT_MIN_DEATHS:
                continue
            first = grp[0]
            f = Fight(
                game_id=gid,
                start=int(first.game_seconds),
                end=int(grp[-1].game_seconds),
                kills_for=sum(1 for r in grp if r.killer_team == team_id),
                kills_against=sum(1 for r in grp if r.victim_team == team_id),
                first_death_team=first.victim_team,
                first_victim=first.victim_id,
                first_kill_team=first.killer_team,
                zone=zone(first.x, first.y) if pd.notna(first.x) else "unknown",
                our_victims=[r.victim_id for r in grp if r.victim_team == team_id],
                x=first.x, y=first.y,
                kills=[(int(r.game_seconds), r.killer_id, r.killer_team, r.victim_id, r.victim_team, r.x, r.y)
                       for r in grp],
            )
            og = obj_by_game.get(gid)
            if og is not None:
                after = og[(og["game_seconds"] > f.end) & (og["game_seconds"] <= f.end + FOLLOW_UP_S)
                           & og["kind"].isin(OBJECTIVE_NAMES)]
                for o in after.itertuples(index=False):
                    target = f.follow_up_for if o.team_id == team_id else f.follow_up_against
                    name = OBJECTIVE_NAMES[o.kind]
                    if name not in target:
                        target.append(name)
            fights.append(f)
    return fights


def fights_frame(fights: list[Fight], games: pd.DataFrame, names: dict[str, str], team_id: str) -> pd.DataFrame:
    if not fights:
        return pd.DataFrame()
    meta = games.set_index("game_id")
    rows = []
    for f in fights:
        g = meta.loc[f.game_id]
        rows.append({
            "game_id": f.game_id,
            "date": g["date"],
            "opponent": g["opponent"],
            "time": f"{f.start // 60}:{f.start % 60:02d}",
            "phase": f.phase,
            "zone": f.zone,
            "score": f"{f.kills_for}–{f.kills_against}",
            "result": f.result,
            "first death": names.get(f.first_victim, "?") if f.first_death_team == team_id else "enemy",
            "after (us)": ", ".join(f.follow_up_for) or "–",
            "after (them)": ", ".join(f.follow_up_against) or "–",
        })
    return pd.DataFrame(rows).sort_values(["date", "time"], ascending=[False, True],
                                         key=lambda c: c if c.name == "date" else c.str.zfill(5))


def fight_summary(fights: list[Fight], team_id: str) -> dict:
    """Counts for the teamfight overview. Every value is (hits, total)."""
    def count(pred, pool):
        pool = list(pool)
        return sum(1 for f in pool if pred(f)), len(pool)

    won = [f for f in fights if f.result == "won"]
    lost = [f for f in fights if f.result == "lost"]
    we_died_first = [f for f in fights if f.first_death_team == team_id]
    we_opened = [f for f in fights if f.first_kill_team == team_id]
    out = {
        "fights": len(fights),
        "won": count(lambda f: f.result == "won", fights),
        "lost": count(lambda f: f.result == "lost", fights),
        "even": count(lambda f: f.result == "even", fights),
        "died_first": count(lambda f: f.first_death_team == team_id, fights),
        "won_when_died_first": count(lambda f: f.result == "won", we_died_first),
        "won_when_opened": count(lambda f: f.result == "won", we_opened),
        "converted": count(lambda f: bool(f.follow_up_for), won),
        "conceded_after_loss": count(lambda f: bool(f.follow_up_against), lost),
        "by_phase": {},
        "by_zone": {},
    }
    for phase in ("0-15 min", "15-25 min", "25+ min"):
        pool = [f for f in fights if f.phase == phase]
        out["by_phase"][phase] = count(lambda f: f.result == "won", pool)
    for z in ("top", "mid", "bot", "jungle", "base"):
        pool = [f for f in fights if f.zone == z]
        if pool:
            out["by_zone"][z] = count(lambda f: f.result == "won", pool)
    return out


# --------------------------------------------------------------------------- #
# Players
# --------------------------------------------------------------------------- #

def player_table(conn: sqlite3.Connection, team_id: str, games: pd.DataFrame,
                 fights: list[Fight] | None = None) -> pd.DataFrame:
    """One row per player (usual role order) with per-game averages and review counts."""
    ids = games["game_id"].tolist()
    if not ids:
        return pd.DataFrame()
    roster = _load(conn, "roster", ids, "game_id, team_id, player_id, player_name, role, champion")
    stats = _load(conn, "player_stats", ids)
    kills = _load(conn, "kills", ids)
    objs = _load(conn, "objectives", ids, "game_id, team_id, kind, game_seconds")

    df = roster.merge(stats.drop(columns=["team_id"]), on=["game_id", "player_id"], how="left")
    df = df.merge(games[["game_id", "duration_s", "won"]], on="game_id")
    df["minutes"] = df["duration_s"] / 60

    # Lane opponent: same role on the other team in the same game.
    opp = df[["game_id", "team_id", "role", "gold10", "gold15", "cs"]].rename(
        columns={"team_id": "opp_team", "gold10": "o_gold10", "gold15": "o_gold15", "cs": "o_cs"})
    mine = df[df["team_id"] == team_id].copy()
    mine = mine.merge(opp, on=["game_id", "role"], how="left")
    mine = mine[mine["opp_team"] != team_id]
    mine["gd10"] = mine["gold10"] - mine["o_gold10"]
    mine["gd15"] = mine["gold15"] - mine["o_gold15"]

    team_kills = kills[kills["killer_team"] == team_id].groupby("game_id").size()
    mine["team_kills"] = mine["game_id"].map(team_kills).fillna(0)

    deaths = kills[kills["victim_team"] == team_id]
    early = deaths[deaths["game_seconds"] < EARLY_S].groupby("victim_id").size()
    solo = deaths[deaths["assists"].fillna("") == ""].groupby("victim_id").size()

    # Deaths followed by an enemy objective within DEATH_FOLLOW_UP_S.
    enemy_obj = objs[(objs["team_id"] != team_id) & objs["kind"].isin(BIG_OBJECTIVES)]
    eo_by_game = {gid: g["game_seconds"].tolist() for gid, g in enemy_obj.groupby("game_id")}
    costly = {}
    for d in deaths.itertuples(index=False):
        times = eo_by_game.get(d.game_id, [])
        if any(d.game_seconds < t <= d.game_seconds + DEATH_FOLLOW_UP_S for t in times):
            costly[d.victim_id] = costly.get(d.victim_id, 0) + 1

    first_deaths, fight_deaths = {}, {}
    for f in fights or []:
        if f.first_death_team == team_id:
            first_deaths[f.first_victim] = first_deaths.get(f.first_victim, 0) + 1
        for v in f.our_victims:
            fight_deaths[v] = fight_deaths.get(v, 0) + 1

    rows = []
    for (pid, name), g in mine.groupby(["player_id", "player_name"]):
        n = len(g)
        mins = g["minutes"].sum()
        k, d, a = g["kills"].sum(), g["deaths"].sum(), g["assists"].sum()
        champs = g["champion"].value_counts()
        rows.append({
            "player_id": pid,
            "player": str(name).strip(),
            "role": g["role"].mode().iloc[0],
            "games": n,
            "win%": g["won"].mean(),
            "champions": ", ".join(f"{c} {v}" for c, v in champs.head(3).items()),
            "k": k / n, "d": d / n, "a": a / n,
            "kda": (k + a) / max(d, 1),
            "kp": (k + a) / g["team_kills"].sum() if g["team_kills"].sum() else None,
            "cs/min": g["cs"].sum() / mins if mins else None,
            "gd@10": g["gd10"].mean(),
            "gd@15": g["gd15"].mean(),
            "dmg%": g["damage_share"].mean() / 100,
            "vision/min": g["vision"].sum() / mins if mins else None,
            "early deaths": early.get(pid, 0) / n,
            "solo deaths": solo.get(pid, 0) / n,
            "deaths → enemy obj": costly.get(pid, 0),
            "first death in fight": first_deaths.get(pid, 0),
            "fight deaths": fight_deaths.get(pid, 0),
        })
    out = pd.DataFrame(rows)
    if out.empty:
        return out
    order = {r: i for i, r in enumerate(ROLES)}
    out["_o"] = out["role"].map(order).fillna(9)
    out = out.sort_values(["_o", "games"], ascending=[True, False]).drop(columns="_o")
    return out.reset_index(drop=True)


def player_names(conn: sqlite3.Connection, games: pd.DataFrame) -> dict[str, str]:
    ids = games["game_id"].tolist()
    r = _load(conn, "roster", ids, "DISTINCT player_id, player_name")
    return {p: str(n).strip() for p, n in zip(r["player_id"], r["player_name"])} if not r.empty else {}


def death_map(conn: sqlite3.Connection, team_id: str, games: pd.DataFrame,
              player_id: str | None = None) -> pd.DataFrame:
    """Where the team's players died: x, y, minute, phase, player."""
    kills = _load(conn, "kills", games["game_id"].tolist())
    if kills.empty:
        return kills
    d = kills[kills["victim_team"] == team_id].copy()
    if player_id:
        d = d[d["victim_id"] == player_id]
    d["minute"] = d["game_seconds"] / 60
    d["phase"] = pd.cut(d["minute"], [-1, 15, 25, 999], labels=["0-15 min", "15-25 min", "25+ min"]).astype(str)
    return d[["x", "y", "minute", "phase", "victim_id"]].dropna(subset=["x", "y"])


# --------------------------------------------------------------------------- #
# Gold leads
# --------------------------------------------------------------------------- #

def gold_curves(conn: sqlite3.Connection, team_id: str, games: pd.DataFrame) -> pd.DataFrame:
    """Gold difference (team minus opponent) per minute, per game."""
    gl = _load(conn, "gold_timeline", games["game_id"].tolist())
    if gl.empty:
        return gl
    mine = gl[gl["team_id"] == team_id][["game_id", "minute", "gold"]]
    theirs = gl[gl["team_id"] != team_id][["game_id", "minute", "gold"]]
    m = mine.merge(theirs, on=["game_id", "minute"], suffixes=("", "_opp"))
    m["diff"] = m["gold"] - m["gold_opp"]
    return m[["game_id", "minute", "diff"]].sort_values(["game_id", "minute"])


def lead_report(curves: pd.DataFrame, games: pd.DataFrame) -> pd.DataFrame:
    """Per game: gold diff at 10/15, biggest lead and deficit, result."""
    if curves.empty:
        return pd.DataFrame()
    rows = []
    meta = games.set_index("game_id")
    for gid, c in curves.groupby("game_id"):
        if gid not in meta.index:
            continue
        g = meta.loc[gid]
        at = dict(zip(c["minute"], c["diff"]))
        rows.append({
            "game_id": gid, "date": g["date"], "opponent": g["opponent"], "side": g["side"],
            "result": "Win" if g["won"] else "Loss",
            "gd@10": at.get(10), "gd@15": at.get(15),
            "max lead": max(0, c["diff"].max()), "max deficit": min(0, c["diff"].min()),
            "minutes": round(g["duration_min"], 1) if pd.notna(g["duration_min"]) else None,
        })
    return pd.DataFrame(rows).sort_values("date", ascending=False).reset_index(drop=True)


def lead_summary(report: pd.DataFrame) -> dict:
    if report.empty:
        return {}
    ahead = report[report["max lead"] >= LEAD_GOLD]
    behind = report[report["max deficit"] <= -LEAD_GOLD]
    ahead15 = report[report["gd@15"].fillna(0) > 0]
    return {
        "ahead_at_15": (len(ahead15), len(report)),
        "won_when_ahead_at_15": (int((ahead15["result"] == "Win").sum()), len(ahead15)),
        "lost_after_lead": (int((ahead["result"] == "Loss").sum()), len(ahead)),
        "won_from_behind": (int((behind["result"] == "Win").sum()), len(behind)),
        "avg_gd15": report["gd@15"].mean(),
    }
