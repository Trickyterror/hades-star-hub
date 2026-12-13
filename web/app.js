// Hades' Star Hub front end. No framework, no build step, no third-party code.
// All game data is inserted with textContent (never innerHTML), so player-chosen
// names cannot inject markup; the CSP also forbids inline script.
"use strict";

const app = document.getElementById("app");
const HEX64 = /^[0-9a-f]{64}$/;

function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "href") el.setAttribute("href", v.startsWith("#/") ? v : "#/");
    else el.setAttribute(k, String(v));
  }
  for (const c of children.flat(Infinity)) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}

async function api(path) {
  const res = await fetch(path, { headers: { accept: "application/json" } });
  if (res.status === 404) return null;
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

const fmtNum = (n) => (n === null || n === undefined ? "–" : Number(n).toLocaleString());
const fmtDur = (s) => (s === null || s === undefined ? "–" : `${Math.floor(s / 60)}m ${String(Math.round(s % 60)).padStart(2, "0")}s`);
const fmtDate = (iso) => (iso ? new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "–");
const fmtDay = (iso) => (iso ? new Date(iso).toLocaleDateString(undefined, { dateStyle: "medium" }) : "–");

function table(headers, rows, empty) {
  if (!rows.length) return h("p", { class: "muted" }, empty);
  return h("div", { class: "table-wrap" },
    h("table", {},
      h("thead", {}, h("tr", {}, headers.map((x) => h("th", { scope: "col" }, x)))),
      h("tbody", {}, rows.map((r) => h("tr", {}, r.map((c) => h("td", {}, c)))))));
}

// A table whose columns sort when their header is clicked (again to reverse).
// cols: [{ label, cell(item) -> node, sort?(item) -> number|string|null, desc?: start high-to-low }]
// Empty values always go last. The chosen order is kept per table id while the page is open.
const sortStates = {};
function sortableTable(id, cols, items, empty, initial) {
  if (!items.length) return h("p", { class: "muted" }, empty);
  let state = sortStates[id] || initial || { col: null, dir: 1 };
  const tbody = h("tbody", {});
  const heads = cols.map((c, i) => {
    if (!c.sort) return { th: h("th", { scope: "col" }, c.label) };
    const arrow = h("span", { class: "arrow", "aria-hidden": "true" });
    const btn = h("button", { type: "button", class: "sort", title: `Sort by ${c.label}` }, c.label, arrow);
    btn.addEventListener("click", () => {
      state = { col: i, dir: state.col === i ? -state.dir : c.desc ? -1 : 1 };
      sortStates[id] = state;
      render();
    });
    return { th: h("th", { scope: "col" }, btn), arrow };
  });
  const compare = (x, y) => {
    const ex = x === null || x === undefined || x === "";
    const ey = y === null || y === undefined || y === "";
    if (ex || ey) return ex === ey ? 0 : ex ? 1 : -1;  // empties last in either direction
    const d = typeof x === "string" ? x.localeCompare(y, undefined, { sensitivity: "base", numeric: true }) : x - y;
    return d * state.dir;
  };
  function render() {
    const c = cols[state.col];
    const rows = c && c.sort ? [...items].sort((a, b) => compare(c.sort(a), c.sort(b))) : items;
    tbody.replaceChildren(...rows.map((it) => h("tr", {}, cols.map((col) => h("td", {}, col.cell(it))))));
    heads.forEach((hd, i) => {
      if (!hd.arrow) return;
      const on = i === state.col;
      hd.arrow.textContent = on ? (state.dir > 0 ? " ▲" : " ▼") : " ↕";
      hd.th.setAttribute("aria-sort", on ? (state.dir > 0 ? "ascending" : "descending") : "none");
      hd.th.classList.toggle("sorted", on);
    });
  }
  render();
  return h("div", { class: "table-wrap" }, h("table", { class: "sortable" }, h("thead", {}, h("tr", {}, heads.map((x) => x.th))), tbody));
}

function fmtRelative(iso) {
  if (!iso) return "–";
  const mins = Math.round((new Date(iso) - Date.now()) / 60000);
  const abs = Math.abs(mins);
  const text = abs < 60 ? `${abs}m` : abs < 48 * 60 ? `${Math.round(abs / 60)}h` : `${Math.round(abs / 1440)}d`;
  return mins >= 0 ? `in ${text}` : `${text} ago`;
}

const levelText = (side) => (side.level === null || side.level === undefined ? "–" : `L${side.level}`);

function liveTable(rows, perspective) {
  return table(
    perspective ? ["Opponent", "Their level", "Started", "Ends"] : ["Corporation", "Opponent", "Started", "Ends"],
    rows.map((w) => perspective
      ? [w.opponent.name, levelText(w.opponent), fmtDay(w.start_time),
         h("span", { title: fmtDate(w.scheduled_end) }, fmtRelative(w.scheduled_end))]
      : [`${w.corporation.name} (${levelText(w.corporation)})`, `${w.opponent.name} (${levelText(w.opponent)})`,
         fmtDay(w.start_time), h("span", { title: fmtDate(w.scheduled_end) }, fmtRelative(w.scheduled_end))]),
    "No White Stars in progress.");
}

const corpLink = (id, name) => h("a", { href: `#/corp/${id}` }, name);
const playerLink = (id, name) => h("a", { href: `#/player/${id}` }, name);
const resultBadge = (r) => h("span", { class: `badge ${r}` }, r.toUpperCase());

// The corp's recent White Stars, with a button that loads its whole history, by year.
function wsHistory(id, recent, rec) {
  const total = (rec.win || 0) + (rec.loss || 0) + (rec.draw || 0);
  const box = h("div", {}, wsTable(recent, true));
  if (total <= recent.length) return box;
  const btn = h("button", { type: "button", class: "more" }, `Show all ${fmtNum(total)} White Stars`);
  btn.addEventListener("click", async () => {
    btn.disabled = true;
    btn.textContent = "Loading…";
    const all = await api(`/api/corps/${id}/whitestars?limit=2000`);
    if (!all) { btn.disabled = false; btn.textContent = "Couldn't load. Try again"; return; }
    const years = new Map();
    for (const w of all.whitestars) {
      const y = w.ended_at ? w.ended_at.slice(0, 4) : "Undated";
      if (!years.has(y)) years.set(y, []);
      years.get(y).push(w);
    }
    box.replaceChildren(...[...years.entries()].map(([y, rows]) => {
      const n = (r) => rows.filter((w) => w.result === r).length;
      return h("details", { class: "year", open: y === [...years.keys()][0] },
        h("summary", {}, h("b", {}, y), h("span", { class: "muted" }, `  ${rows.length} White Stars · ${n("win")}–${n("loss")}–${n("draw")}`)),
        wsTable(rows, true));
    }));
  });
  return [box, btn];
}

function wsTable(rows, perspective) {
  // Results from the corp's own channel also carry XP gained and who played.
  const withXp = rows.some((w) => w.xp_gained !== null && w.xp_gained !== undefined);
  const head = perspective ? ["Ended", "Result", "Score", "Opponent"] : ["Ended", "Corporation", "Score", "Opponent"];
  return table(
    withXp ? [...head, "XP", "Players"] : head,
    rows.map((w) => {
      const cells = [
        fmtDay(w.ended_at),
        perspective ? resultBadge(w.result) : w.corporation_name,
        `${w.score} – ${w.opponent_score}`,
        w.opponent_name,
      ];
      if (withXp) {
        const names = w.participants || [];
        cells.push(w.xp_gained ? `+${fmtNum(w.xp_gained)}` : "–",
          names.length ? h("span", { title: names.join(", ") }, String(names.length)) : "–");
      }
      return cells;
    }),
    "No White Stars recorded yet.");
}

async function viewHome() {
  const data = await api("/api/corps");
  const corps = data ? data.corporations : [];
  return [
    h("h1", {}, "Corporations"),
    corps.length
      ? h("ul", { class: "cards" }, corps.map((c) => h("li", {}, corpLink(c.corporation_id, c.name))))
      : h("p", { class: "muted" }, "No corporations yet. Data appears within a minute of the first Red Star in the Discord channel."),
  ];
}

async function viewCorp(id) {
  const data = await api(`/api/corps/${id}`);
  if (!data) return [h("h1", {}, "Corporation not found")];
  const c = data.corporation;
  const rec = c.white_star_record || {};
  const active = (data.live_whitestars || []).filter((w) => !w.ended);
  const progression = data.progression || [];
  return [
    h("h1", {}, c.name),
    h("div", { class: "stats" },
      c.level !== null && c.level !== undefined
        ? h("div", { title: `as of ${fmtDay(c.level_as_of)}` },
            h("span", { class: "big" }, `L${c.level}`), h("span", {}, `${fmtNum(c.xp)} XP`))
        : null,
      h("div", { title: c.white_star_source === "channel" ? "From the corp's own Discord channel: every White Star" : "From the public match feed: about the last month" },
        h("span", { class: "big" }, `${rec.win || 0}–${rec.loss || 0}–${rec.draw || 0}`),
        h("span", {}, c.white_star_source === "channel" ? "White Star W–L–D (all time)" : "White Star W–L–D (last ~30 days)")),
      c.white_star_xp ? h("div", {}, h("span", { class: "big" }, fmtNum(c.white_star_xp)), h("span", {}, "White Star XP gained")) : null,
      h("div", {}, h("span", { class: "big" }, data.members.length), h("span", {}, "Members tracked"))),
    h("h2", {}, "Recent Red Stars"),
    table(["Started", "Star", "Players", "Duration", "Points"],
      data.runs.map((r) => [
        fmtDate(r.started_at || r.ended_at),
        h("span", { class: r.dark ? "badge dark" : "badge" }, r.label),
        h("span", {}, r.players.map((p, i) => [i ? ", " : "", playerLink(p.player_id, p.name)])),
        r.status === "running" ? h("span", { class: "badge running" }, "running") : fmtDur(r.duration_s),
        fmtNum(r.points),
      ]), "No Red Stars recorded yet."),
    h("h2", {}, "White Stars in progress"),
    liveTable(active, true),
    h("h2", {}, "White Star results"),
    wsHistory(id, data.whitestars, rec),
    progression.length > 1
      ? [h("h2", {}, "Level history"),
         table(["As of", "Level", "XP"], progression.map((p) => [fmtDay(p.as_of), `L${p.level}`, fmtNum(p.xp)]), "")]
      : null,
    h("h2", {}, "Members"),
    table(["Player", "Stars tracked"],
      data.members.map((m) => [playerLink(m.player_id, m.name), fmtNum(m.total_runs)]), "No members seen yet."),
  ];
}

async function viewPlayer(id) {
  const data = await api(`/api/players/${id}`);
  if (!data) return [h("h1", {}, "Player not found")];
  const p = data.player;
  const levels = Object.entries(p.stats).sort(([a], [b]) =>
    (a[0] === "D") - (b[0] === "D") || parseInt(a.replace(/\D/g, ""), 10) - parseInt(b.replace(/\D/g, ""), 10));
  return [
    h("h1", {}, p.name),
    h("p", {}, "Corporation: ", corpLink(p.corporation_id, p.corporation_name || "view"), ` · ${fmtNum(p.total_runs)} stars tracked`),
    table(["Star", "Runs", "Avg time", "Avg points", "Best"],
      levels.map(([label, s]) => [label, fmtNum(s.runs), fmtDur(s.avg_duration_s), fmtNum(s.avg_points), fmtNum(s.best_points)]),
      "No completed Red Stars yet."),
    h("h2", {}, "Red Star Event points"),
    table(["Season", "Event", "Corporation", "Points", "Runs"],
      (data.red_star_events || []).map((e) => [playerSeasonText(e), eventLink({ event: e.event, ends: addDay(e.event) }), e.corporation_name || "–", h("b", {}, fmtNum(e.points)), fmtNum(e.runs)]),
      "No Red Star Event points recorded."),
    playerWhiteStars(data.white_stars),
  ];
}

function playerWhiteStars(ws) {
  if (!ws) return null;
  const r = ws.record;
  return [
    h("h2", {}, "White Stars"),
    ws.matches.length
      ? h("div", { class: "stats" },
          h("div", {}, h("span", { class: "big" }, wldText(r)), h("span", {}, "Won–lost–drawn")),
          h("div", {}, h("span", { class: "big" }, winPct(r)), h("span", {}, "Won")))
      : null,
    table(["Ended", "Corporation", "Opponent", "Score", "Result"],
      ws.matches.map((m) => [
        m.ended_at ? fmtDay(m.ended_at) : h("span", { class: "muted", title: "From the tracking sheet; no date was recorded" }, m.period || "–"),
        m.corporation_name || "–", m.opponent_name, `${m.score}–${m.opponent_score}`, resultBadge(m.result)]),
      "No White Stars recorded for this player."),
  ];
}

const wldText = (r) => (r && (r.win || r.loss || r.draw) ? `${r.win}–${r.loss}–${r.draw}` : "–");
const winPct = (r) => {
  const n = r ? r.win + r.loss + r.draw : 0;
  return n ? `${Math.round((100 * r.win) / n)}%` : "–";
};
const addDay = (d) => new Date(Date.parse(`${d}T00:00:00Z`) + 86400000).toISOString().slice(0, 10);

function featuredCard(f) {
  const c = f.corporation;
  const rec = c.white_star_record || {};
  const live = f.active[0];
  return h("li", { class: "corp-card" },
    h("div", { class: "corp-card-head" },
      corpLink(c.corporation_id, c.name),
      c.level !== null && c.level !== undefined ? h("span", { class: "badge" }, `L${c.level}`) : null),
    h("div", { class: "corp-card-record", title: c.white_star_source === "channel" ? "All time, from the corp's channel" : "Last ~30 days, from the public feed" },
      `${rec.win || 0}W · ${rec.loss || 0}L · ${rec.draw || 0}D`),
    live
      ? h("div", { class: "corp-card-live" },
          h("span", { class: "badge running" }, "In White Star"), ` vs ${live.opponent.name} `,
          live.opponent.level !== null && live.opponent.level !== undefined ? `(L${live.opponent.level}) ` : "",
          h("span", { class: "muted", title: fmtDate(live.scheduled_end) }, `ends ${fmtRelative(live.scheduled_end)}`))
      : h("div", { class: "corp-card-live muted" }, "Not in a White Star"),
    f.recent.length
      ? h("div", { class: "corp-card-recent", title: "Last White Stars, newest first" },
          f.recent.map((w) => h("span", {
            class: `badge ${w.result}`,
            title: `${fmtDay(w.ended_at)}: ${w.score}–${w.opponent_score} vs ${w.opponent_name}`,
          }, w.result[0].toUpperCase())))
      : null);
}

async function viewWhiteStars() {
  const [featured, active, done] = await Promise.all([
    api("/api/featured"), api("/api/whitestars/active?limit=100"), api("/api/whitestars?limit=100"),
  ]);
  const cards = featured ? featured.featured : [];
  return [
    h("h1", {}, "White Stars"),
    cards.length ? [h("h2", {}, "Our corporations"), h("ul", { class: "cards corp-cards" }, cards.map(featuredCard))] : null,
    h("h2", {}, "In progress"),
    liveTable(active ? active.whitestars : [], false),
    h("h2", {}, "Recent results"),
    wsTable(done ? done.whitestars : [], false),
  ];
}

// Red Star Events are identified by their Saturday (a UTC date): format them in UTC, or
// readers west of Greenwich would see the Friday.
const utcDay = (d, opts) => new Date(`${d}T00:00:00Z`).toLocaleDateString(undefined, { timeZone: "UTC", ...opts });
function eventName(ev) {  // "Dec 5–6, 2026", or "Jan 31 – Feb 1, 2026" across a month end
  const start = utcDay(ev.event, { month: "short", day: "numeric" });
  const end = new Date(`${ev.ends}T00:00:00Z`);
  return ev.event.slice(0, 7) === ev.ends.slice(0, 7)
    ? `${start}–${end.getUTCDate()}, ${end.getUTCFullYear()}`
    : `${start} – ${utcDay(ev.ends, { month: "short", day: "numeric" })}, ${end.getUTCFullYear()}`;
}
const eventLink = (ev) => h("a", { href: `#/redstars/${ev.event}` }, eventName(ev));
const seasonText = (ev) => (ev.season ? `Season ${ev.season}` : "–");
// An imported player row can cover several seasons at once (the tracking sheet combined 35 and 36).
const playerSeasonText = (e) => (e.covers_from ? `Seasons ${e.covers_from}–${e.season}` : seasonText(e));
const placeBadge = (place) => (place ? h("span", { class: "badge place", title: "Place on the game's Red Star Event leaderboard" }, `#${place}`) : null);
function corpEventCell(ev, cid) {
  const row = ev.corps.find((r) => r.corporation_id === cid);
  if (!row) return "–";
  return h("span", { class: "score" }, fmtNum(row.points), placeBadge(row.place));
}
const pct = (n, d) => (d ? `${Math.round((100 * n) / d)}%` : "–");

function redStarCard(c) {
  return h("li", { class: "corp-card" },
    h("div", { class: "corp-card-head" }, corpLink(c.corporation_id, c.name)),
    h("div", { class: "corp-card-record" }, `${fmtNum(c.runs)} Red Stars`),
    h("div", { class: "muted" }, `${fmtNum(c.dark)} Dark Red Stars (${pct(c.dark, c.runs)})`),
    h("div", {}, `${fmtNum(c.event_points)} event points`,
      h("span", { class: "muted" }, ` from ${fmtNum(c.event_runs)} runs`)),
    c.best
      ? h("div", { title: `Ended ${fmtDate(c.best.ended_at)}` }, "Best event run: ", h("b", {}, fmtNum(c.best.points)), " ",
          h("span", { class: c.best.label.startsWith("DRS") ? "badge dark" : "badge" }, c.best.label))
      : null);
}

async function viewRedStars() {
  const data = await api("/api/redstars");
  const corps = data ? data.corps : [];
  const events = data ? data.events : [];
  const levels = [...new Set(corps.flatMap((c) => Object.keys(c.levels)))]
    .sort((a, b) => (a.startsWith("RS") - b.startsWith("RS")) || (Number(b.replace(/\D/g, "")) - Number(a.replace(/\D/g, ""))));
  return [
    h("h1", {}, "Red Stars"),
    h("p", { class: "muted" },
      "Every Red Star our corps finish is counted here. Red Star Events run over a weekend (Saturday and Sunday, UTC) every four weeks; runs finished during one earn event points.",
      data && data.next_event_expected
        ? [" Next event expected ", h("b", {}, utcDay(data.next_event_expected, { weekday: "short", month: "short", day: "numeric", year: "numeric" })),
           data.next_season_expected ? ` (season ${data.next_season_expected})` : "", "."]
        : null),
    h("h2", {}, "Our corporations"),
    corps.length
      ? h("ul", { class: "cards corp-cards" }, corps.map(redStarCard))
      : h("p", { class: "muted" }, "No Red Stars counted yet."),
    corps.length
      ? [h("h2", {}, "Runs by star level"),
         table(["Star", ...corps.map((c) => c.name)],
           levels.map((lb) => [
             h("span", { class: lb.startsWith("DRS") ? "badge dark" : "badge" }, lb),
             ...corps.map((c) => fmtNum(c.levels[lb] || 0)),
           ]), "")]
      : null,
    h("h2", {}, "Red Star Events"),
    h("p", { class: "muted" }, "Points and place on the game's leaderboard for each corp. Seasons before April 2025 come from the corp's tracking sheet."),
    table(["Season", "Event", ...corps.map((c) => c.name), "Total points"],
      events.map((ev) => [seasonText(ev), eventLink(ev), ...corps.map((c) => corpEventCell(ev, c.corporation_id)), h("b", {}, fmtNum(ev.points))]),
      "No Red Star Events recorded yet."),
  ];
}

async function viewRedStarEvent(id) {
  const ev = await api(`/api/redstars/events/${id}`);
  if (!ev) return [h("h1", {}, "Red Star Event not found"), h("p", {}, h("a", { href: "#/redstars" }, "← All Red Star Events"))];
  return [
    h("h1", {}, `${ev.season ? `Season ${ev.season} · ` : ""}Red Star Event · ${eventName(ev)}`),
    h("p", {}, h("a", { href: "#/redstars" }, "← All Red Star Events")),
    h("div", { class: "stats" },
      h("div", {}, h("span", { class: "big" }, fmtNum(ev.points)), h("span", {}, "Event points")),
      ev.runs !== null ? h("div", {}, h("span", { class: "big" }, fmtNum(ev.runs)), h("span", {}, "Runs")) : null,
      h("div", {}, h("span", { class: "big" }, fmtNum(ev.players.length)), h("span", {}, "Players scoring"))),
    h("h2", {}, "Corporation scores"),
    table(["Place", "Corporation", "Points", "Runs", "Best run"],
      ev.corps.map((c) => [c.place ? `#${c.place}` : "–",
        c.corporation_id ? corpLink(c.corporation_id, c.name) : c.name,
        h("b", {}, fmtNum(c.points)), fmtNum(c.runs), fmtNum(c.best_points)]),
      "No scores."),
    h("h2", {}, "Player scores"),
    h("p", { class: "muted" }, "A run's event points are shared equally by the players who contributed to it."),
    ev.players.some((p) => p.covers_from)
      ? h("p", { class: "muted" }, `Player points here are for seasons ${ev.players.find((p) => p.covers_from).covers_from}–${ev.season} combined: the tracking sheet recorded them together.`)
      : null,
    table(["#", "Player", "Corporation", "Points", "Runs"],
      ev.players.map((p, i) => [i + 1, p.player_id ? playerLink(p.player_id, p.name) : p.name, p.corporation_name || "–", h("b", {}, fmtNum(p.points)), fmtNum(p.runs)]),
      "No player scores for this event."),
  ];
}

// #/members/<season event date | all>/<corp id | all>
async function viewMembers(seasonSel, corpSel) {
  const data = await api("/api/members");
  if (!data) return [h("h1", {}, "Members")];
  const season = data.seasons.find((x) => x.event === seasonSel) || null;
  const corp = data.corporations.find((c) => c.corporation_id === corpSel) || null;
  const go = (sv, cv) => { location.hash = `#/members/${sv || "all"}/${cv || "all"}`; };
  const seasonPick = h("select", { id: "season-pick", "aria-label": "Season" },
    h("option", { value: "all" }, "All seasons"),
    data.seasons.map((x) => h("option", { value: x.event, selected: season && x.event === season.event },
      `${seasonText(x)} · ${eventName(x)}${x.players_from_season ? ` (players: seasons ${x.players_from_season}–${x.season})` : ""}`)));
  const corpPick = h("select", { id: "corp-pick", "aria-label": "Corporation" },
    h("option", { value: "all" }, "All our corps"),
    data.corporations.map((c) => h("option", { value: c.corporation_id, selected: corp && c.corporation_id === corp.corporation_id }, c.name)));
  seasonPick.addEventListener("change", () => go(seasonPick.value === "all" ? null : seasonPick.value, corp && corp.corporation_id));
  corpPick.addEventListener("change", () => go(season && season.event, corpPick.value === "all" ? null : corpPick.value));
  // Corps sort in the hub's order (Titans o Terror, Three Kitties, ...), not alphabetically.
  const corpRank = (name) => {
    const i = data.corporations.findIndex((c) => c.name === name);
    return name ? (i < 0 ? 100 : i) : null;
  };
  const nameCell = (p) => (p.player_id ? playerLink(p.player_id, p.name) : h("span", { title: "Seen only in the tracking sheet" }, p.name));
  let body;
  if (season) {
    // Everyone who scored that season, with the corp they scored for then.
    const rows = data.players
      .filter((p) => p.rse[season.event])
      .map((p) => ({ p, s: p.rse[season.event] }))
      .filter(({ s }) => !corp || s.corporation_name === corp.name)
      .sort((a, b) => b.s.points - a.s.points);
    const total = rows.reduce((t, r) => t + r.s.points, 0);
    const label = season.players_from_season ? `seasons ${season.players_from_season}–${season.season} combined` : seasonText(season);
    const later = season.players_in && data.seasons.find((x) => x.event === season.players_in);
    body = [
      later
        ? h("p", {}, `Player points for ${seasonText(season)} were recorded together with ${seasonText(later)}: `,
            h("a", { href: `#/members/${later.event}/${corp ? corp.corporation_id : "all"}` }, `see seasons ${later.players_from_season}–${later.season}`), ".")
        : h("p", { class: "muted" }, `${rows.length} players scored ${fmtNum(total)} points in ${label} (${season.players_from_season ? "through " : ""}${eventName(season)}).`),
      sortableTable("members-season", [
        { label: "#", cell: (r) => r.rank, sort: (r) => r.rank },
        { label: "Player", cell: (r) => nameCell(r.p), sort: (r) => r.p.name },
        { label: "Corporation", cell: (r) => r.s.corporation_name || "–", sort: (r) => corpRank(r.s.corporation_name) },
        { label: "Points", cell: (r) => h("b", {}, fmtNum(r.s.points)), sort: (r) => r.s.points, desc: true },
        { label: "Share", cell: (r) => (total ? `${(100 * r.s.points / total).toFixed(1)}%` : "–"), sort: (r) => r.s.points, desc: true },
        { label: "Runs", cell: (r) => fmtNum(r.s.runs), sort: (r) => r.s.runs, desc: true },
      ], rows.map((r, i) => ({ ...r, rank: i + 1 })), "Nobody scored for this selection."),
    ];
  } else {
    // Current members, with their totals across every season.
    const recent = data.seasons.slice(0, 3);
    const rows = data.players
      .filter((p) => p.member && (!corp || p.corporation_id === corp.corporation_id))
      .map((p) => {
        const vals = Object.values(p.rse);
        const best = Object.entries(p.rse).sort((a, b) => b[1].points - a[1].points)[0];
        const w = p.white_stars;
        return { p, total: vals.reduce((t, v) => t + v.points, 0), seasons: vals.length, best, ws: w ? w.win + w.loss + w.draw : 0 };
      })
      .sort((a, b) => b.total - a.total || (b.p.red_stars || 0) - (a.p.red_stars || 0));
    const bestCell = (best) => {
      if (!best) return "–";
      const x = data.seasons.find((z) => z.event === best[0]);
      const tag = x ? (x.players_from_season ? `S${x.players_from_season}–${x.season}` : `S${x.season}`) : best[0];
      return [fmtNum(best[1].points), h("span", { class: "muted" }, ` (${tag})`)];
    };
    body = [
      h("p", { class: "muted" }, `${rows.length} current members. Click a column heading to sort by it. Pick a season to see everyone who scored in it, including players who have since left.`),
      sortableTable("members-all", [
        { label: "Player", cell: (r) => nameCell(r.p), sort: (r) => r.p.name },
        { label: "Corporation", cell: (r) => r.p.corporation_name || "–", sort: (r) => corpRank(r.p.corporation_name) },
        { label: "Discord", cell: (r) => (r.p.discord_linked ? h("span", { title: "Linked with /link", "aria-label": "Linked" }, "✓") : ""),
          sort: (r) => (r.p.discord_linked ? 1 : null), desc: true },
        { label: "Red Stars", cell: (r) => fmtNum(r.p.red_stars), sort: (r) => r.p.red_stars, desc: true },
        { label: "Last Red Star", cell: (r) => (r.p.last_red_star ? h("span", { title: fmtDate(r.p.last_red_star) }, fmtDay(r.p.last_red_star)) : "–"),
          sort: (r) => r.p.last_red_star, desc: true },
        { label: "White Stars", cell: (r) => fmtNum(r.ws), sort: (r) => r.ws || null, desc: true },
        { label: "W–L–D", cell: (r) => h("span", { title: r.p.white_stars ? `${winPct(r.p.white_stars)} won` : "" }, wldText(r.p.white_stars)),
          sort: (r) => (r.ws ? r.p.white_stars.win / r.ws : null), desc: true },
        { label: "RSE points (all seasons)", cell: (r) => h("b", {}, fmtNum(r.total)), sort: (r) => r.total, desc: true },
        { label: "Seasons", cell: (r) => fmtNum(r.seasons), sort: (r) => r.seasons, desc: true },
        { label: "Best season", cell: (r) => bestCell(r.best), sort: (r) => (r.best ? r.best[1].points : null), desc: true },
        ...recent.map((x) => ({
          label: `S${x.season || "?"}`,
          cell: (r) => (r.p.rse[x.event] ? fmtNum(r.p.rse[x.event].points) : "–"),
          sort: (r) => (r.p.rse[x.event] ? r.p.rse[x.event].points : null), desc: true,
        })),
      ], rows, "No members found.", { col: 7, dir: -1 }),
    ];
  }
  return [
    h("h1", {}, "Members"),
    h("div", { class: "filters" }, seasonPick, corpPick),
    body,
  ];
}

async function viewSearch(q) {
  const data = await api(`/api/players?name=${encodeURIComponent(q)}`);
  const players = data ? data.players : [];
  return [
    h("h1", {}, "Search"),
    players.length
      ? h("ul", { class: "cards" }, players.map((p) => h("li", {}, playerLink(p.player_id, p.name))))
      : h("p", { class: "muted" }, "No player with that exact name has been seen yet."),
  ];
}

async function render() {
  const parts = location.hash.replace(/^#\/?/, "").split("/");
  app.replaceChildren(h("p", { class: "muted" }, "Loading…"));
  try {
    let nodes;
    if (parts[0] === "corp" && HEX64.test(parts[1] || "")) nodes = await viewCorp(parts[1]);
    else if (parts[0] === "player" && HEX64.test(parts[1] || "")) nodes = await viewPlayer(parts[1]);
    else if (parts[0] === "whitestars") nodes = await viewWhiteStars();
    else if (parts[0] === "redstars" && /^\d{4}-\d{2}-\d{2}$/.test(parts[1] || "")) nodes = await viewRedStarEvent(parts[1]);
    else if (parts[0] === "redstars") nodes = await viewRedStars();
    else if (parts[0] === "members") {
      const sv = /^\d{4}-\d{2}-\d{2}$/.test(parts[1] || "") ? parts[1] : null;
      const cv = HEX64.test(parts[2] || "") ? parts[2] : null;
      nodes = await viewMembers(sv, cv);
    }
    else if (parts[0] === "search" && parts[1]) nodes = await viewSearch(decodeURIComponent(parts[1]).slice(0, 64));
    else nodes = await viewHome();
    app.replaceChildren(...nodes.flat(Infinity).filter((n) => n !== null && n !== undefined && n !== false));
    const title = nodes[0] && nodes[0].textContent;
    document.title = title ? `${title} · Hades' Star Hub` : "Hades' Star Hub";
  } catch (err) {
    app.replaceChildren(h("p", { class: "error" }, "Couldn't load data. Please try again shortly."));
  }
}

document.getElementById("search").addEventListener("submit", (e) => {
  e.preventDefault();
  const q = document.getElementById("q").value.trim();
  if (q) location.hash = `#/search/${encodeURIComponent(q)}`;
});
window.addEventListener("hashchange", render);
render();
