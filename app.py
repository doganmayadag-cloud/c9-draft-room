"""C9 Draft Room: Streamlit app.

Run with:  python -m streamlit run app.py

Two views:
  * Scout an opponent: objectives, players, teamfights and draft habits of another team.
  * Review my team: the same numbers for your own team, plus review points
    (deaths before enemy objectives, first deaths in fights, games lost after a gold lead).

The app shows numbers and the games behind them. It does not judge: whether a habit is
a plan or a problem is for the coach to decide.
"""

from __future__ import annotations

import altair as alt
import pandas as pd
import streamlit as st

import analytics as an
import matchplan as mp
import replay
import review as rv
from config import CACHE_DB, ROLES

st.set_page_config(page_title="C9 Draft Room", page_icon="◆", layout="wide")

ACCENT = "#00AEEF"
MUTED = "#8b93a3"
PHASE_COLORS = ["#7fd6f7", "#00AEEF", "#0a6c99"]

st.markdown(
    f"""
    <style>
      .block-container {{padding-top: 3.2rem; padding-bottom: 3rem; max-width: 1400px;}}
      section[data-testid="stSidebar"] {{border-right: 1px solid #1f2533;}}
      h1, h2, h3, h4, h5 {{letter-spacing: -0.01em;}}

      .brand {{font-weight: 800; font-size: 1.25rem; letter-spacing: .08em;}}
      .brand span {{color: {ACCENT};}}
      .tagline {{color: {MUTED}; font-size: .82rem; margin-top: -.2rem;}}

      .hero {{background: linear-gradient(135deg, #121a28 0%, #0f1520 60%, #0d2433 100%);
              border: 1px solid #1f2a3a; border-radius: 14px; padding: 1.2rem 1.4rem 1.1rem;
              margin-bottom: 1rem;}}
      .hero .kicker {{color: {ACCENT}; font-size: .75rem; font-weight: 700; letter-spacing: .12em;
                      text-transform: uppercase;}}
      .hero .name {{font-size: 2.1rem; font-weight: 800; margin: .1rem 0 .2rem;}}
      .hero .sub {{color: {MUTED}; font-size: .85rem;}}
      .chips {{margin-top: .7rem; display: flex; flex-wrap: wrap; gap: .4rem;}}
      .chip {{background: #182234; border: 1px solid #243149; border-radius: 999px;
              padding: .18rem .65rem; font-size: .8rem; white-space: nowrap;}}
      .chip b {{color: #fff;}}
      .chip .r {{color: {ACCENT}; font-weight: 700; margin-right: .3rem;}}

      .grid {{display: grid; grid-template-columns: repeat(auto-fill, minmax(190px, 1fr));
              gap: .7rem; margin: .3rem 0 1rem;}}
      .card {{background: #121825; border: 1px solid #1f2736; border-radius: 12px;
              padding: .75rem .9rem;}}
      .card .lbl {{color: {MUTED}; font-size: .76rem; text-transform: uppercase; letter-spacing: .05em;}}
      .card .val {{font-size: 1.65rem; font-weight: 700; margin: .1rem 0;}}
      .card .basis {{color: {MUTED}; font-size: .76rem;}}

      .fact {{background: #121825; border: 1px solid #1f2736; border-left: 3px solid {ACCENT};
              border-radius: 8px; padding: .55rem .8rem; margin-bottom: .45rem; font-size: .93rem;}}
      .section {{font-size: .78rem; color: {MUTED}; text-transform: uppercase; letter-spacing: .1em;
                 margin: 1.1rem 0 .4rem; font-weight: 700;}}

      .pcard {{background: #121825; border: 1px solid #1f2736; border-radius: 12px; padding: .8rem .9rem;
               height: 100%;}}
      .pcard .role {{color: {ACCENT}; font-size: .72rem; font-weight: 800; letter-spacing: .12em;}}
      .pcard .pname {{font-size: 1.15rem; font-weight: 700; margin: .05rem 0 .15rem;}}
      .pcard .champs {{color: {MUTED}; font-size: .78rem; min-height: 2.2em;}}
      .pcard table {{width: 100%; font-size: .82rem; margin-top: .4rem; border-collapse: collapse;}}
      .pcard td {{padding: .12rem 0; border: none;}}
      .pcard td.k {{color: {MUTED};}}
      .pcard td.v {{text-align: right; font-weight: 600; white-space: nowrap;}}
      .pcard td.k {{white-space: nowrap;}}

      table.pool {{width: 100%; border-collapse: collapse; font-size: .86rem;}}
      table.pool th {{color: {MUTED}; font-weight: 500; text-align: left;
                     border-bottom: 1px solid #2a3040; padding: .25rem .3rem;}}
      table.pool td {{border-bottom: 1px solid #1d2230; padding: .28rem .3rem;}}
      table.pool .num {{text-align: right; white-space: nowrap;}}
      div[data-baseweb="tab-list"] {{gap: .4rem;}}
      .plan {{background: #121825; border: 1px solid #1f2736; border-radius: 12px; padding: .85rem 1rem;
               margin-bottom: .6rem;}}
      .plan-top {{display: flex; justify-content: space-between; align-items: center; margin-bottom: .35rem;}}
      .plan .area {{color: {ACCENT}; font-size: .74rem; font-weight: 800; letter-spacing: .1em;
                     text-transform: uppercase;}}
      .plan .badge {{font-size: .72rem; border-radius: 999px; padding: .1rem .55rem; white-space: nowrap;}}
      .plan .finding {{font-size: .95rem; margin-bottom: .45rem;}}
      .plan .action {{font-size: .92rem; color: #cfd6e2; background: #0f1520; border-radius: 8px;
                      padding: .5rem .7rem;}}
      .plan .action span {{color: {ACCENT}; font-weight: 700; margin-right: .5rem;}}
    </style>
    """,
    unsafe_allow_html=True,
)


