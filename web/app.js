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
    wsTable(data.whitestars, true),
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
  ];
}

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
  const pointsFor = (ev, cid) => {
    const row = ev.corps.find((r) => r.corporation_id === cid);
    return row ? fmtNum(row.points) : "–";
  };
  return [
    h("h1", {}, "Red Stars"),
    h("p", { class: "muted" },
      "Every Red Star our corps finish is counted here. Red Star Events run over a weekend (Saturday and Sunday, UTC) every four weeks; runs finished during one earn event points.",
      data && data.next_event_expected
        ? [" Next event expected ", h("b", {}, utcDay(data.next_event_expected, { weekday: "short", month: "short", day: "numeric", year: "numeric" })), "."]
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
    table(["Event", ...corps.map((c) => c.name), "Total points", "Runs"],
      events.map((ev) => [eventLink(ev), ...corps.map((c) => pointsFor(ev, c.corporation_id)), h("b", {}, fmtNum(ev.points)), fmtNum(ev.runs)]),
      "No Red Star Events recorded yet."),
  ];
}

async function viewRedStarEvent(id) {
  const ev = await api(`/api/redstars/events/${id}`);
  if (!ev) return [h("h1", {}, "Red Star Event not found"), h("p", {}, h("a", { href: "#/redstars" }, "← All Red Star Events"))];
  return [
    h("h1", {}, `Red Star Event · ${eventName(ev)}`),
    h("p", {}, h("a", { href: "#/redstars" }, "← All Red Star Events")),
    h("div", { class: "stats" },
      h("div", {}, h("span", { class: "big" }, fmtNum(ev.points)), h("span", {}, "Event points")),
      h("div", {}, h("span", { class: "big" }, fmtNum(ev.runs)), h("span", {}, "Runs")),
      h("div", {}, h("span", { class: "big" }, fmtNum(ev.players.length)), h("span", {}, "Players scoring"))),
    h("h2", {}, "Corporation scores"),
    table(["#", "Corporation", "Points", "Runs", "Best run"],
      ev.corps.map((c, i) => [i + 1, corpLink(c.corporation_id, c.name), h("b", {}, fmtNum(c.points)), fmtNum(c.runs), fmtNum(c.best_points)]),
      "No scores."),
    h("h2", {}, "Player scores"),
    h("p", { class: "muted" }, "A run's event points count in full for every player who contributed to it."),
    table(["#", "Player", "Corporation", "Points", "Runs"],
      ev.players.map((p, i) => [i + 1, playerLink(p.player_id, p.name), p.corporation_name || "–", h("b", {}, fmtNum(p.points)), fmtNum(p.runs)]),
      "No player scores."),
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
