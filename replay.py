"""Animated teamfight replay on a schematic map.

Draws our players and theirs moving through the fight, with the review markers on top:
players who were late or absent at the first kill, the first death, deaths without the
ultimate, and objectives taken right after the fight.

The map is a plain schematic (lanes, river, pits, bases), not game art.
"""

from __future__ import annotations

import json

import streamlit.components.v1 as components

HTML = r"""
<div id="wrap">
  <div id="left">
    <svg id="map" viewBox="0 0 600 600"></svg>
    <div id="controls">
      <button id="play">▶ Play</button>
      <input id="seek" type="range" min="0" max="1000" value="0">
      <span id="clock">0:00</span>
      <select id="speed"><option value="1">1×</option><option value="2" selected>2×</option>
        <option value="4">4×</option></select>
    </div>
  </div>
  <div id="right">
    <div id="title"></div>
    <div id="legend">
      <span><i class="dot us"></i>Us</span><span><i class="dot them"></i>Them</span>
      <span><i class="ring late"></i>Late / absent at first kill</span>
      <span><i class="ring first"></i>First death</span>
      <span><i class="ring noult"></i>Died without R</span>
    </div>
    <div id="log"></div>
  </div>
</div>
<style>
  body {margin:0; background:transparent; color:#e6e9ef; font-family: "Source Sans Pro", system-ui, sans-serif;}
  #wrap {display:flex; flex-wrap:wrap; gap:16px; align-items:flex-start;}
  #left {flex: 0 0 600px;}
  #right {flex: 1; min-width: 280px; font-size: 13px;}
  #map {width:600px; height:600px; background:#0f1520; border:1px solid #1f2736; border-radius:12px;}
  #controls {display:flex; align-items:center; gap:10px; margin-top:8px;}
  #controls button, #controls select {background:#182234; color:#e6e9ef; border:1px solid #2a3650;
     border-radius:8px; padding:5px 12px; font-size:13px; cursor:pointer;}
  #seek {flex:1; accent-color:#00AEEF;}
  #clock {font-variant-numeric: tabular-nums; min-width:44px; color:#8b93a3;}
  #title {font-size:15px; font-weight:700; margin-bottom:6px;}
  #legend {display:flex; flex-wrap:wrap; gap:8px 14px; color:#8b93a3; margin-bottom:10px;}
  #legend span {display:flex; align-items:center; gap:6px;}
  .dot {width:10px; height:10px; border-radius:50%; display:inline-block;}
  .dot.us {background:#00AEEF;} .dot.them {background:#e8735c;}
  .ring {width:10px; height:10px; border-radius:50%; display:inline-block; border:2px solid;}
  .ring.late {border-color:#f5c542;} .ring.first {border-color:#ffffff;} .ring.noult {border-color:#c58cf2;}
  #log {max-height:470px; overflow-y:auto; border-top:1px solid #1f2736;}
  .ev {padding:6px 2px; border-bottom:1px solid #1a2130; color:#5d6577; transition: color .2s;}
  .ev.on {color:#e6e9ef;}
  .ev b {color:#8b93a3; font-variant-numeric: tabular-nums; margin-right:6px;}
  .ev.flag {border-left: 3px solid #f5c542; padding-left:8px;}
  .ev.obj.them {border-left: 3px solid #e8735c; padding-left:8px;}
  .ev.obj.us {border-left: 3px solid #00AEEF; padding-left:8px;}
</style>
<script>
const D = __DATA__;
const W = 600, M = 14900;
const sx = x => x / M * W, sy = y => W - y / M * W;
const svg = document.getElementById('map');
const NS = 'http://www.w3.org/2000/svg';
function el(tag, attrs, parent) {
  const e = document.createElementNS(NS, tag);
  for (const k in attrs) e.setAttribute(k, attrs[k]);
  (parent || svg).appendChild(e); return e;
}
function mmss(t) { t = Math.max(0, Math.round(t)); return Math.floor(t/60) + ':' + String(t%60).padStart(2,'0'); }

// ---- schematic map ----
const lane = {stroke:'#1c2636', 'stroke-width':22, fill:'none', 'stroke-linecap':'round', 'stroke-linejoin':'round'};
el('path', Object.assign({d:`M ${sx(1000)} ${sy(1500)} L ${sx(1000)} ${sy(13900)} L ${sx(13400)} ${sy(13900)}`}, lane));
el('path', Object.assign({d:`M ${sx(1500)} ${sy(1000)} L ${sx(13900)} ${sy(1000)} L ${sx(13900)} ${sy(13400)}`}, lane));
el('path', Object.assign({d:`M ${sx(1800)} ${sy(1800)} L ${sx(13100)} ${sy(13100)}`}, lane));
el('path', {d:`M ${sx(2600)} ${sy(12300)} Q ${sx(7450)} ${sy(7450)} ${sx(12300)} ${sy(2600)}`, stroke:'#14324a',
  'stroke-width':26, fill:'none', 'stroke-linecap':'round', opacity:.8});
el('rect', {x:sx(0)+4, y:sy(3600), width:sx(3600)-4, height:sx(3600)-4, rx:18, fill:'#0f2a3d', stroke:'#1b4663'});
el('rect', {x:sx(11300), y:4, width:sx(3600)-4, height:sx(3600)-4, rx:18, fill:'#3a1d1d', stroke:'#5e2d2d'});
el('circle', {cx:sx(9866), cy:sy(4414), r:22, fill:'none', stroke:'#2d3b52', 'stroke-dasharray':'4 4'});
el('circle', {cx:sx(5007), cy:sy(10471), r:22, fill:'none', stroke:'#2d3b52', 'stroke-dasharray':'4 4'});
const lbl = {fill:'#4d5a70', 'font-size':11, 'text-anchor':'middle'};
el('text', Object.assign({x:sx(9866), y:sy(4414)+38}, lbl)).textContent = 'Drake';
el('text', Object.assign({x:sx(5007), y:sy(10471)-30}, lbl)).textContent = 'Baron / Herald';

// ---- layers ----
const gLines = el('g', {}), gKills = el('g', {}), gPlayers = el('g', {}), gLabels = el('g', {});
const players = {};
for (const p of D.players) {
  const g = el('g', {}, gPlayers);
  const ring = el('circle', {r:13, fill:'none', 'stroke-width':2.5, stroke:'transparent'}, g);
  const c = el('circle', {r:8.5, fill: p.us ? '#00AEEF' : '#e8735c', stroke:'#0b0f16', 'stroke-width':1.5}, g);
  const t = el('text', {'font-size':9.5, 'font-weight':700, fill:'#e6e9ef', 'text-anchor':'middle', dy:-13}, g);
  t.textContent = p.role;
  const line = el('line', {stroke:'#f5c542', 'stroke-width':1.5, 'stroke-dasharray':'5 4', opacity:0}, gLines);
  const tag = el('text', {'font-size':10.5, fill:'#f5c542', opacity:0}, gLabels);
  players[p.id] = Object.assign({}, p, {g, c, ring, t, line, tag});
}

// ---- events for the side log ----
const nameOf = id => (players[id] ? players[id].name + ' (' + players[id].role + ')' : id);
const events = [];
for (const k of D.kills) events.push({t:k.t, cls:'kill', html:`<b>${mmss(k.t)}</b>${nameOf(k.killer)} killed ${nameOf(k.victim)}`});
for (const o of D.objectives) events.push({t:o.t, cls:'obj ' + (o.us ? 'us' : 'them'),
  html:`<b>${mmss(o.t)}</b>${o.us ? 'We took' : 'They took'} ${o.kind}`});
const firstT = D.kills.length ? D.kills[0].t : D.start;
for (const id in D.flags) {
  const f = D.flags[id];
  if (f.status !== 'in' && players[id]) events.push({t:firstT, cls:'flag',
    html:`<b>${mmss(firstT)}</b>${nameOf(id)} ${f.status === 'late' ? 'arrived late' : 'was not in the fight'}: ${f.distance.toLocaleString()} units away at the first kill`});
  if (f.no_ult && players[id]) events.push({t:f.death_t, cls:'flag', html:`<b>${mmss(f.death_t)}</b>${nameOf(id)} died without using R`});
}
if (D.first_death_us && players[D.first_victim]) events.push({t:firstT, cls:'flag',
  html:`<b>${mmss(firstT)}</b>First death of the fight: ${nameOf(D.first_victim)}`});
events.sort((a, b) => a.t - b.t);
const log = document.getElementById('log');
for (const e of events) { const d = document.createElement('div'); d.className = 'ev ' + e.cls; d.innerHTML = e.html; log.appendChild(d); e.div = d; }
document.getElementById('title').textContent =
  `Fight at ${mmss(D.start)} · kills ${D.score} (us–them) · ${D.result}`;

// ---- kills on the map ----
const killMarks = D.kills.map(k => {
  const g = el('g', {opacity:0}, gKills);
  const x = sx(k.x), y = sy(k.y), s = 6;
  const col = k.our_death ? '#e8735c' : '#00AEEF';
  el('line', {x1:x-s, y1:y-s, x2:x+s, y2:y+s, stroke:col, 'stroke-width':2.5}, g);
  el('line', {x1:x-s, y1:y+s, x2:x+s, y2:y-s, stroke:col, 'stroke-width':2.5}, g);
  const flash = el('circle', {cx:x, cy:y, r:4, fill:'none', stroke:col, 'stroke-width':2}, g);
  return {k, g, flash};
});

// ---- interpolation ----
const F = D.frames;
function posAt(t) {
  if (!F.length) return {};
  if (t <= F[0].t) return Object.fromEntries(F[0].p.map(p => [p.id, p]));
  if (t >= F[F.length-1].t) return Object.fromEntries(F[F.length-1].p.map(p => [p.id, p]));
  let i = 0; while (F[i+1].t < t) i++;
  const a = F[i], b = F[i+1], r = (t - a.t) / Math.max(1, b.t - a.t);
  const bm = Object.fromEntries(b.p.map(p => [p.id, p]));
  const out = {};
  for (const p of a.p) {
    const q = bm[p.id] || p;
    out[p.id] = {x: p.x + (q.x - p.x) * r, y: p.y + (q.y - p.y) * r, alive: r < .5 ? p.alive : q.alive};
  }
  return out;
}

const T0 = D.t0, T1 = D.t1;
let t = T0, playing = false, last = null;
const seek = document.getElementById('seek'), clock = document.getElementById('clock');

function render() {
  const pos = posAt(t);
  const fk = D.kills[0];
  for (const id in players) {
    const P = players[id], p = pos[id];
    if (!p) { P.g.setAttribute('opacity', 0); continue; }
    const died = D.kills.find(k => k.victim === id && k.t <= t);
    const alive = !died && p.alive;
    P.g.setAttribute('transform', `translate(${sx(p.x)},${sy(p.y)})`);
    P.g.setAttribute('opacity', alive ? 1 : .28);
    const f = D.flags[id];
    let ring = 'transparent';
    if (f && f.status !== 'in' && t >= firstT) ring = '#f5c542';
    if (f && f.no_ult && died) ring = '#c58cf2';
    if (D.first_death_us && id === D.first_victim && t >= firstT) ring = '#ffffff';
    P.ring.setAttribute('stroke', ring);
    const showGap = f && f.status !== 'in' && t >= firstT && fk;
    if (showGap) {
      P.line.setAttribute('x1', sx(p.x)); P.line.setAttribute('y1', sy(p.y));
      P.line.setAttribute('x2', sx(fk.x)); P.line.setAttribute('y2', sy(fk.y));
      P.tag.setAttribute('x', sx(p.x) + 12); P.tag.setAttribute('y', sy(p.y) + 16);
      P.tag.textContent = `${P.role}: ${f.distance.toLocaleString()} away at 1st kill`;
    }
    P.line.setAttribute('opacity', showGap ? .9 : 0);
    P.tag.setAttribute('opacity', showGap ? 1 : 0);
  }
  for (const m of killMarks) {
    const age = t - m.k.t;
    m.g.setAttribute('opacity', age >= 0 ? 1 : 0);
    m.flash.setAttribute('r', age >= 0 && age < 2 ? 4 + age * 10 : 0);
    m.flash.setAttribute('opacity', age >= 0 && age < 2 ? 1 - age / 2 : 0);
  }
  for (const e of events) e.div.classList.toggle('on', e.t <= t);
  clock.textContent = mmss(t);
  seek.value = Math.round((t - T0) / (T1 - T0) * 1000);
}

function tick(ts) {
  if (!playing) return;
  if (last !== null) t += (ts - last) / 1000 * Number(document.getElementById('speed').value);
  last = ts;
  if (t >= T1) { t = T1; playing = false; document.getElementById('play').textContent = '↺ Replay'; }
  render();
  if (playing) requestAnimationFrame(tick);
}
document.getElementById('play').onclick = () => {
  if (t >= T1) t = T0;
  playing = !playing; last = null;
  document.getElementById('play').textContent = playing ? '❚❚ Pause' : '▶ Play';
  if (playing) requestAnimationFrame(tick);
};
seek.oninput = () => { t = T0 + seek.value / 1000 * (T1 - T0); render(); };
render();
</script>
"""


def show_replay(payload: dict, height: int = 660) -> None:
    components.html(HTML.replace("__DATA__", json.dumps(payload, default=float)), height=height)