# --------------------------------------------------------------------------- #
# Data access (cached)
# --------------------------------------------------------------------------- #

@st.cache_resource
def get_conn():
    return an.connect()


@st.cache_data
def get_teams() -> pd.DataFrame:
    return an.team_options(get_conn())


@st.cache_data
def get_league() -> dict:
    return an.league_objectives(get_conn())


@st.cache_data
def get_games(team_id: str, last_n: int | None) -> pd.DataFrame:
    return an.team_games(get_conn(), team_id, last_n)


@st.cache_data
def get_fights(team_id: str, last_n: int | None):
    games = get_games(team_id, last_n)
    ids = games["game_id"].tolist()
    conn = get_conn()
    kills = rv._load(conn, "kills", ids)
    objs = rv._load(conn, "objectives", ids, "game_id, team_id, kind, game_seconds")
    return rv.find_fights(kills, objs, team_id)


@st.cache_data(show_spinner="Reading fights, positions and items…")
def get_team_data(team_id: str, name: str, last_n: int | None):
    td = mp.load_team(get_conn(), team_id, name, get_games(team_id, last_n))
    return td, mp.presence_rows(td)


@st.cache_data(persist="disk", show_spinner="Computing league averages for teamfight presence (first run only)…")
def get_league_presence() -> pd.DataFrame:
    return mp.league_presence(get_conn())


if not CACHE_DB.exists():
    st.error("The local cache was not found. Build it first:")
    st.code("python build_cache.py", language="bash")
    st.stop()


# --------------------------------------------------------------------------- #
# Small render helpers
# --------------------------------------------------------------------------- #

def fmt_pct(h: int, t: int) -> str:
    return f"{h / t:.0%}" if t else "–"


def card(label: str, value: str, basis: str = "") -> str:
    return (f"<div class='card'><div class='lbl'>{label}</div><div class='val'>{value}</div>"
            f"<div class='basis'>{basis}</div></div>")


def stat_card(s: an.Stat) -> str:
    basis = " · ".join(x for x in (s.basis(), s.league_text()) if x)
    return card(s.label, s.text(), basis)


def grid(cards: list[str]) -> None:
    st.markdown(f"<div class='grid'>{''.join(cards)}</div>", unsafe_allow_html=True)


def section(title: str) -> None:
    st.markdown(f"<div class='section'>{title}</div>", unsafe_allow_html=True)


def facts(lines: list[str], empty: str) -> None:
    if not lines:
        st.caption(empty)
    for line in lines:
        st.markdown(f"<div class='fact'>{line}</div>", unsafe_allow_html=True)


def bar(df: pd.DataFrame, x: str, y: str, order: list[str] | None = None, height: int = 220):
    chart = (
        alt.Chart(df)
        .mark_bar(color=ACCENT, cornerRadiusTopLeft=4, cornerRadiusTopRight=4)
        .encode(
            x=alt.X(f"{x}:N", sort=order or "-y", title=None, axis=alt.Axis(labelAngle=0)),
            y=alt.Y(f"{y}:Q", title=None),
            tooltip=[x, y],
        )
        .properties(height=height)
    )
    st.altair_chart(chart, use_container_width=True)


def death_map_chart(d: pd.DataFrame) -> None:
    if d.empty:
        st.caption("No deaths in these games.")
        return
    d = pd.DataFrame({"x": d["x"].astype(float), "y": d["y"].astype(float),
                      "minute": d["minute"].round(1).astype(float), "phase": d["phase"].astype(str)})
    xs = alt.X("x:Q", scale=alt.Scale(domain=[0, 14900], nice=False), axis=None)
    ys = alt.Y("y:Q", scale=alt.Scale(domain=[0, 14900], nice=False), axis=None)
    lanes = pd.DataFrame({"x": [0, 14900, 0, 14900], "y": [0, 14900, 14900, 0],
                          "line": ["mid", "mid", "river", "river"]})
    guide = alt.Chart(lanes).mark_line(color="#2a3346", strokeDash=[4, 4]).encode(
        x=xs, y=ys, detail="line:N")
    pts = alt.Chart(d).mark_circle(size=55, opacity=.85).encode(
        x=xs, y=ys,
        color=alt.Color("phase:N", scale=alt.Scale(domain=["0-15 min", "15-25 min", "25+ min"],
                                                   range=PHASE_COLORS),
                        legend=alt.Legend(orient="bottom", title=None)),
        tooltip=[alt.Tooltip("minute:Q", title="Minute"), alt.Tooltip("phase:N", title="Phase")],
    )
    st.altair_chart((guide + pts).properties(width=460, height=460))
    st.caption("Blue base bottom left, red base top right. Dashed lines: mid lane and river.")


def num(v, fmt: str = "{:.1f}") -> str:
    return "–" if v is None or pd.isna(v) else fmt.format(v)


def signed(v) -> str:
    return "–" if v is None or pd.isna(v) else f"{v:+,.0f}"


# --------------------------------------------------------------------------- #
# Sidebar
# --------------------------------------------------------------------------- #

teams = get_teams()
labels = {row.team_id: f"{row.name}  ·  {row.games} games" for row in teams.itertuples()}
ids = teams["team_id"].tolist()


def find(prefix: str, fallback: int = 0) -> int:
    hit = teams.index[teams["name"].str.startswith(prefix)]
    return int(hit[0]) if len(hit) else fallback


with st.sidebar:
    st.markdown("<div class='brand'>C9 <span>DRAFT ROOM</span></div>"
                "<div class='tagline'>Macro scouting for League of Legends coaches</div>",
                unsafe_allow_html=True)
    st.write("")
    mode = st.radio("View", ["Match plan", "Scout an opponent", "Review my team"],
                    label_visibility="collapsed")
    st.write("")
    if mode == "Match plan":
        team_id = st.selectbox("My team", ids, index=find("Cloud9"), format_func=lambda t: labels[t])
        opp_options = [i for i in ids if i != team_id]
        tl = ids[find("Team Liquid", 1)]
        opp_id = st.selectbox("Opponent", opp_options,
                              index=opp_options.index(tl) if tl in opp_options else 0,
                              format_func=lambda t: labels[t])
    elif mode == "Scout an opponent":
        team_id = st.selectbox("Opponent", ids, index=find("Team Liquid", 1),
                               format_func=lambda t: labels[t])
    else:
        team_id = st.selectbox("My team", ids, index=find("Cloud9"), format_func=lambda t: labels[t])
    total_games = int(teams.loc[teams["team_id"] == team_id, "games"].iloc[0])
    use_all = st.toggle("Use every game", value=False)
    last_n = None if use_all or total_games <= 5 else st.slider(
        "Most recent games", 5, min(total_games, 80), min(20, total_games),
        help="Applies to each team separately.")
    st.divider()
    st.caption("Official esports data by GRID · LCK, LEC, LTA, LCS · 2025–2026. "
               "League figures are averages over every team in the dataset.")


# --------------------------------------------------------------------------- #
# Fight replay section (used in several views)
# --------------------------------------------------------------------------- #

def fight_replay(tid: str, tname: str, n: int | None, only_vs: str | None = None, key: str = "") -> None:
    section("Replay a fight on the map")
    td, pres = get_team_data(tid, tname, n)
    meta = td.games.set_index("game_id")
    pool = [f for f in td.fights if only_vs is None or meta.loc[f.game_id, "opponent_id"] == only_vs]
    if not pool:
        pool = td.fights
        if only_vs:
            st.caption("No fights against this opponent in the sample; showing all fights.")
    if not pool:
        st.caption("No fights to replay.")
        return
    flagged = set()
    if not pres.empty:
        for r in pres[pres["status"] != "in"].itertuples():
            flagged.add((r.game_id, r.start))
    order = {"lost": 0, "even": 1, "won": 2}
    pool = sorted(pool, key=lambda f: (order[f.result], -int((f.game_id, f.start) in flagged),
                                       meta.loc[f.game_id, "date"]), reverse=False)

    def label(f):
        g = meta.loc[f.game_id]
        mark = " · late/absent player" if (f.game_id, f.start) in flagged else ""
        return (f"{f.result.upper()} {f.kills_for}–{f.kills_against} · {g['date']} vs {g['opponent']} · "
                f"{f.start // 60}:{f.start % 60:02d}{mark}")

    idx = st.selectbox("Fight", range(len(pool)), format_func=lambda i: label(pool[i]), key=f"replay_{key}{tid}")
    replay.show_replay(mp.replay_payload(get_conn(), td, pool[idx], pres, {}))
    st.caption("Lost fights and fights with a late or absent player are listed first. "
               "Yellow ring and dashed line: player who was not at the first kill. White ring: first death. "
               "Purple ring: died without using R.")


# --------------------------------------------------------------------------- #
# Match plan page
# --------------------------------------------------------------------------- #

def pct(v) -> str:
    return "–" if v is None or pd.isna(v) else f"{v:.0%}"


def match_plan_page(my_id: str, opp_id: str, n: int | None) -> None:
    conn = get_conn()
    my_name = teams.loc[teams["team_id"] == my_id, "name"].iloc[0]
    opp_name = teams.loc[teams["team_id"] == opp_id, "name"].iloc[0]
    me, my_pres = get_team_data(my_id, my_name, n)
    opp, opp_pres = get_team_data(opp_id, opp_name, n)
    if me.games.empty or opp.games.empty:
        st.warning("Not enough games for one of the teams.")
        return
    league_pres = get_league_presence()

    race = mp.objective_race(me, opp)
    my_contest, opp_contest = mp.contest_table(me), mp.contest_table(opp)
    my_role, opp_role = mp.presence_by_role(my_pres), mp.presence_by_role(opp_pres)
    my_ult = mp.ult_by_role(mp.ult_rows(me, my_pres))
    opp_ult = mp.ult_by_role(mp.ult_rows(opp, opp_pres))
    my_heal, opp_heal = mp.anti_heal(me), mp.anti_heal(opp)
    my_lead = mp.lead_followup(conn, me)
    my_fs, opp_fs = rv.fight_summary(me.fights, my_id), rv.fight_summary(opp.fights, opp_id)
    tips = mp.suggestions(me, opp, race, my_contest, opp_contest, my_role, opp_role, league_pres,
                          my_ult, my_heal, opp_heal, my_lead, my_fs, opp_fs)

    h2h = me.games[me.games["opponent_id"] == opp_id]
    mw = int(me.games["won"].sum())
    ow = int(opp.games["won"].sum())
    st.markdown(
        f"""
        <div class='hero'>
          <div class='kicker'>Match plan</div>
          <div class='name'>{my_name} <span style='color:{MUTED};font-weight:400'>vs</span> {opp_name}</div>
          <div class='sub'>Last {len(me.games)} games of each team · suggestions are ranked by how much data backs them</div>
          <div class='chips'>
            <span class='chip'>{my_name} <b>{mw}–{len(me.games) - mw}</b></span>
            <span class='chip'>{opp_name} <b>{ow}–{len(opp.games) - ow}</b></span>
            <span class='chip'>Head to head in sample <b>{int(h2h['won'].sum())}–{len(h2h) - int(h2h['won'].sum())}</b></span>
            <span class='chip'>Teamfights won: us <b>{my_fs['won'][0]}/{my_fs['fights']}</b> · them
              <b>{opp_fs['won'][0]}/{opp_fs['fights']}</b></span>
          </div>
        </div>
        """, unsafe_allow_html=True)

    t = st.tabs(["Game plan", "Objective race", "Teamfight presence", "Ultimates", "Items", "Fight replay"])
    with t[0]:
        if not tips:
            st.info("No clear gaps between the two teams in this sample. Try more games.")
        for s_ in tips:
            badge = {"strong": f"background:{ACCENT};color:#0b0f16",
                     "medium": f"border:1px solid {ACCENT};color:{ACCENT}",
                     "weak": f"border:1px solid #3a4357;color:{MUTED}"}[s_.strength]
            st.markdown(
                f"""<div class='plan'>
                  <div class='plan-top'><span class='area'>{s_.area}</span>
                    <span class='badge' style='{badge}'>{s_.strength} · {s_.n} samples</span></div>
                  <div class='finding'>{s_.finding}</div>
                  <div class='action'><span>Plan</span>{s_.action}</div>
                </div>""", unsafe_allow_html=True)

    with t[1]:
        section("Who takes what, and when")
        view = race.copy()
        view["Us: first"] = view["us_first"]
        view["Us: median time"] = view["us_time"].map(mp.mmss)
        view[f"Them: first"] = view["them_first"]
        view["Them: median time"] = view["them_time"].map(mp.mmss)
        st.dataframe(view[["objective", "Us: first", "Us: median time", "Them: first", "Them: median time"]]
                     .rename(columns={"objective": "Objective"}), hide_index=True, width="stretch")
        st.caption("First = games where the team took the first one of that objective. "
                   "Median time = when the team took its first one, in games where it got one.")
        section("Fights around objectives")
        c1, c2 = st.columns(2)
        for col, df, name in ((c1, my_contest, my_name), (c2, opp_contest, opp_name)):
            with col:
                st.markdown(f"**{name}**")
                if df.empty:
                    st.caption("No objective fights.")
                    continue
                d = df.copy()
                d["Fights won"] = d.apply(lambda r: f"{r.won}/{r.fights}", axis=1)
                d["Objective secured"] = d.apply(lambda r: f"{r.objective_taken}/{r.fights}", axis=1)
                d["Objective lost"] = d.apply(lambda r: f"{r.objective_lost}/{r.fights}", axis=1)
                st.dataframe(d[["kind", "Fights won", "Objective secured", "Objective lost"]]
                             .rename(columns={"kind": "Objective"}), hide_index=True, width="stretch")
        st.caption("A fight counts for an objective when that objective was taken from 20 s before to 90 s "
                   "after it, or when it started next to the pit.")

    with t[2]:
        section("Was each player at the first kill of the fight?")
        rows = []
        for role in ROLES:
            m = my_role[my_role["role"] == role] if not my_role.empty else my_role
            o = opp_role[opp_role["role"] == role] if not opp_role.empty else opp_role
            lg = league_pres.loc[role] if role in league_pres.index else None
            rows.append({
                "Role": role,
                "Us": m["player"].iloc[0] if len(m) else "–",
                "Us: late": pct(m["late"].iloc[0]) if len(m) else "–",
                "Us: absent": pct(m["absent"].iloc[0]) if len(m) else "–",
                "Them": o["player"].iloc[0] if len(o) else "–",
                "Them: late": pct(o["late"].iloc[0]) if len(o) else "–",
                "Them: absent": pct(o["absent"].iloc[0]) if len(o) else "–",
                "League: late": pct(lg.get("late")) if lg is not None else "–",
                "League: absent": pct(lg.get("absent")) if lg is not None else "–",
            })
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
        st.caption(f"In = within {int(mp.NEAR):,} units of the first kill. Late = further away at the first kill "
                   f"but within {int(mp.ARRIVED):,} units of the last kill. Absent = far away the whole fight. "
                   "Only players alive at the start count. Map is 14,900 units across.")

    with t[3]:
        section("Ultimate use in fights")
        c1, c2 = st.columns(2)
        for col, df, name in ((c1, my_ult, my_name), (c2, opp_ult, opp_name)):
            with col:
                st.markdown(f"**{name}**")
                if df.empty:
                    st.caption("No data.")
                    continue
                d = df.copy()
                d["R used in fight"] = d["used_rate"].map(pct)
                d["Died without R"] = d.apply(lambda r: f"{r.died_without_ult}/{r.deaths}", axis=1)
                st.dataframe(d[["role", "player", "fights", "R used in fight", "Died without R"]]
                             .rename(columns={"role": "Role", "player": "Player", "fights": "Fights"}),
                             hide_index=True, width="stretch")
        st.caption("Counts fights where the player was present. Champions whose R is a form swap "
                   "(Elise, Jayce, Nidalee, Udyr, Karma, Hwei) are left out. "
                   "Summoner spells (Flash, Heal…) are not in the GRID data.")

    with t[4]:
        section("Anti-heal against healing drafts")
        grid([
            card("Games vs 2+ healers", str(my_heal["heal_games"]), my_name),
            card("Anti-heal bought", f"{my_heal['bought']}/{my_heal['heal_games']}" if my_heal["heal_games"] else "–",
                 f"first at a median {my_heal['median_minute']:.0f} min" if my_heal["median_minute"] else my_name),
            card(f"{opp_name}: 2+ healers drafted", f"{opp_heal['own_heal_games']}/{opp_heal['games']}",
                 ", ".join(opp_heal["top_healers"]) or "–"),
            card(f"{opp_name}: anti-heal vs healers",
                 f"{opp_heal['bought']}/{opp_heal['heal_games']}" if opp_heal["heal_games"] else "–",
                 f"median {opp_heal['median_minute']:.0f} min" if opp_heal["median_minute"] else "their games"),
        ])
        st.caption("Healing champions: " + ", ".join(sorted(mp.HEALERS)) + ". Anti-heal items: "
                   + ", ".join(sorted(mp.ANTI_HEAL)) + ".")

    with t[5]:
        fight_replay(my_id, my_name, n, only_vs=opp_id, key="mp_")


if mode == "Match plan":
    match_plan_page(team_id, opp_id, last_n)
    st.stop()

# --------------------------------------------------------------------------- #
# Compute
# --------------------------------------------------------------------------- #

conn = get_conn()
team_name = teams.loc[teams["team_id"] == team_id, "name"].iloc[0]
games = get_games(team_id, last_n)
if games.empty:
    st.warning("No games for this team.")
    st.stop()

league = get_league()
over = an.overview(games)
obj, extras = an.objective_profile(conn, team_id, games, league)
pools = an.champion_pools(conn, team_id, games)
draft = an.draft_tendencies(conn, team_id, games)
lineup = an.current_lineup(conn, team_id, games)
fights = get_fights(team_id, last_n)
fsum = rv.fight_summary(fights, team_id)
names = rv.player_names(conn, games)
players = rv.player_table(conn, team_id, games, fights)
curves = rv.gold_curves(conn, team_id, games)
leads = rv.lead_report(curves, games)
lsum = rv.lead_summary(leads)


# --------------------------------------------------------------------------- #
# Hero
# --------------------------------------------------------------------------- #

wr = over["winrate"]
events = sorted(games["event"].dropna().unique())
kicker = "Scouting report" if mode == "Scout an opponent" else "Team review"
lineup_chips = "".join(f"<span class='chip'><span class='r'>{r}</span><b>{lineup[r]}</b></span>"
                       for r in ROLES if r in lineup)
st.markdown(
    f"""
    <div class='hero'>
      <div class='kicker'>{kicker}</div>
      <div class='name'>{team_name}</div>
      <div class='sub'>{len(games)} games · {games['date'].min()} → {games['date'].max()} ·
        {' · '.join(events[:3])}{' …' if len(events) > 3 else ''}</div>
      <div class='chips'>
        <span class='chip'>Record <b>{wr.hits}–{wr.total - wr.hits}</b> ({wr.text()})</span>
        <span class='chip'>Blue <b>{over['blue'].hits}/{over['blue'].total}</b></span>
        <span class='chip'>Red <b>{over['red'].hits}/{over['red'].total}</b></span>
        <span class='chip'>Teamfights won <b>{fsum['won'][0]}/{fsum['fights']}</b></span>
        {lineup_chips}
      </div>
    </div>
    """,
    unsafe_allow_html=True,
)


# --------------------------------------------------------------------------- #
# Shared tabs
# --------------------------------------------------------------------------- #

def tab_objectives() -> None:
    section("Early game")
    grid([stat_card(obj[k]) for k in ("first_blood", "first_drake", "first_drake_time", "first_herald",
                                       "grubs", "grub_share", "first_tower", "first_tower_time")])
    section("Mid and late game")
    grid([stat_card(obj[k]) for k in ("drakes", "first_baron", "first_baron_time", "atakhan")])
    left, right = st.columns(2)
    with left:
        section("First towers they took, by lane")
        lanes = extras["first_tower_lane"]
        if sum(lanes.values()):
            bar(pd.DataFrame({"lane": list(lanes), "towers": list(lanes.values())}), "lane", "towers",
                order=["top", "mid", "bot"])
        else:
            st.caption("No first towers in these games.")
    with right:
        section("Drakes they took, by type")
        dt = extras["drake_types"]
        if dt:
            bar(pd.DataFrame({"type": list(dt), "drakes": list(dt.values())}), "type", "drakes")
        else:
            st.caption("No drakes in these games.")


def player_cards() -> None:
    if players.empty:
        st.caption("No player data.")
        return
    main = players.sort_values("games", ascending=False).drop_duplicates("role")
    main = main.set_index("role").reindex([r for r in ROLES if r in set(main["role"])]).reset_index()
    cols = st.columns(len(main))
    for col, (_, p) in zip(cols, main.iterrows()):
        rows = [
            ("Games", f"{p['games']} · {p['win%']:.0%} W"),
            ("K/D/A", f"{p['k']:.1f}/{p['d']:.1f}/{p['a']:.1f}"),
            ("KDA", num(p["kda"])),
            ("Kill share", num(p["kp"], "{:.0%}")),
            ("CS / min", num(p["cs/min"])),
            ("Gold diff @10", signed(p["gd@10"])),
            ("Gold diff @15", signed(p["gd@15"])),
            ("Damage share", num(p["dmg%"], "{:.0%}")),
            ("Vision / min", num(p["vision/min"], "{:.2f}")),
        ]
        body = "".join(f"<tr><td class='k'>{k}</td><td class='v'>{v}</td></tr>" for k, v in rows)
        col.markdown(
            f"<div class='pcard'><div class='role'>{p['role']}</div><div class='pname'>{p['player']}</div>"
            f"<div class='champs'>{p['champions']}</div><table>{body}</table></div>",
            unsafe_allow_html=True,
        )
    st.caption("Per-game averages. Gold diff is against the lane opponent (same role) at 10 and 15 minutes. "
               "Kill share = (kills + assists) / team kills.")


def tab_players(review_cols: bool) -> None:
    player_cards()
    section("Champion pools")
    cols = st.columns(5)
    for col, role in zip(cols, ROLES):
        with col:
            p = pools[role]
            st.markdown(f"**{role}** <span style='color:{MUTED}'>· {len(p)} champions</span>",
                        unsafe_allow_html=True)
            if p.empty:
                st.caption("No data")
                continue
            rows = "".join(f"<tr><td>{r.champion}</td><td class='num'>{int(r.games)}</td>"
                           f"<td class='num'>{int(r.wins)}</td></tr>" for r in p.head(8).itertuples())
            st.markdown(f"<table class='pool'><tr><th>Champion</th><th class='num'>G</th>"
                        f"<th class='num'>W</th></tr>{rows}</table>", unsafe_allow_html=True)

    section("Where they die")
    options = {"": "Whole team"} | {r.player_id: f"{r.role} · {r.player}" for r in players.itertuples()}
    who = st.selectbox("Player", list(options), format_func=lambda k: options[k], key=f"dm_{review_cols}")
    left, right = st.columns([5, 4])
    with left:
        death_map_chart(rv.death_map(conn, team_id, games, who or None))
    with right:
        sel = players if not who else players[players["player_id"] == who]
        n = int(sel["games"].max()) if who else len(games)
        deaths_total = (sel["d"] * sel["games"]).sum()
        early = (sel["early deaths"] * sel["games"]).sum()
        solo = (sel["solo deaths"] * sel["games"]).sum()
        grid([
            card("Deaths", f"{deaths_total:.0f}", f"{deaths_total / n:.1f} per game · {n} games"),
            card("Before 15 min", f"{early:.0f}", f"{early / n:.2f} per game"),
            card("Solo deaths", f"{solo:.0f}", "no assisting enemy"),
            card("Enemy objective ≤60 s after", f"{int(sel['deaths → enemy obj'].sum())}",
                 "Drake, Herald, Baron, Atakhan, Elder"),
            card("First death in a teamfight", f"{int(sel['first death in fight'].sum())}",
                 f"of {fsum['fights']} fights"),
            card("Deaths in teamfights", f"{int(sel['fight deaths'].sum())}", f"{fsum['fights']} fights"),
        ])

    section("Deaths per player")
    cols = ["player", "role", "games", "d", "early deaths", "solo deaths",
            "deaths → enemy obj", "first death in fight", "fight deaths"]
    view = players[cols].rename(columns={
        "player": "Player", "role": "Role", "games": "Games", "d": "Deaths / game",
        "early deaths": "Before 15 min / game", "solo deaths": "Solo / game",
        "deaths → enemy obj": "Enemy objective ≤60 s after", "first death in fight": "First death in a fight",
        "fight deaths": "Deaths in fights"})
    st.dataframe(view, hide_index=True, width="stretch",
                 column_config={c: st.column_config.NumberColumn(format="%.2f")
                                for c in ("Deaths / game", "Before 15 min / game", "Solo / game")})


def tab_fights() -> None:
    n = fsum["fights"]
    if not n:
        st.caption("No teamfights found (a fight is 3+ deaths with less than 15 s between kills).")
        return
    w, l, e = fsum["won"][0], fsum["lost"][0], fsum["even"][0]
    df_, dt_ = fsum["died_first"]
    wd, td = fsum["won_when_died_first"]
    wo, to = fsum["won_when_opened"]
    cv, tw = fsum["converted"]
    ca, tl = fsum["conceded_after_loss"]
    grid([
        card("Teamfights", str(n), f"{w} won · {l} lost · {e} even"),
        card("Won", fmt_pct(w, n), f"{w}/{n} fights"),
        card("Lost the first player", fmt_pct(df_, dt_), f"{df_}/{dt_} fights"),
        card("Won after losing first player", fmt_pct(wd, td), f"{wd}/{td} fights"),
        card("Won after getting first kill", fmt_pct(wo, to), f"{wo}/{to} fights"),
        card("Objective within 90 s of a win", fmt_pct(cv, tw), f"{cv}/{tw} won fights"),
        card("Enemy objective within 90 s of a loss", fmt_pct(ca, tl), f"{ca}/{tl} lost fights"),
    ])
    left, right = st.columns(2)
    with left:
        section("Fights won, by game time")
        ph = pd.DataFrame([{"phase": k, "won": v[0], "fights": v[1]} for k, v in fsum["by_phase"].items()])
        ph["label"] = ph.apply(lambda r: f"{r.won}/{r.fights}", axis=1)
        st.dataframe(ph[["phase", "label"]].rename(columns={"phase": "Game time", "label": "Won / fights"}),
                     hide_index=True, width="stretch")
    with right:
        section("Fights won, by where the first kill happened")
        zn = pd.DataFrame([{"zone": k, "won": v[0], "fights": v[1]} for k, v in fsum["by_zone"].items()])
        if not zn.empty:
            zn["label"] = zn.apply(lambda r: f"{r.won}/{r.fights}", axis=1)
            st.dataframe(zn[["zone", "label"]].rename(columns={"zone": "Map area", "label": "Won / fights"}),
                         hide_index=True, width="stretch")

    section("Every fight")
    table = rv.fights_frame(fights, games, names, team_id)
    pick = st.segmented_control("Show", ["All", "Won", "Lost", "Even"], default="All",
                                key=f"fight_filter_{mode}")
    if pick and pick != "All":
        table = table[table["result"] == pick.lower()]
    st.dataframe(
        table.drop(columns=["game_id"]).rename(columns={
            "date": "Date", "opponent": "Opponent", "time": "Start", "phase": "Phase", "zone": "Area",
            "score": "Kills (us–them)", "result": "Result", "first death": "First death",
            "after (us)": "Our objective ≤90 s", "after (them)": "Their objective ≤90 s"}),
        hide_index=True, width="stretch", height=380)
    st.caption("A fight is 3 or more deaths with less than 15 seconds between kills. "
               "Area is where the first kill of the fight happened.")
    fight_replay(team_id, team_name, last_n)


def tab_draft() -> None:
    def table(df: pd.DataFrame, title: str, help_text: str) -> None:
        section(title)
        st.caption(help_text)
        if df.empty:
            st.caption("No data")
            return
        st.dataframe(df.head(10), hide_index=True, width="stretch", column_config={
            "champion": "Champion",
            "count": st.column_config.NumberColumn("Games", width="small"),
            "share": st.column_config.ProgressColumn("Share of games", format="percent",
                                                     min_value=0.0, max_value=1.0)})

    c = st.columns(3)
    with c[0]:
        table(draft["bans_by"], "Their bans", "Champions they ban most.")
    with c[1]:
        table(draft["bans_against"], "Banned against them", "What opponents ban when facing them.")
    with c[2]:
        table(draft["first_picks"], "Their first pick", "The first champion they lock in.")


def tab_games() -> None:
    view = games[["date", "event", "side", "opponent", "won", "duration_min", "patch"]].copy()
    view["won"] = view["won"].map({True: "Win", False: "Loss"})
    view["duration_min"] = view["duration_min"].round(1)
    st.dataframe(view, hide_index=True, width="stretch", column_config={
        "date": "Date", "event": "Event", "side": "Side", "opponent": "Opponent",
        "won": "Result", "duration_min": "Minutes", "patch": "Patch"})


def tab_gold() -> None:
    if leads.empty:
        st.caption("No gold data.")
        return
    a15, n15 = lsum["ahead_at_15"]
    w15, t15 = lsum["won_when_ahead_at_15"]
    la, ta = lsum["lost_after_lead"]
    wb, tb = lsum["won_from_behind"]
    grid([
        card("Average gold diff @15", signed(lsum["avg_gd15"]), f"{n15} games"),
        card("Ahead at 15 min", fmt_pct(a15, n15), f"{a15}/{n15} games"),
        card("Won when ahead at 15", fmt_pct(w15, t15), f"{w15}/{t15} games"),
        card(f"Lost after leading by {rv.LEAD_GOLD:,}+", fmt_pct(la, ta), f"{la}/{ta} games with that lead"),
        card(f"Won after trailing by {rv.LEAD_GOLD:,}+", fmt_pct(wb, tb), f"{wb}/{tb} games with that deficit"),
    ])
    section("Gold difference over time")
    opts = {r.game_id: f"{r.date} · vs {r.opponent} · {r.result} · lead {r['max lead']:+,.0f} / "
                       f"{r['max deficit']:+,.0f}" for _, r in leads.iterrows()}
    gid = st.selectbox("Game", list(opts), format_func=lambda k: opts[k])
    c = curves[curves["game_id"] == gid]
    zero = alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(color="#3a4357").encode(y="y:Q")
    area = alt.Chart(c).mark_area(color=ACCENT, opacity=.25, line={"color": ACCENT}).encode(
        x=alt.X("minute:Q", title="Minute"), y=alt.Y("diff:Q", title="Gold difference (us − them)"),
        tooltip=["minute", alt.Tooltip("diff:Q", format="+,")])
    marks = []
    for f in fights:
        if f.game_id == gid:
            marks.append({"minute": f.start / 60, "label": f"{f.kills_for}–{f.kills_against}"})
    layers = zero + area
    if marks:
        m = pd.DataFrame(marks)
        layers += alt.Chart(m).mark_rule(color=MUTED, strokeDash=[3, 3]).encode(x="minute:Q")
        layers += alt.Chart(m).mark_text(color="#c9d1df", fontSize=10, dx=14).encode(
            x="minute:Q", y=alt.value(12), text="label:N")
    st.altair_chart(layers.properties(height=320), use_container_width=True)
    st.caption("Dotted lines mark teamfights with their kill score (us–them).")
    section("All games")
    st.dataframe(leads.drop(columns=["game_id"]), hide_index=True, width="stretch", column_config={
        "date": "Date", "opponent": "Opponent", "side": "Side", "result": "Result", "minutes": "Minutes",
        "gd@10": st.column_config.NumberColumn("Gold diff @10", format="%+d"),
        "gd@15": st.column_config.NumberColumn("Gold diff @15", format="%+d"),
        "max lead": st.column_config.NumberColumn("Biggest lead", format="%+d"),
        "max deficit": st.column_config.NumberColumn("Biggest deficit", format="%+d"),
    })


def review_points() -> list[str]:
    """Plain facts for a team review. Counts only, no verdicts."""
    out = []
    if fsum["fights"]:
        df_, dt_ = fsum["died_first"]
        wd, td = fsum["won_when_died_first"]
        out.append(f"Lost the first player in {df_}/{dt_} teamfights; won {wd} of those {td}.")
        ca, tl = fsum["conceded_after_loss"]
        if tl:
            out.append(f"Enemy took an objective within 90 s after {ca}/{tl} lost fights.")
        cv, tw = fsum["converted"]
        if tw:
            out.append(f"Took an objective within 90 s after {cv}/{tw} won fights.")
    if lsum:
        la, ta = lsum["lost_after_lead"]
        if ta:
            out.append(f"Lost {la}/{ta} games after leading by {rv.LEAD_GOLD:,}+ gold.")
    if not players.empty:
        main = players[players["games"] >= max(3, len(games) // 4)]
        for col, text in (("first death in fight", "Most first deaths in teamfights"),
                          ("deaths → enemy obj", "Most deaths followed by an enemy objective within 60 s")):
            if not main.empty and main[col].max() > 0:
                r = main.loc[main[col].idxmax()]
                out.append(f"{text}: {r['player']} ({r['role']}), {int(r[col])} in {int(r['games'])} games.")
        if not main.empty and main["early deaths"].max() > 0:
            r = main.loc[main["early deaths"].idxmax()]
            out.append(f"Most deaths before 15 min: {r['player']} ({r['role']}), "
                       f"{r['early deaths']:.2f} per game.")
        if not main.empty and main["gd@15"].notna().any():
            r = main.loc[main["gd@15"].idxmin()]
            out.append(f"Lowest gold diff @15 vs lane opponent: {r['player']} ({r['role']}), "
                       f"{r['gd@15']:+,.0f} on average.")
    return out


# --------------------------------------------------------------------------- #
# Pages
# --------------------------------------------------------------------------- #

if mode == "Scout an opponent":
    t = st.tabs(["Overview", "Objectives", "Players", "Teamfights", "Draft", "Games"])
    with t[0]:
        section("What stands out against the league average")
        facts(an.takeaways(team_name, over, obj, extras, pools, draft, lineup),
              "Nothing far from the league average in this sample. Try more games.")
        section("Key numbers")
        grid([stat_card(over[k]) for k in ("winrate", "blue", "red", "win_len", "loss_len")]
             + [stat_card(obj[k]) for k in ("first_drake", "first_tower", "grubs")])
    with t[1]:
        tab_objectives()
    with t[2]:
        tab_players(review_cols=False)
    with t[3]:
        tab_fights()
    with t[4]:
        tab_draft()
    with t[5]:
        tab_games()
else:
    t = st.tabs(["Review points", "Players", "Teamfights", "Gold and leads", "Objectives", "Games"])
    with t[0]:
        section("Review points")
        facts(review_points(), "Not enough games for review points.")
        section("Key numbers")
        grid([stat_card(over[k]) for k in ("winrate", "blue", "red", "win_len", "loss_len")])
    with t[1]:
        tab_players(review_cols=True)
    with t[2]:
        tab_fights()
    with t[3]:
        tab_gold()
    with t[4]:
        tab_objectives()
    with t[5]:
        tab_games()
