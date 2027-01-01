// Titans Star Hub front end. No framework, no build step, no third-party code.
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
const fmtTime = (iso) => (iso ? new Date(iso).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" }) : "–");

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
function sortableTable(id, cols, items, empty, initial, foot) {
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
  const tfoot = foot ? h("tfoot", {}, h("tr", {}, foot.map((c) => h("td", {}, c)))) : null;
  return h("div", { class: "table-wrap" }, h("table", { class: "sortable" }, h("thead", {}, h("tr", {}, heads.map((x) => x.th))), tbody, tfoot));
}

function fmtRelative(iso) {
  if (!iso) return "–";
  const mins = Math.round((new Date(iso) - Date.now()) / 60000);
  const abs = Math.abs(mins);
  const text = abs < 60 ? `${abs}m` : abs < 48 * 60 ? `${Math.round(abs / 60)}h` : `${Math.round(abs / 1440)}d`;
  return mins >= 0 ? `in ${text}` : `${text} ago`;
}

const levelText = (side) => (side.level === null || side.level === undefined ? "–" : `L${side.level}`);

const wld = (r) => (r ? `${r.win || 0}–${r.loss || 0}–${r.draw || 0}` : "–");
function liveTable(rows, perspective) {
  return table(
    perspective ? ["Opponent", "Their level", "Their record", "Us vs them", "Started", "Ends"] : ["Corporation", "Opponent", "Started", "Ends"],
    rows.map((w) => perspective
      ? [w.opponent.corporation_id ? corpLink(w.opponent.corporation_id, w.opponent.name) : w.opponent.name, levelText(w.opponent),
         w.opponent_record
           ? h("span", {}, wld(w.opponent_record), w.opponent_record_source === "public" ? h("span", { class: "muted" }, " (last ~30 days)") : "")
           : "–",
         w.head_to_head && (w.head_to_head.win + w.head_to_head.loss + w.head_to_head.draw)
           ? h("b", {}, wld(w.head_to_head))
           : h("span", { class: "muted" }, "first meeting"),
         matchLink(w.white_star_id, w.corporation.corporation_id, fmtDay(w.start_time)),
         h("span", { title: fmtDate(w.scheduled_end) }, fmtRelative(w.scheduled_end))]
      : [`${w.corporation.name} (${levelText(w.corporation)})`,
         matchLink(w.white_star_id, w.match_corp_id || w.corporation.corporation_id, `${w.opponent.name} (${levelText(w.opponent)})`),
         fmtDay(w.start_time), h("span", { title: fmtDate(w.scheduled_end) }, fmtRelative(w.scheduled_end))]),
    "No White Stars in progress.");
}

// ---- SVG and charts -------------------------------------------------------------------
const SVGNS = "http://www.w3.org/2000/svg";
function svg(tag, attrs, ...children) {
  const el = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs || {})) if (v !== null && v !== undefined) el.setAttribute(k, String(v));
  for (const c of children.flat(Infinity)) if (c) el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  return el;
}
const ARTS = ["titans", "kitties", "nebulae", "raptor"];
const artClass = (art) => (ARTS.includes(art) ? art : "other");
const emblem = (art, size) => (ARTS.includes(art) ? h("img", { src: `/assets/ws-${art}.png`, alt: "", width: size, height: size }) : null);
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const monthName = (ym, long) => `${MONTHS[+ym.slice(5, 7) - 1]} ${long ? ym.slice(0, 4) : `'${ym.slice(2, 4)}`}`;
function monthRange(first, last) {
  const out = [];
  let [y, m] = first.split("-").map(Number);
  const [ly, lm] = last.split("-").map(Number);
  while (y < ly || (y === ly && m <= lm)) {
    out.push(`${y}-${String(m).padStart(2, "0")}`);
    m += 1;
    if (m > 12) { m = 1; y += 1; }
  }
  return out;
}
function niceMax(v) {
  if (v <= 0) return 10;
  const p = 10 ** Math.floor(Math.log10(v));
  return [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].map((x) => x * p).find((x) => x >= v);
}

// Stacked bars of Red Stars per month, one segment per corp (bottom = first corp).
// series: [{ name, art, byMonth: {"YYYY-MM": n} }]
function monthlyChart(series, caption) {
  const keys = series.flatMap((s) => Object.keys(s.byMonth || {})).sort();
  if (!keys.length) return h("p", { class: "muted" }, "No Red Stars counted yet.");
  const months = monthRange(keys[0], keys[keys.length - 1]);
  const rows = series.map((s) => ({ ...s, values: months.map((m) => (s.byMonth || {})[m] || 0) }));
  const totals = months.map((_, i) => rows.reduce((t, r) => t + r.values[i], 0));
  const W = 960, H = 320, L = 48, R = 12, T = 14, B = 30, GAP = 2;
  const top = niceMax(Math.max(...totals));
  const slot = (W - L - R) / months.length;
  const bw = Math.max(4, Math.min(36, slot * 0.7));
  const cx = (i) => L + slot * (i + 0.5);
  const y = (v) => T + (H - T - B) * (1 - v / top);
  const grid = svg("g", { class: "grid" }, [0, 1, 2, 3, 4].map((k) => svg("line", { x1: L, x2: W - R, y1: y((top * k) / 4), y2: y((top * k) / 4) })));
  const step = Math.max(1, Math.ceil(months.length / 12));
  const axis = svg("g", { class: "axis" },
    [0, 1, 2, 3, 4].map((k) => svg("text", { x: L - 8, y: y((top * k) / 4) + 4, "text-anchor": "end" }, fmtNum((top * k) / 4))),
    months.map((m, i) => (i % step === 0 ? svg("text", { x: cx(i), y: H - 8, "text-anchor": "middle" }, monthName(m)) : null)));
  // A segment; the top one of each bar gets 4px rounded data-end corners.
  const seg = (x0, y0, w, hgt, rounded, cls) => {
    if (hgt <= 0) return null;
    const r = rounded ? Math.min(4, hgt, w / 2) : 0;
    const d = `M${x0},${y0 + hgt}V${y0 + r}Q${x0},${y0} ${x0 + r},${y0}H${x0 + w - r}Q${x0 + w},${y0} ${x0 + w},${y0 + r}V${y0 + hgt}Z`;
    return svg("path", { class: `bar s-${cls}`, d });
  };
  const columns = months.map((m, i) => {
    let acc = 0;
    const last = rows.map((r) => r.values[i] > 0).lastIndexOf(true);
    const parts = rows.map((r, k) => {
      const v = r.values[i];
      if (!v) return null;
      const y1 = y(acc + v), y0 = y(acc);
      acc += v;
      const gap = k === 0 ? 0 : GAP;  // a 2px seam of background between stacked segments
      return seg(cx(i) - bw / 2, y1, bw, y0 - y1 - gap, k === last, artClass(r.art));
    });
    return svg("g", { class: "col" }, parts);
  });
  const band = svg("rect", { class: "hoverband", y: T, height: H - T - B, width: slot, visibility: "hidden" });
  const hit = svg("rect", { x: L, y: 0, width: W - L - R, height: H, fill: "transparent" });
  const chartSvg = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": caption }, grid, band, axis, columns, hit);
  const tip = h("div", { class: "tip", hidden: true });
  const box = h("div", { class: "chart" },
    rows.length > 1
      ? h("ul", { class: "legend" }, rows.map((r) => h("li", {}, h("span", { class: `swatch ${artClass(r.art)}` }), r.name)))
      : null,
    chartSvg, tip);
  const thisMonth = new Date().toISOString().slice(0, 7);
  const show = (evt) => {
    const rect = chartSvg.getBoundingClientRect();
    const px = ((evt.clientX - rect.left) / rect.width) * W;
    const i = Math.max(0, Math.min(months.length - 1, Math.floor((px - L) / slot)));
    band.setAttribute("x", L + slot * i); band.setAttribute("visibility", "visible");
    tip.replaceChildren(
      h("div", { class: "t" }, monthName(months[i], true), months[i] === thisMonth ? h("span", { class: "muted" }, " (so far)") : null),
      rows.map((r) => h("div", { class: "r" }, h("span", {}, h("span", { class: `swatch ${artClass(r.art)}` }), r.name), h("b", {}, fmtNum(r.values[i])))),
      rows.length > 1 ? h("div", { class: "r total" }, h("span", {}, "Total"), h("b", {}, fmtNum(totals[i]))) : null);
    tip.hidden = false;
    const bx = box.getBoundingClientRect();
    tip.style.left = `${Math.max(8, Math.min(evt.clientX - bx.left + 16, bx.width - tip.offsetWidth - 8))}px`;
    tip.style.top = `${Math.max(8, evt.clientY - bx.top - tip.offsetHeight - 12)}px`;
  };
  const hide = () => { tip.hidden = true; band.setAttribute("visibility", "hidden"); };
  hit.addEventListener("pointermove", show);
  hit.addEventListener("pointerdown", show);
  hit.addEventListener("pointerleave", hide);
  return [box,
    h("details", { class: "data" }, h("summary", {}, "Show as a table"),
      table(["Month", ...rows.map((r) => r.name), ...(rows.length > 1 ? ["Total"] : [])],
        [...months].reverse().map((m, n) => {
          const i = months.length - 1 - n;
          return [monthName(m, true), ...rows.map((r) => fmtNum(r.values[i])), ...(rows.length > 1 ? [h("b", {}, fmtNum(totals[i]))] : [])];
        }), ""))];
}

const fmtShort = (n) => (n >= 1e6 ? `${(n / 1e6).toFixed(n >= 1e8 ? 0 : 1)}M` : n >= 1e4 ? `${Math.round(n / 1e3)}K` : fmtNum(n));
const pctNum = (r) => { const n = (r.win || 0) + (r.loss || 0) + (r.draw || 0); return n ? Math.round((100 * r.win) / n) : null; };
const tile = (big, label, small, cls) => h("div", { class: cls || null },
  h("span", { class: `big${cls === "feature" ? " gold" : ""}` }, big), h("span", {}, label), small ? h("span", { class: "small" }, small) : null);

function winBar(r) {
  const n = (r.win || 0) + (r.loss || 0) + (r.draw || 0);
  if (!n) return null;
  const bar = h("div", { class: "winbar", role: "img", "aria-label": `${r.win} won, ${r.loss} lost, ${r.draw} drawn` });
  for (const [cls, v] of [["w", r.win], ["l", r.loss], ["d", r.draw]]) {
    if (!v) continue;
    const seg = h("span", { class: cls });
    seg.style.flex = `${v} 1 0`;  // set through the CSSOM: the CSP allows this, not inline style attributes
    bar.append(seg);
  }
  return bar;
}

// A highlight held by a member: the value, what it is, and who (linked to their page).
function memberTile(p, value, label, detail) {
  if (!p) return null;
  return h("div", { class: "member" },
    h("span", { class: "big" }, value(p)),
    h("span", {}, label),
    h("span", { class: "who" }, p.player_id ? playerLink(p.player_id, p.name) : p.name,
      p.corporation_name ? h("span", { class: "muted" }, ` · ${p.corporation_name}`) : null),
    h("span", { class: "small" }, detail(p)));
}

function teamCards(teams) {
  const played = (teams || []).filter((t) => t.played);
  if (!played.length) return null;
  return h("div", { class: "teams" }, played.map((t) => h("div", { class: "team" },
    h("span", { class: "pct" }, `${pctNum(t)}%`),
    h("span", { class: "name" }, t.name),
    h("span", { class: "meta" }, `${t.win}–${t.loss}–${t.draw} · ${t.played} White Stars · best streak ${t.best_streak}`),
    winBar(t))));
}

const corpLink = (id, name) => h("a", { href: `#/corp/${id}` }, name);
const playerLink = (id, name) => h("a", { href: `#/player/${id}` }, name);
// A White Star match page, when we have the corp channel's record of it.
const matchHref = (wid, cid) => (HEX64.test(wid || "") && HEX64.test(cid || "") ? `#/whitestar/${wid}/${cid}` : null);
const matchLink = (wid, cid, text) => { const href = matchHref(wid, cid); return href ? h("a", { href }, text) : text; };
const resultBadge = (r) => h("span", { class: `badge ${r}` }, r.toUpperCase());

// The corp's recent White Stars, with a button that loads its whole history, by year.
function wsHistory(id, recent, rec, teams) {
  const names = Object.fromEntries((teams || []).map((t) => [t.team, t.name]));
  const total = (rec.win || 0) + (rec.loss || 0) + (rec.draw || 0);
  const box = h("div", {}, wsTable(recent, true, names));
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
        wsTable(rows, true, names));
    }));
  });
  return [box, btn];
}

function wsTable(rows, perspective, teamNames) {
  // Results from the corp's own channel also carry XP gained and who played.
  const withXp = rows.some((w) => w.xp_gained !== null && w.xp_gained !== undefined);
  const withTeam = perspective && teamNames && rows.some((w) => w.team);
  const head = perspective ? ["Ended", "Result", "Score", "Opponent"] : ["Ended", "Corporation", "Score", "Opponent"];
  if (withTeam) head.splice(1, 0, "Team");
  return table(
    withXp ? [...head, "XP", "Players"] : head,
    rows.map((w) => {
      const linked = w.source === "channel" || w.source === undefined;
      const cells = [
        fmtDay(w.ended_at),
        perspective ? resultBadge(w.result) : w.corporation_name,
        `${w.score} – ${w.opponent_score}`,
        linked ? matchLink(w.match_id, w.corporation_id, w.opponent_name) : w.opponent_name,
      ];
      if (withTeam) cells.splice(1, 0, w.team ? h("span", { class: "badge team" }, teamNames[w.team] || w.team) : "–");
      if (withXp) {
        const names = w.participants || [];
        cells.push(w.xp_gained ? `+${fmtNum(w.xp_gained)}` : "–",
          names.length ? h("span", { title: names.join(", ") }, String(names.length)) : "–");
      }
      return cells;
    }),
    "No White Stars recorded yet.");
}

// The home page's "now" lines for a corp: White Stars in progress, then its Quantum Star
// (a flare-up on now, or when the next one is due).
function homeNow(c) {
  const live = [...(c.live_whitestars || [])].sort((a, b) => String(a.scheduled_end).localeCompare(String(b.scheduled_end)));
  const q = c.quantum_star;
  const now = Date.now();
  const flaring = q && q.in_flareup && q.current_flareup_end && new Date(q.current_flareup_end) > now;
  return h("div", { class: "corp-now" },
    live.length
      ? live.map((w) => h("div", { class: "corp-now-row" },
          h("span", { class: "badge running" }, ((c.teams || []).find((t) => t.team === w.team) || {}).name || "White Star"),
          h("span", {}, " vs ", matchLink(w.white_star_id, c.corporation_id, w.opponent.name)),
          h("span", { class: "muted", title: fmtDate(w.scheduled_end) }, ` · ends ${fmtRelative(w.scheduled_end)}`)))
      : h("div", { class: "corp-now-row muted" }, "No White Star running"),
    q
      ? flaring
        ? h("div", { class: "corp-now-row" }, h("span", { class: "badge flare" }, "Quantum Star"),
            h("span", {}, " flare-up on, ends "), countdown(q.current_flareup_end, "now"))
        : q.next_flareup_start && new Date(q.next_flareup_start) - now < 24 * 3600 * 1000
          ? h("div", { class: "corp-now-row qs-soon" }, h("span", { class: "badge soon" }, "⚠ Quantum Star"),
              h("span", {}, " flare-up in under 24 hours: "), h("b", {}, countdown(q.next_flareup_start, "due now")),
              h("span", { class: "muted" }, ` · ${fmtDate(q.next_flareup_start)}`))
        : q.next_flareup_start
          ? h("div", { class: "corp-now-row" }, h("span", { class: "badge qs" }, "Quantum Star"),
              h("span", {}, " next flare-up "), countdown(q.next_flareup_start, "due now"),
              h("span", { class: "muted" }, ` · ${fmtDate(q.next_flareup_start)}`))
          : h("div", { class: "corp-now-row muted" }, "Quantum Star: no flare-up scheduled")
      : null);
}

async function viewHome() {
  const [ov, all] = await Promise.all([api("/api/overview"), api("/api/corps")]);
  const corps = ov ? ov.corps : [];
  const titans = corps[0];
  const kronos = titans && titans.teams.find((t) => t.team === "A" && t.played);
  const ws = titans ? titans.white_stars : null;
  const rsRuns = corps.reduce((t, c) => t + (c.red_stars.runs || 0), 0);
  const rsDark = corps.reduce((t, c) => t + (c.red_stars.dark || 0), 0);
  const bestRun = corps.map((c) => ({ c, b: c.red_stars.best })).filter((x) => x.b).sort((a, b) => b.b.points - a.b.points)[0];
  const place = ov && ov.best_event_place;
  const placeCorp = place && corps.find((c) => c.corporation_id === place.corporation_id);
  const mh = ov && ov.members;
  const others = (all ? all.corporations : []).filter((c) => !corps.some((f) => f.corporation_id === c.corporation_id));
  return [
    h("h1", { class: "sr-only" }, "Corporations"),
    h("section", { class: "hero" },
      h("div", { class: "hero-inner" },
        h("img", { src: "/assets/ws-brand.png", alt: "", width: 120, height: 120 }),
        h("div", {},
          h("div", { class: "hero-h", "aria-hidden": "true" }, "Titans ", h("span", {}, "Star Hub")),
          h("p", {}, "White Star & Red Star command"),
          h("div", { class: "rule" }),
          h("p", { class: "muted" }, "Titans o Terror · Three Kitties · Nebulae Traders · Raptor Armada")))),
    corps.length
      ? [h("h2", {}, "Our corporations"),
         h("ul", { class: "corp-tiles" }, corps.map((c) => {
           const r = c.white_stars;
           return h("li", { class: `corp-tile ${artClass(c.art)}` },
             h("div", { class: "corp-tile-head" }, emblem(c.art, 52),
               h("div", {}, corpLink(c.corporation_id, c.name),
                 c.level !== null && c.level !== undefined ? h("div", { class: "muted" }, `Level ${c.level}`) : null)),
             h("div", { class: "corp-tile-row" }, h("span", {}, "White Stars"), h("b", {}, `${r.win}–${r.loss}–${r.draw}${r.played ? ` · ${pctNum(r)}%` : ""}`)),
             winBar(r),
             c.recent.length
               ? h("div", { class: "form", title: "Last White Stars, newest first" }, c.recent.map((x) => h("span", { class: `badge ${x}` }, x[0].toUpperCase())))
               : null,
             h("div", { class: "corp-tile-row" }, h("span", {}, "Red Stars"), h("b", {}, fmtNum(c.red_stars.runs || 0))),
             homeNow(c));
         }))]
      : h("p", { class: "muted" }, "No corporations yet."),
    titans
      ? [h("h2", {}, "Highlights"),
         h("div", { class: "stats" },
           kronos ? tile(`${pctNum(kronos)}%`, "Kronos win rate", `${kronos.win}–${kronos.loss}–${kronos.draw} in ${kronos.played} White Stars`, "feature") : null,
           ws && ws.played ? tile(`${ws.win}–${ws.loss}–${ws.draw}`, "Titans White Stars", `${pctNum(ws)}% won · ${ws.played} played`) : null,
           ws && ws.best_streak ? tile(`${ws.best_streak}`, "Longest Titans win streak", "White Stars in a row") : null,
           ws && ws.biggest_win ? tile(`${ws.biggest_win.score}–${ws.biggest_win.opponent_score}`, "Biggest White Star win", `vs ${ws.biggest_win.opponent_name}`) : null,
           rsRuns ? tile(fmtNum(rsRuns), "Red Stars run", `${fmtNum(rsDark)} of them dark (${Math.round((100 * rsDark) / rsRuns)}%)`) : null,
           titans.red_stars.event_points ? tile(fmtShort(titans.red_stars.event_points), "Titans RSE points", "all seasons") : null,
           place ? tile(`#${place.place}`, "Best Red Star Event place", `${placeCorp ? placeCorp.name : ""}, season ${place.season}`) : null,
           ov.top10_finishes ? tile(fmtNum(ov.top10_finishes), "Top-10 RSE finishes", "across our corps") : null,
           bestRun ? tile(fmtNum(bestRun.b.points), "Best single run", `${bestRun.b.label} · ${bestRun.c.name}`) : null)]
      : null,
    mh && Object.values(mh).some(Boolean)
      ? [h("h2", {}, "Member highlights"),
         h("div", { class: "stats members" },
           memberTile(mh.most_white_stars, (p) => fmtNum(p.played), "Most White Stars", (p) => `${p.win} won`),
           memberTile(mh.longest_win_streak, (p) => fmtNum(p.best_streak), "Longest White Star win streak", () => "wins in a row"),
           memberTile(mh.best_win_rate, (p) => `${p.pct}%`, "Best White Star win rate", (p) => `${p.win} of ${p.played} won (20+ played)`),
           memberTile(mh.most_rse_points, (p) => fmtShort(p.points), "Most RSE points", () => "all seasons"),
           memberTile(mh.most_red_stars, (p) => fmtNum(p.total_runs), "Most Red Stars run", () => "tracked runs"))]
      : null,

    corps.length
      ? [h("h2", {}, "Red Stars per month"),
         monthlyChart(corps.map((c) => ({ name: c.name, art: c.art, byMonth: c.red_stars.by_month })), "Red Stars run each month by corporation"),
         h("p", { class: "muted chart-note" }, "Counted from our Discord webhook channel. The current month is still in progress.")]
      : null,
    others.length
      ? [h("h2", {}, "Other corporations"),
         h("details", {}, h("summary", { class: "muted" }, `${others.length} other corporations we've met`),
           h("ul", { class: "cards" }, others.map((c) => h("li", {}, corpLink(c.corporation_id, c.name)))))]
      : null,
  ];
}

async function viewCorp(id) {
  const data = await api(`/api/corps/${id}`);
  if (!data) return [h("h1", {}, "Corporation not found")];
  const c = data.corporation;
  const rec = c.white_star_record || {};
  const active = (data.live_whitestars || []).filter((w) => !w.ended);
  const progression = data.progression || [];
  const rs = data.red_stars;
  return [
    h("div", { class: "page-head" }, emblem(data.art, 64), h("h1", {}, c.name)),
    h("div", { class: "stats" },
      h("div", { title: c.white_star_source === "channel" ? "From the corp's own Discord channel and records: every White Star" : "From the public match feed: about the last month" },
        h("span", { class: "big" }, `${rec.win || 0}–${rec.loss || 0}–${rec.draw || 0}`),
        h("span", {}, c.white_star_source === "channel" ? "White Stars W–L–D" : "White Stars W–L–D (last ~30 days)"),
        pctNum(rec) !== null ? h("span", { class: "small" }, `${pctNum(rec)}% won`) : null),
      c.white_star_xp ? tile(fmtNum(c.white_star_xp), "White Star XP gained") : null,
      c.level !== null && c.level !== undefined ? h("div", { title: `as of ${fmtDay(c.level_as_of)}` },
        h("span", { class: "big" }, `L${c.level}`), h("span", {}, `${fmtNum(c.xp)} XP`)) : null,
      rs ? tile(fmtNum(rs.runs), "Red Stars run", `${fmtNum(rs.dark)} dark`) : null,
      rs && rs.event_points ? tile(fmtShort(rs.event_points), "RSE points", "all seasons") : null,
      h("div", {}, h("span", { class: "big" }, data.members.length), h("span", {}, "Members tracked"))),
    teamCards(data.teams) ? [h("h2", {}, "White Star teams"), teamCards(data.teams)] : null,
    h("h2", {}, "White Stars in progress"),
    liveTable(active, true),
    h("h2", {}, "White Star results"),
    wsHistory(id, data.whitestars, rec, data.teams),
    data.quantum_star
      ? [h("h2", {}, "Quantum Star"),
         data.quantum_star.status ? h("ul", { class: "corp-tiles" }, qsCard(data.quantum_star.status)) : null,
         h("h3", { class: "sub" }, "Flare-ups"),
         flareupTable(id, data.quantum_star.flareups),
         h("h3", { class: "sub" }, "Recent activity"),
         qsActivity(data.quantum_star.events, false)]
      : null,
    rs && rs.by_month && Object.keys(rs.by_month).length
      ? [h("h2", {}, "Red Stars per month"), monthlyChart([{ name: c.name, art: data.art, byMonth: rs.by_month }], `Red Stars run each month by ${c.name}`)]
      : null,
    h("h2", {}, "Recent Red Stars"),
    table(["Started", "Star", "Players", "Duration", "Points"],
      data.runs.map((r) => [
        fmtDate(r.started_at || r.ended_at),
        h("span", { class: r.dark ? "badge dark" : "badge" }, r.label),
        h("span", {}, r.players.map((p, i) => [i ? ", " : "", playerLink(p.player_id, p.name)])),
        r.status === "running" ? h("span", { class: "badge running" }, "running") : fmtDur(r.duration_s),
        fmtNum(r.points),
      ]), "No Red Stars recorded yet."),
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
    h("p", {}, "Corporation: ", corpLink(p.corporation_id, p.corporation_name || "view"), ` · ${fmtNum(p.total_runs)} Red Stars tracked`,
      p.solo_runs || p.shared_runs ? ` · ${fmtNum(p.solo_runs)} run solo (${Math.round((100 * p.solo_runs) / (p.solo_runs + p.shared_runs))}%)` : ""),
    playerWhiteStars(data.white_stars, data.ws_combat),
    playerModules(data.ws_modules),
    playerQuantum(data.quantum),
    h("h2", {}, "Red Stars"),
    table(["Star", "Runs", "Solo", "Avg time", "Avg points", "Best"],
      levels.map(([label, s]) => [label, fmtNum(s.runs),
        s.solo_runs || s.shared_runs ? h("span", { title: `${s.solo_runs} of ${s.solo_runs + s.shared_runs} run alone` }, fmtNum(s.solo_runs)) : "–",
        fmtDur(s.avg_duration_s), fmtNum(s.avg_points), fmtNum(s.best_points)]),
      "No completed Red Stars yet."),
    h("h2", {}, "Red Star Event points"),
    table(["Season", "Event", "Corporation", "Points", "Runs"],
      (data.red_star_events || []).map((e) => [playerSeasonText(e), eventLink({ event: e.event, ends: addDay(e.event) }), e.corporation_name || "–", h("b", {}, fmtNum(e.points)), fmtNum(e.runs)]),
      "No Red Star Event points recorded."),
  ];
}

// A member's Quantum Star record: each flare-up they flew, and totals.
function playerQuantum(q) {
  if (!q || !q.flareups.length) return null;
  const t = q.totals;
  const n = (v) => (v ? fmtNum(v) : "–");
  const ended = q.flareups.filter((f) => f.status === "ended").length;
  return [
    h("h2", {}, "Quantum Stars"),
    h("div", { class: "stats" },
      h("div", {}, h("span", { class: "big" }, fmtNum(t.flareups)), h("span", {}, "Flare-ups")),
      h("div", {}, h("span", { class: "big" }, ended ? `${fmtNum(t.defeated)}` : "–"), h("span", {}, "Bases defeated")),
      h("div", {}, h("span", { class: "big" }, fmtNum(t.boosted)), h("span", {}, "Ice planet boosts")),
      h("div", {}, h("span", { class: "big" }, fmtNum(t.shipments)), h("span", {}, "Red planet shipments")),
      h("div", {}, h("span", { class: "big" }, fmtNum(t.credits)), h("span", {}, "Red planet credits")),
      h("div", {}, h("span", { class: "big" }, t.rushed_hours ? `${fmtNum(t.rushed_hours)}h` : "–"), h("span", {}, "Hours rushed"))),
    table(["Flare-up", "Base", "Ice planet boosts", "Red planet shipments", "Credits", "Made quantum", "Picked up", "Dropped", "Rushed"],
      q.flareups.map((f) => [
        h("a", { href: `#/flareup/${f.corporation_id}/${f.id}` }, fmtDate(f.end)),
        f.status === "running" && f.base === "standing" ? h("span", { class: "base standing" }, "🛡️ Still to defeat")
          : h("span", { class: `base ${f.base}` }, BASE_LABEL[f.base] === BASE_LABEL.standing ? "🛡️ Not defeated" : BASE_LABEL[f.base] || "–"),
        n(f.boosted), n(f.shipments), n(f.credits), n(f.made_quantum), n(f.picked_up), n(f.dropped),
        f.rushed_hours ? `${f.rushed_hours}h` : "–"]),
      ""),
    h("p", { class: "muted small" }, "Bases, boosts and shipments are counted from Dec 19, 2026, when the game began posting them."),
  ];
}

// Module categories, each with an original symbol (not the game's artwork) and color.
const MODULE_KINDS = {
  weapon: { label: "Weapon", color: "#ff6b6b", path: "M8 1.5v3M8 11.5v3M1.5 8h3M11.5 8h3", circle: true },
  shield: { label: "Shield", color: "#5fa8ff", path: "M8 1.8 13.5 4v3.6c0 3.3-2.3 5.6-5.5 6.6C4.8 13.2 2.5 10.9 2.5 7.6V4z" },
  support: { label: "Support", color: "#6fd16f", path: "M9.2 1.5 3.8 9h3.8l-1 5.5L12.2 7H8.4z", fill: true },
  drone: { label: "Drone", color: "#ff9a3c", path: "M6 6l4 4M10 6l-4 4", rotors: true },
  trade: { label: "Trade", color: "#f5d142", path: "M2.5 5 8 2.5 13.5 5v6L8 13.5 2.5 11zM2.5 5 8 7.5 13.5 5M8 7.5v6" },
  mining: { label: "Mining", color: "#ff7eb6", path: "M2.5 5.5C5 2.5 11 2.5 13.5 5.5M8 3.6v10.4" },
  other: { label: "Module", color: "#9aa3ad", path: "", dot: true },
};
const MODULE_GROUPS = {
  weapon: ["MassBattery", "Battery", "WeakBattery", "Laser", "DualLaser", "Barrage", "DartLauncher", "ChainRay", "PlayerRocketLauncher", "RocketLauncher"],
  trade: ["TransportCapacity", "CargoBayExtension", "ShipmentComputer", "TradeBoost", "Rush", "TradeBurst", "ShipmentDrone", "Offload", "ShipmentBeam", "Entrust", "Dispatch", "Recall", "RelicDrone"],
  mining: ["MiningBoost", "MassMining", "HydrogenBayExtension", "Enrich", "RemoteMining", "HydrogenUpload", "MiningUnity", "Crunch", "Genesis", "HydroRocket", "HydrogenRocket", "MiningDrone", "HydroReplicator"],
  support: ["EMP", "Teleport", "RedStarLifeExtender", "RemoteRepair", "TimeWarp", "Unity", "Sanctuary", "Stealth", "Fortify", "Impulse", "AlphaRocket", "DeltaRocket", "OmegaRocket", "Salvage", "Suppress", "Destiny", "Barrier", "Vengeance", "Leap", "Bond", "Suspend", "RemoteBomb", "DamageAmplifier", "LaserTurret", "ChainRayTurret"],
};
function moduleKind(name) {
  for (const [kind, names] of Object.entries(MODULE_GROUPS)) if (names.includes(name)) return kind;
  if (/Shield$/.test(name)) return "shield";
  if (/Drone$/.test(name)) return "drone";
  if (/Battery|Laser|Launcher/.test(name)) return "weapon";
  if (/Mining|Hydro/.test(name)) return "mining";
  return "other";
}
function moduleIcon(name) {
  const k = MODULE_KINDS[moduleKind(name)];
  const kids = [];
  if (k.circle) kids.push(svg("circle", { cx: 8, cy: 8, r: 4.2, fill: "none", stroke: k.color, "stroke-width": 1.5 }));
  if (k.rotors) for (const [x, y] of [[4, 4], [12, 4], [4, 12], [12, 12]]) kids.push(svg("circle", { cx: x, cy: y, r: 2.2, fill: "none", stroke: k.color, "stroke-width": 1.4 }));
  if (k.dot) kids.push(svg("circle", { cx: 8, cy: 8, r: 3, fill: k.color }));
  if (k.path) kids.push(svg("path", { d: k.path, fill: k.fill ? k.color : "none", stroke: k.color, "stroke-width": 1.5, "stroke-linejoin": "round", "stroke-linecap": "round" }));
  const icon = svg("svg", { viewBox: "0 0 16 16", width: 14, height: 14, "aria-hidden": "true" }, ...kids);
  return h("span", { class: "mod-icon", title: k.label, style: `--mod: ${k.color}` }, icon);
}
const moduleLabel = (name) => h("span", { class: "mod" }, moduleIcon(name), moduleName(name));

// "ChainRayDrone" -> "Chain Ray Drone"
const moduleName = (n) => String(n).replace(/^Player(?=[A-Z])/, "").replace(/([a-z])([A-Z0-9])/g, "$1 $2").replace(/([A-Z])([A-Z][a-z])/g, "$1 $2");

function playerModules(m) {
  if (!m || !m.modules.length) return null;
  const ships = [...new Set(m.modules.map((r) => r.ship))];
  return [
    h("h2", {}, "White Star modules"),
    h("p", { class: "muted" },
      `From their ships in ${fmtNum(m.ships_seen)} White Star trip${m.ships_seen === 1 ? "" : "s"} since ${fmtDay(m.since)}: `,
      "the modules fitted most often (times = White Stars fitted), and the level last seen."),
    ships.map((ship) => [
      h("h3", { class: "sub" }, moduleName(ship)),
      table(["Module", "White Stars fitted", "Last level", "Quantum"],
        m.modules.filter((r) => r.ship === ship).map((r) => [
          moduleLabel(r.module), fmtNum(r.times), h("b", { title: `Seen ${fmtDate(r.at)}` }, String(r.level)),
          r.quantum ? `${r.quantum} ${r.quantum_level}` : h("span", { class: "muted" }, "–")]),
        ""),
    ]),
  ];
}

function playerWhiteStars(ws, combat) {
  if (!ws) return null;
  const r = ws.record;
  const c = combat || { kills: 0, kills_by: {}, relics: 0, points: 0, lost: 0, matches: {} };
  const byType = Object.entries(c.kills_by || {}).sort((a, b) => b[1] - a[1]).map(([k, n]) => `${n} ${k.toLowerCase()}${n === 1 ? "" : "s"}`).join(" · ");
  const per = (m) => (c.matches || {})[m.white_star_id];
  return [
    h("h2", {}, "White Stars"),
    ws.matches.length || combat
      ? h("div", { class: "stats" },
          h("div", {}, h("span", { class: "big" }, wldText(r)), h("span", {}, "Won–lost–drawn")),
          h("div", {}, h("span", { class: "big" }, winPct(r)), h("span", {}, "Won")),
          h("div", {}, h("span", { class: "big gold" }, fmtNum(c.points)), h("span", {}, "Total points"),
            h("span", { class: "small" }, `${fmtNum(c.relics)} relic${c.relics === 1 ? "" : "s"} delivered`)),
          h("div", {}, h("span", { class: "big" }, fmtNum(c.kills)), h("span", {}, "Ship kills"),
            byType ? h("span", { class: "small" }, byType) : null),
          h("div", {}, h("span", { class: "big" }, fmtNum(c.lost)), h("span", {}, "Ships lost")))
      : null,
    table(["Ended", "Corporation", "Opponent", "Score", "Result", "Points", "Kills"],
      ws.matches.map((m) => [
        m.ended_at ? fmtDay(m.ended_at) : h("span", { class: "muted", title: "From the tracking sheet; no date was recorded" }, m.period || "–"),
        m.corporation_name || "–", matchLink(m.white_star_id, m.corporation_id, m.opponent_name),
        `${m.score}–${m.opponent_score}`, resultBadge(m.result),
        per(m) ? fmtNum(per(m).points) : "–", per(m) ? fmtNum(per(m).kills) : "–"]),
      "No White Stars recorded for this player."),
    combat ? h("p", { class: "muted small" }, "Points and kills come from the game's posts in the corp channel, so matches from before the bot began reading them show –. Points are credited to the transport that delivered the relics.") : null,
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
  // Every White Star the corp is in (most run two at once), soonest to end first.
  const live = [...f.active].sort((a, b) => String(a.scheduled_end).localeCompare(String(b.scheduled_end)));
  return h("li", { class: "corp-card" },
    h("div", { class: "corp-card-head" },
      corpLink(c.corporation_id, c.name),
      c.level !== null && c.level !== undefined ? h("span", { class: "badge" }, `L${c.level}`) : null),
    h("div", { class: "corp-card-record", title: c.white_star_source === "channel" ? "All time, from the corp's channel" : "Last ~30 days, from the public feed" },
      `${rec.win || 0}W · ${rec.loss || 0}L · ${rec.draw || 0}D`),
    live.length
      ? live.map((w) => h("div", { class: "corp-card-live" },
          h("span", { class: "badge running" }, "In White Star"), " vs ", matchLink(w.white_star_id, c.corporation_id, w.opponent.name), " ",
          w.opponent.level !== null && w.opponent.level !== undefined ? `(L${w.opponent.level}) ` : "",
          h("span", { class: "muted", title: fmtDate(w.scheduled_end) }, `ends ${fmtRelative(w.scheduled_end)}`)))
      : h("div", { class: "corp-card-live muted" }, "Not in a White Star"),
    f.recent.length
      ? h("div", { class: "corp-card-recent", title: "Last White Stars, newest first" },
          f.recent.map((w) => h("span", {
            class: `badge ${w.result}`,
            title: `${fmtDay(w.ended_at)}: ${w.score}–${w.opponent_score} vs ${w.opponent_name}`,
          }, w.result[0].toUpperCase())))
      : null);
}

const activityLabel = (kind) => {
  const [type, role] = kind.split(":");
  if (type === "WhiteStarShipDestroyed") return role === "LastDamagedBy" ? "Kills" : "Ships lost";
  return `${splitWords(type.replace(/^WhiteStar/, ""))}${role && role !== "Player" ? ` (${splitWords(role)})` : ""}`;
};

function wsMembersTable(data) {
  const players = data ? data.players : [];
  const killTypes = data ? data.kill_types || [] : [];
  const teams = data ? data.team_names : [];
  const c = (p) => p.combat || {};
  const stat = (label, get) => ({ label, cell: (p) => fmtNum(get(p) || 0), sort: (p) => get(p) || null, desc: true });
  const MIN_FOR_RATE = 10;
  return [
    h("p", { class: "muted" }, `${fmtNum(players.length)} members who have played a White Star for our corps. Click a heading to sort. Win % sorts members with ${MIN_FOR_RATE}+ White Stars. Kills count from Dec 17, 2026, when the game began naming who destroyed each ship; relics go to the transport that warped out as they were delivered.`),
    sortableTable("ws-members", [
      { label: "Player", cell: (p) => playerLink(p.player_id, p.name), sort: (p) => p.name },
      { label: "Corporation", cell: (p) => p.corporation_name || "–", sort: (p) => corpRank(p.corporation_name) },
      { label: "Played", cell: (p) => fmtNum(p.played), sort: (p) => p.played, desc: true },
      { label: "W–L–D", cell: (p) => `${p.win}–${p.loss}–${p.draw}`, sort: (p) => p.win, desc: true },
      { label: "Win %", cell: (p) => `${pctNum(p)}%`, sort: (p) => (p.played >= MIN_FOR_RATE ? p.win / p.played : null), desc: true },
      { label: "Best streak", cell: (p) => fmtNum(p.best_streak), sort: (p) => p.best_streak, desc: true },
      { label: "Current streak", cell: (p) => (p.streak ? h("span", { class: "badge win" }, `${p.streak}W`) : "–"), sort: (p) => p.streak || null, desc: true },
      ...teams.map((t) => ({ label: t, cell: (p) => (p.teams[t] ? fmtNum(p.teams[t]) : "–"), sort: (p) => p.teams[t] || null, desc: true })),
      ...killTypes.map((t) => stat(`${t} kills`, (p) => (c(p).kills_by || {})[t])),
      stat("Total kills", (p) => c(p).kills),
      stat("Relics", (p) => c(p).relics),
      stat("Ships lost", (p) => c(p).lost),
      { label: "Last White Star", cell: (p) => (p.last_played ? fmtDay(p.last_played) : "–"), sort: (p) => p.last_played, desc: true },
    ], players, "No member White Stars yet.", { col: 2, dir: -1 }),
  ];
}

// ---- One White Star match ---------------------------------------------------------------
const shipText = (d) => `${splitWords(String(d.ShipType || "ship"))}${d.ShipLevel ? ` L${d.ShipLevel}` : ""}`;
function matchPost(e, credits) {
  const d = e.details || {};
  const who = (role) => (e.players || []).find((p) => p.role === role);
  const pl = (p, fallback) => (p ? playerLink(p.player_id, p.name) : fallback);
  const owner = who("Player"), hit = who("LastDamagedBy");
  if (e.event_type === "WhiteStarShipDestroyed") {
    return d.IsOurShip
      ? ["💥 ", h("b", {}, pl(owner, "One of ours")), `'s ${shipText(d)} destroyed`, hit ? [" by ", pl(hit)] : ""]
      : ["🎯 ", hit ? [h("b", {}, pl(hit)), " destroyed "] : "Destroyed ", pl(owner, "an enemy"), `'s ${shipText(d)}`];
  }
  if (e.event_type === "WhiteStarShipWarpedIn") {
    return ["🛬 ", d.IsOurShip ? h("b", {}, pl(owner, "One of ours")) : ["Enemy ", pl(owner, "?")], `'s ${shipText(d)} warped in`,
      (e.modules || []).length ? h("span", { class: "mod-list" }, " · ", e.modules.map((x) => h("span", { class: "mod" }, moduleIcon(x.name), h("span", { class: "muted" }, `${moduleName(x.name)} ${x.level}`)))) : ""];
  }
  if (e.event_type === "WhiteStarShipWarpedOut") {
    return ["🌀 ", d.IsOurShip ? h("b", {}, pl(owner, "One of ours")) : ["Enemy ", pl(owner, "?")], `'s ${shipText(d)} warped out`];
  }
  if (e.event_type === "WhiteStarRelicDelivered") {
    const credit = (credits || []).find((c) => c.at === e.at && c.player);
    return ["🔷 ", credit ? [h("b", {}, pl(credit.player)), ` delivered ${credit.relics} relic${credit.relics === 1 ? "" : "s"}${credit.points ? ` (+${credit.points})` : ""}`] : "Relic delivered", e.our_score !== undefined ? ` · score ${e.our_score} – ${e.opponent_score}` : "",
      d.OurRelicsDelivered !== undefined ? h("span", { class: "muted" }, ` (relics ${d.OurRelicsDelivered} – ${d.OpponentRelicsDelivered})`) : ""];
  }
  return [splitWords(e.event_type.replace(/^WhiteStar/, ""))];
}

// "3" with the ship types under it: Battleship ×2 · Transport ×1
function shipCount(n, byShip, bold) {
  if (!n) return "0";
  const parts = Object.entries(byShip || {}).map(([s, k]) => `${moduleName(s)} ×${k}`);
  return h("div", {}, bold ? h("b", {}, String(n)) : String(n),
    parts.length ? h("div", { class: "muted small" }, parts.join(" · ")) : null);
}

// Who beat whom: our pilots down the side, enemy pilots across the top. The game credits the
// pilot who landed the final hit.
function battleGrid(m) {
  const g = m.grid || { kills: {}, losses: {} };
  const ourIds = m.players.map((p) => p.player_id).filter((id) => g.kills[id] || g.losses[id]);
  if (!ourIds.length) return null;
  const involved = new Set(ourIds.flatMap((id) => [...Object.keys(g.kills[id] || {}), ...Object.keys(g.losses[id] || {})]));
  const foes = m.enemies.filter((e) => involved.has(e.player_id));
  const ourName = Object.fromEntries(m.players.map((p) => [p.player_id, p.name]));
  const grid = (which, cls) => h("div", { class: "table-wrap" }, h("table", { class: "grid" },
    h("thead", {}, h("tr", {}, h("th", {}, ""), foes.map((e) => h("th", { class: "grid-foe" }, h("span", {}, playerLink(e.player_id, e.name)))))),
    h("tbody", {}, ourIds.filter((id) => Object.keys(g[which][id] || {}).length).map((id) => h("tr", {},
      h("th", {}, playerLink(id, ourName[id])),
      foes.map((e) => {
        const n = (g[which][id] || {})[e.player_id] || 0;
        return h("td", { class: n ? `grid-hit ${cls}` : "grid-empty" }, n ? String(n) : "·");
      }))))));
  const anyKills = ourIds.some((id) => Object.keys(g.kills[id] || {}).length);
  const anyLosses = ourIds.some((id) => Object.keys(g.losses[id] || {}).length);
  return [
    h("h2", {}, "Who beat whom"),
    h("p", { class: "muted small" }, "Ships destroyed, by the pilot who landed the final hit."),
    anyKills ? [h("h3", { class: "sub" }, "Our kills: enemy ships each of our pilots destroyed"), grid("kills", "good")] : null,
    anyLosses ? [h("h3", { class: "sub" }, "Our losses: who destroyed each of our pilots' ships"), grid("losses", "bad")] : null,
  ];
}

// ---- A running followed White Star, live: score, win chance, both sides' ships ----------------
const SHIP_SHORT = { Battleship: "BS", Transport: "TS", Miner: "MN" };
const SHIP_CLASS = { Battleship: "ship-bs", Transport: "ship-ts", Miner: "ship-mn" };

function shipChip(x, slot) {
  if (x.state === "none") return h("span", { class: "chip ship-none" }, slot === "battleship" ? "No battleship in" : "No support ship in");
  const tag = `${SHIP_SHORT[x.type] || x.type}${x.level ? x.level : ""}`;
  const cls = `chip ${SHIP_CLASS[x.type] || ""}`;
  if (x.state === "in") return h("span", { class: cls, title: `${x.type} in the star` }, tag);
  if (x.state === "gone") return h("span", { class: `${cls} ship-down` }, h("s", {}, tag), " 💀 out for the match");
  if (x.state === "out") return h("span", { class: `${cls} ship-down`, title: fmtDate(x.back) }, h("s", {}, tag), ` 💀 back ${fmtRelative(x.back)}`);
  return h("span", { class: `${cls} ship-idle`, title: "Back, but not put back in the star" }, tag, " · not back in");
}

function liveRoster(title, rows, cls) {
  return h("div", { class: `panel live-side ${cls}` },
    h("h3", {}, title),
    rows.length
      ? h("ul", { class: "live-roster" }, rows.map((r) => h("li", {},
          h("span", { class: "live-name" }, playerLink(r.player_id, r.name)),
          h("span", { class: "live-ships" }, shipChip(r.battleship, "battleship"), shipChip(r.support, "support")))))
      : h("p", { class: "muted" }, "Ships show once the live White Star file has them."));
}

function barFill(pct) {
  const fill = h("span", {});
  fill.style.width = `${pct}%`; // through the CSSOM: the site's CSP blocks inline style attributes
  return fill;
}

function liveSection(live, m) {
  const pct = Math.round(live.win_chance * 100);
  const rec = (r) => `${r[0]}–${r[1]}${r[2] ? `–${r[2]}` : ""}`;
  const ready = (r) => (r ? `${Math.round(r.ready * 100)}% · battleships ${r.bs}/${r.players} · support ${r.support}/${r.players}` : "–");
  const prep = new Date(live.battle_begins) > new Date();
  const us = m.team_name || "Us";
  return h("section", { class: "live", "aria-live": "polite" },
    h("h2", {}, h("span", { class: "badge running" }, "Live"), " Right now"),
    h("div", { class: "stats" },
      h("div", {}, h("span", { class: "big" }, `${live.score[0]}–${live.score[1]}`), h("span", {}, "Score")),
      h("div", {}, h("span", { class: "big" }, prep ? fmtRelative(live.battle_begins) : fmtRelative(live.end)), h("span", {}, prep ? "Battle begins" : "Ends")),
      h("div", {}, h("span", { class: "big gold" }, `${pct}%`), h("span", {}, "Win chance (a rough guess)"),
        h("div", { class: "winbar", role: "img", "aria-label": `Win chance ${pct}%` }, barFill(pct)))),
    h("p", { class: "small muted" },
      `Records: ${us} ${rec(live.record)} · ${m.opponent_name} ${rec(live.opponent_record)}`,
      live.avg_battleship !== null && live.opponent_avg_battleship !== null
        ? ` · Avg battleship: ${us} ${live.avg_battleship.toFixed(1)} · ${m.opponent_name} ${live.opponent_avg_battleship.toFixed(1)}` : ""),
    h("p", { class: "small muted" }, `Battle-ready: ${us} ${ready(live.ready)} · ${m.opponent_name} ${ready(live.opponent_ready)}`),
    h("div", { class: "live-grid" },
      liveRoster(`${us} · ${live.ours.length} pilots`, live.ours, "ours"),
      liveRoster(`${m.opponent_name} · ${live.theirs.length} pilots`, live.theirs, "theirs")),
    h("p", { class: "small muted" }, "Updates every minute. Battleship red, transport yellow, miner purple. The win chance weighs the score, time left, ships in the fight, levels and records."));
}

let liveTimer = null;
function keepLive(wid, cid, node, m) {
  clearTimeout(liveTimer);
  const here = location.hash;
  liveTimer = setTimeout(async () => {
    if (location.hash !== here || !node.isConnected) return;
    const data = await api(`/api/whitestars/${wid}/${cid}`);
    if (data && data.live) {
      const fresh = liveSection(data.live, data.match);
      node.replaceWith(fresh);
      keepLive(wid, cid, fresh, data.match);
    } else if (data) render(); // it just ended: show the final page
  }, 60000);
}

// ---- History and Charter: the corp's own posts from their Discord channels -------------------
// Discord's markdown, drawn as elements (never as HTML): headings, quotes, bullets, bold,
// italics, strike-through, code and https links.
function mdInline(text) {
  const out = [];
  const re = /(\*\*[^*]+\*\*|__[^_]+__|~~[^~]+~~|`[^`]+`|\*[^*\s][^*]*\*|(?<![\w])_[^_\s][^_]*_(?![\w])|https:\/\/[^\s<>()]+)/g;
  let last = 0;
  for (const m of text.matchAll(re)) {
    if (m.index > last) out.push(text.slice(last, m.index));
    const t = m[0];
    if (t.startsWith("**")) out.push(h("strong", {}, ...mdInline(t.slice(2, -2))));
    else if (t.startsWith("__")) out.push(h("strong", {}, ...mdInline(t.slice(2, -2))));
    else if (t.startsWith("~~")) out.push(h("s", {}, ...mdInline(t.slice(2, -2))));
    else if (t.startsWith("`")) out.push(h("code", {}, t.slice(1, -1)));
    else if (t.startsWith("https://")) out.push(h("span", { class: "lore-url" }, t)); // shown, not linked
    else out.push(h("em", {}, ...mdInline(t.slice(1, -1))));
    last = m.index + t.length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

function mdBlocks(text) {
  const out = [];
  let list = null;
  let para = [];
  const flush = () => {
    if (para.length) out.push(h("p", {}, ...para.flatMap((l, i) => (i ? [h("br"), ...mdInline(l)] : mdInline(l)))));
    para = [];
  };
  for (const raw of text.split("\n")) {
    const line = raw.trimEnd();
    const bullet = /^\s*(?:[-*•]|\d+[.)])\s+(.*)$/.exec(line);
    if (bullet) {
      flush();
      if (!list) { list = h("ul", {}); out.push(list); }
      list.append(h("li", {}, ...mdInline(bullet[1].replace(/\s*•\s*$/, ""))));
      continue;
    }
    list = null;
    const head = /^(#{1,3})\s+(.*)$/.exec(line);
    if (head) { flush(); out.push(h(head[1].length === 1 ? "h3" : "h4", {}, ...mdInline(head[2]))); continue; }
    if (/^-#\s+/.test(line)) { flush(); out.push(h("p", { class: "small muted" }, ...mdInline(line.replace(/^-#\s+/, "")))); continue; }
    if (/^>\s?/.test(line)) { flush(); out.push(h("blockquote", {}, ...mdInline(line.replace(/^>\s?/, "")))); continue; }
    if (!line.trim()) { flush(); continue; }
    para.push(line);
  }
  flush();
  return out;
}

const LORE = {
  history: { title: "History", intro: "The story of Ƭitans Ф ᴛɛʀʀօƦ, told by its First Officers: each one's report from their term, newest first." },
  charter: { title: "Charter", intro: "How the corp is run: the charter all Titans agree to, and its amendments as voted by the Council of the Four Horsemen." },
};

async function viewLore(page) {
  const data = await api(`/api/pages/${page}`);
  const meta = LORE[page];
  const tabs = h("nav", { class: "subtabs", "aria-label": "About" }, ["history", "charter"].map((p) =>
    h("a", { href: `#/about/${p}`, class: p === page ? "on" : "", "aria-current": p === page ? "page" : null }, LORE[p].title)));
  if (!data || !data.entries.length) return [tabs, h("h1", {}, meta.title), h("p", { class: "muted" }, "Not loaded yet: the bot reads it from Discord every few hours.")];

  // The charter reads top to bottom: the charter first, then each amendment in order.
  const list = page === "charter" ? [...data.entries].reverse() : data.entries;
  return [
    tabs,
    h("h1", {}, meta.title),
    h("p", { class: "muted" }, meta.intro),
    page === "history"
      ? h("nav", { class: "lore-toc", "aria-label": "Entries" }, h("ol", {}, list.map((e, i) => {
          const a = h("a", { href: `#/about/${page}` }, e.title);
          a.addEventListener("click", (ev) => {
            ev.preventDefault();
            document.getElementById(`lore-${i}`).scrollIntoView({ behavior: "smooth" });
          });
          return h("li", {}, a, " ", h("span", { class: "muted small" }, fmtDay(e.at)));
        })))
      : null,
    list.map((e, i) => h("article", { class: "panel lore-entry", id: `lore-${i}` },
      h("h2", {}, e.title),
      h("p", { class: "muted small" }, `Posted ${fmtDay(e.at)}`),
      // The first line is the heading, unless it was too long and the heading is cut from it.
      e.posts.map((p, j) => h("div", { class: "lore-post" }, mdBlocks(j === 0 && e.whole ? p.split("\n").slice(1).join("\n") : p))))),
    h("p", { class: "muted small" }, `Copied from the corp's Discord ${page} channel${data.updated ? `, last read ${fmtRelative(data.updated)}` : ""}.`),
  ];
}

async function viewMatch(wid, cid) {
  const data = await api(`/api/whitestars/${wid}/${cid}`);
  if (!data) return [h("h1", {}, "White Star not found"), h("p", { class: "muted" }, "Only White Stars posted in our corps' channels have a match page.")];
  const m = data.match;
  const done = Boolean(m.ended_at);
  const result = done ? (m.score > m.opponent_score ? "win" : m.score < m.opponent_score ? "loss" : "draw") : null;
  const t = m.totals;
  // A kills column for each ship type: the usual four, plus any other the game names.
  const seenTypes = new Set(m.players.flatMap((p) => Object.keys(p.kill_ships || {})));
  const killTypes = [...new Set(["Battleship", "Transport", "Miner", "Flagship", ...seenTypes])];
  const live = !done && data.live ? liveSection(data.live, m) : null;
  if (live) keepLive(wid, cid, live, m);
  return [
    h("p", { class: "muted" }, corpLink(m.corporation_id, m.corporation_name), " › White Star"),
    h("h1", {}, `${m.team_name || "White Star"} vs `, m.opponent_id ? corpLink(m.opponent_id, m.opponent_name) : m.opponent_name),
    h("p", {},
      done ? [resultBadge(result), ` ${m.score} – ${m.opponent_score} · ended ${fmtDate(m.ended_at)}`]
        : [h("span", { class: "badge running" }, "In progress"), m.scheduled_end ? ` · ends ${fmtDate(m.scheduled_end)} (${fmtRelative(m.scheduled_end)})` : ""],
      m.started_at ? ` · started ${fmtDate(m.started_at)}` : "",
      m.is_underdog ? [" · ", h("span", { class: "badge" }, "Underdog")] : ""),
    live,
    live ? h("h2", {}, "Match so far") : null,
    h("div", { class: "stats" },
      h("div", {}, h("span", { class: "big" }, done ? `${m.score}–${m.opponent_score}` : "–"), h("span", {}, "Score")),
      h("div", {}, h("span", { class: "big" }, fmtNum(t.kills)), h("span", {}, "Enemy ships destroyed")),
      h("div", {}, h("span", { class: "big" }, fmtNum(t.lost)), h("span", {}, "Ships lost")),
      h("div", {}, h("span", { class: "big" }, t.relics.ours !== null && t.relics.ours !== undefined ? `${t.relics.ours}–${t.relics.theirs}` : "–"), h("span", {}, "Relics delivered")),
      m.xp_gained ? h("div", {}, h("span", { class: "big" }, `+${fmtNum(m.xp_gained)}`), h("span", {}, "XP")) : null),
    h("h2", {}, `Our pilots (${m.players.filter((p) => p.in_roster).length})`),
    table(["Pilot", "Points", ...killTypes.map((t) => `${moduleName(t)} kills`), "Ships lost", "Ships and modules"],
      m.players.map((p) => [
        [playerLink(p.player_id, p.name), p.in_roster ? "" : h("span", { class: "muted" }, " (not on the start roster)")],
        p.points ? h("b", {}, String(p.points)) : h("span", { class: "muted" }, "0"),
        ...killTypes.map((t) => ((p.kill_ships || {})[t] ? String(p.kill_ships[t]) : h("span", { class: "muted" }, "0"))),
        shipCount(p.lost, p.lost_ships, false),
        (p.ships || []).length
          ? h("div", { class: "fits" }, p.ships.map((f) => h("div", {},
              h("b", {}, `${moduleName(f.ship)}${f.level ? ` L${f.level}` : ""}: `),
              h("span", { class: "mod-list" }, f.modules.map((x) => h("span", { class: "mod" }, moduleIcon(x.name),
                h("span", { class: "muted" }, `${moduleName(x.name)} ${x.level}${x.quantum ? ` (${x.quantum} ${x.quantum_level})` : ""}`)))))))
          : h("span", { class: "muted" }, "–")]),
      "No roster was posted for this White Star."),
    m.unclaimed_relics
      ? h("p", { class: "muted small" }, `${m.unclaimed_relics} relic${m.unclaimed_relics === 1 ? "" : "s"} delivered with no transport warping out at the same moment, so not credited to a pilot.`)
      : null,
    t.kills + t.lost === 0 && m.players.length
      ? h("p", { class: "muted small" }, "Kills are known from Dec 17, 2026, when the game began naming who destroyed each ship.")
      : null,
    battleGrid(m),
    m.enemies.length ? [
      h("h2", {}, `Enemy pilots seen${m.opponent_participants ? ` (${m.opponent_participants} in the match)` : ""}`),
      table(["Pilot", "Kills on us", "Ships they lost"],
        m.enemies.map((p) => [playerLink(p.player_id, p.name), p.kills ? h("b", {}, String(p.kills)) : "0", String(p.lost)]), ""),
    ] : null,
    h("h2", {}, "Timeline"),
    data.activity.length
      ? h("ul", { class: "timeline" }, data.activity.map((e) => h("li", {}, h("span", { class: "muted" }, `${fmtDate(e.at)}  `), matchPost(e, m.relic_credits))))
      : h("p", { class: "muted" }, "No posts from this White Star yet."),
  ];
}

function wsActivityTable(rows) {
  return table(["When", "Corporation", "Event", "Players", "Score", "Details"],
    rows.map((e) => [
      fmtDate(e.at),
      e.corporation_name ? corpLink(e.corporation_id, e.corporation_name) : "–",
      h("b", {}, splitWords(e.event_type.replace(/^WhiteStar/, ""))),
      h("span", {}, (e.players || []).map((p, i) => [i ? ", " : "", playerLink(p.player_id, p.name),
        p.role !== "Player" ? h("span", { class: "muted" }, ` (${splitWords(p.role).toLowerCase()})`) : null])),
      e.our_score !== undefined && e.opponent_score !== undefined ? `${e.our_score} – ${e.opponent_score}` : "–",
      h("span", { class: "qs-details" }, Object.entries(e.details || {})
        .filter(([k]) => !["Corporation"].includes(k))
        .map(([k, v]) => `${splitWords(k).toLowerCase()}: ${Array.isArray(v) ? v.join(", ") : v}`).join(" · ") || "–"),
    ]), "");
}

async function viewWhiteStars() {
  const [featured, active, done, members, activity] = await Promise.all([
    api("/api/featured"), api("/api/whitestars/active?limit=100"), api("/api/whitestars?limit=100"),
    api("/api/whitestars/members"), api("/api/whitestars/activity?limit=50"),
  ]);
  const cards = featured ? featured.featured : [];
  const feed = activity ? activity.activity : [];
  return [
    h("h1", {}, "White Stars"),
    cards.length ? [h("h2", {}, "Our corporations"), h("ul", { class: "cards corp-cards" }, cards.map(featuredCard))] : null,
    h("h2", {}, "In progress"),
    liveTable(active ? active.whitestars : [], false),
    feed.length ? [h("h2", {}, "Live feed"), wsActivityTable(feed)] : null,
    h("h2", {}, "Members"),
    wsMembersTable(members),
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

// ---- Quantum Stars --------------------------------------------------------------------
const QS_LABELS = {
  QuantumStarFlareupSchedule: "Flare-up scheduled",
  QuantumStarFlareupRushed: "Flare-up rushed",
  QuantumStarFlareupEnded: "Flare-up ended",
  QuantumStarArtifactBoosted: "Artifact boosted",
  QuantumStarBaseDestroyed: "Base destroyed",
  QuantumStarShipmentLoaded: "Shipment loaded",
  QuantumStarArtifactDropped: "Artifact dropped at a gate",
  QuantumStarArtifactPickedUp: "Artifact picked up at a gate",
};
const splitWords = (s) => s.replace(/([a-z0-9])([A-Z])/g, "$1 $2").replace(/([A-Z])([A-Z][a-z])/g, "$1 $2");
const qsLabel = (t) => QS_LABELS[t] || splitWords(t.replace(/^QuantumStar/, "")).replace(/^./, (c) => c.toUpperCase());
function fmtSpan(ms) {
  const m = Math.max(0, Math.round(ms / 60000));
  const d = Math.floor(m / 1440), hh = Math.floor((m % 1440) / 60), mm = m % 60;
  return d ? `${d}d ${hh}h` : hh ? `${hh}h ${mm}m` : `${mm}m`;
}
// A countdown that keeps itself current while it's on the page.
function countdown(iso, past) {
  const el = h("span", { class: "countdown" });
  el.dataset.until = iso;
  el.dataset.past = past || "";
  tickCountdown(el);
  return el;
}
function tickCountdown(el) {
  const left = new Date(el.dataset.until) - Date.now();
  el.textContent = left > 0 ? `in ${fmtSpan(left)}` : el.dataset.past || `${fmtSpan(-left)} ago`;
}
setInterval(() => document.querySelectorAll(".countdown").forEach(tickCountdown), 30000);

// One Quantum Star post as a sentence where we know its shape, plus anything else it said.
function qsDetails(e) {
  const d = { ...(e.details || {}) };
  delete d.Gates; // the gate counts: for the bot, not for reading
  const who = (role) => (e.players || []).find((p) => p.role === role);
  const person = (p) => (p ? h("b", {}, playerLink(p.player_id, p.name)) : "Someone");
  const take = (...keys) => keys.map((k) => { const v = d[k]; delete d[k]; return v; });
  const out = [];
  const t = e.event_type;
  if (t === "QuantumStarFlareupRushed") {
    const [hours, crystals] = take("Hours", "CrystalsSpent");
    out.push(person(who("Player")), ` rushed the flare-up ${hours || 0}h`,
      crystals ? ` (${fmtNum(crystals)} crystals)` : "", e.hours_rushed ? ` · ${e.hours_rushed}h rushed this round` : "");
  } else if (/^QuantumStarArtifact/.test(t)) {
    const [type, level, boosted] = take("ArtifactType", "ArtifactLevel", "Boosted");
    const verb = { QuantumStarArtifactPickedUp: "picked up", QuantumStarArtifactDropped: "dropped",
      QuantumStarArtifactBoosted: "boosted" }[t] || splitWords(t.replace(/^QuantumStarArtifact/, "")).toLowerCase();
    const gate = who("GateOwner");
    const [before, after] = take("YieldBonusBefore", "YieldBonusAfter");
    out.push(person(who("Player")), ` ${verb} a ${boosted ? "boosted " : ""}${type || ""} ${level || ""} artifact`.replace(/ +/g, " "),
      gate ? [" at ", person(gate), "'s gate"] : "",
      after != null ? ` · yield bonus ${before != null ? `${before}% → ` : ""}${after}%` : "");
  } else if (t === "QuantumStarBaseDestroyed") {
    const [made] = take("ArtifactsMadeQuantum");
    out.push(person(who("Player")), " destroyed their base", made ? ` · ${fmtNum(made)} artifact${made === 1 ? "" : "s"} made quantum` : "");
  } else if (t === "QuantumStarShipmentLoaded") {
    const [credits] = take("Credits");
    out.push(person(who("Player")), " loaded a red planet shipment", credits ? ` · ${fmtNum(credits)} credits` : "");
  } else if (t === "QuantumStarFlareupEnded") {
    const [, bases] = take("FlareupEnd", "BasesNotDestroyed");
    const hyd = e.hydrogen || [];
    out.push("Flare-up ended", e.next_flareup_start ? ` · next ${fmtDate(e.next_flareup_start)}` : "",
      hyd.length ? [" · hydrogen left: ", hyd.map((r, i) => [i ? ", " : "", person(r), ` ${fmtNum(r.hydrogen)}`])] : "",
      bases && bases.length ? ` · bases not destroyed: ${bases.join(", ")}` : "");
  } else if (t === "QuantumStarFlareupSchedule") {
    if (e.in_flareup && e.current_flareup_end) out.push(`Flare-up until ${fmtDate(e.current_flareup_end)}`);
    else if (e.next_flareup_start) out.push(`Next flare-up ${fmtDate(e.next_flareup_start)}`);
    if (e.hours_rushed) out.push(` · ${e.hours_rushed}h rushed this round`);
    if (e.gate_members) out.push(` · ${e.gate_members} gate members`);
  } else {
    const named = (e.players || []).map((p, i) => [i ? ", " : "", person(p), p.role !== "Player" ? ` (${splitWords(p.role).toLowerCase()})` : ""]);
    if (named.length) out.push(named);
    if (e.hours_rushed) out.push(` · ${e.hours_rushed}h rushed this round`);
  }
  const rest = Object.entries(d).map(([k, v]) =>
    `${splitWords(k).toLowerCase()}: ${Array.isArray(v) ? v.join(", ") : v === true ? "yes" : v === false ? "no" : v}`);
  if (rest.length) out.push(`${out.length ? " · " : ""}${rest.join(" · ")}`);
  return out.length ? h("span", {}, out) : "–";
}

function qsCard(c) {
  const now = Date.now();
  const end = c.current_flareup_end && new Date(c.current_flareup_end);
  const next = c.next_flareup_start && new Date(c.next_flareup_start);
  const live = c.in_flareup && end && end > now;
  const soon = !live && next && next - now < 24 * 3600 * 1000;  // under a day to go: stand out
  const members = c.gate_members || [];
  const rushes = c.rushes || [];
  return h("li", { class: `corp-tile qs ${artClass(c.art)}${live ? " flaring" : ""}${soon ? " soon" : ""}` },
    h("div", { class: "corp-tile-head" }, emblem(c.art, 52), h("div", {}, corpLink(c.corporation_id, c.name))),
    live
      ? h("div", { class: "qs-status" }, h("span", { class: "badge flare" }, "Flare-up on now"), h("div", { class: "big" }, "ends ", countdown(c.current_flareup_end, "ended")),
          h("div", { class: "muted" }, fmtDate(c.current_flareup_end)))
      : next
        ? h("div", { class: "qs-status" }, soon ? h("span", { class: "badge soon" }, "⚠ Flare-up in under 24 hours") : h("span", {}, "Next flare-up"),
            h("div", { class: "big" }, countdown(c.next_flareup_start, "due now")),
            h("div", { class: "muted" }, fmtDate(c.next_flareup_start)))
        : h("div", { class: "qs-status muted" }, "No flare-up scheduled"),
    h("div", { class: "corp-tile-row" }, h("span", {}, "Flare-up length"), h("b", {}, c.flareup_length_s ? fmtSpan(c.flareup_length_s * 1000) : "–")),
    h("details", { class: "members", open: rushes.length > 0 && rushes.length <= 6 },
      h("summary", {}, h("span", {}, "Rushed this round"), h("b", {}, `${c.hours_rushed || 0}h`)),
      rushes.length || c.hours_rushed
        ? h("ul", { class: "rushes" }, rushes.map((r) => h("li", {},
            r.player_id ? playerLink(r.player_id, r.name) : r.name,
            h("span", { class: "muted" }, ` ${r.hours}h${r.crystals ? ` · ${fmtNum(r.crystals)} crystals` : ""}`))),
            // Rushes from before the game posted them (or from posts we missed) aren't credited.
            (c.hours_rushed || 0) > rushes.reduce((t, r) => t + r.hours, 0)
              ? h("li", { class: "muted" }, "Before posts began",
                  h("span", {}, ` ${c.hours_rushed - rushes.reduce((t, r) => t + r.hours, 0)}h`))
              : null)
        : h("p", { class: "muted small" }, "No rushes this round.")),
    h("details", { class: "members" },
      h("summary", {}, h("span", {}, "Gate members"), h("b", {}, fmtNum(members.length))),
      h("ul", {}, members.map((m) => h("li", {}, m.known ? playerLink(m.player_id, m.name) : m.name)))),
    h("div", { class: "muted small" }, `Updated ${fmtDate(c.updated)}`));
}

function flareupTable(cid, list) {
  if (!list || !list.length) return h("p", { class: "muted small" }, "No flare-ups recorded yet. They appear once the game posts one running or ending.");
  return table(["Flare-up", "Status", "Bases defeated", "Rushed before it", "Ice planet boosts", "Red planet credits"],
    list.map((f) => [
      h("a", { href: `#/flareup/${cid}/${f.id}` }, f.status === "running" ? `Ends ${fmtDate(f.end)}` : fmtDate(f.end)),
      f.status === "running" ? h("span", { class: "badge flare" }, "On now") : h("span", { class: "badge" }, "Ended"),
      f.totals && f.totals.bases ? `${fmtNum(f.totals.defeated)} / ${fmtNum(f.totals.bases)}` : f.totals && f.totals.defeated ? fmtNum(f.totals.defeated) : "–",
      f.rushed_hours ? `${f.rushed_hours}h` : "–",
      f.totals && f.totals.boosted ? fmtNum(f.totals.boosted) : "–",
      f.totals && f.totals.credits ? fmtNum(f.totals.credits) : "–"]), "");
}

const BASE_LABEL = { defeated: "✅ Defeated", standing: "🛡️ Yes, still standing", unknown: "–" };

// Each member's flare-up: whether their base is left to defeat, their ice planet boosts and red
// planet credits, and the artifacts they carried, with totals.
function flareupMembers(f) {
  const rows = f.members || [];
  if (!rows.length) return h("p", { class: "muted" }, "No member posts for this flare-up yet.");
  const t = f.totals || {};
  const n = (v) => (v ? fmtNum(v) : "–");
  const boostList = (r) => (r.boosts || []).length
    ? h("ul", { class: "boosts" }, r.boosts.map((b) => h("li", {},
        `${b.type || "Artifact"} ${b.level || ""}`.trim(), h("span", { class: "muted" }, ` · ${fmtNum(b.before)}% → ${fmtNum(b.after)}%`))))
    : null;
  const cols = [
    { label: "Member", cell: (r) => playerLink(r.player_id, r.name), sort: (r) => r.name },
    { label: "Base left to defeat", sort: (r) => ({ standing: 0, defeated: 1 }[r.base] ?? 2),
      cell: (r) => h("span", { class: `base ${r.base}`, title: r.base_down_at ? `Defeated ${fmtDate(r.base_down_at)}` : "" },
        BASE_LABEL[r.base] || "–", r.base_down_at ? h("span", { class: "muted" }, ` ${fmtTime(r.base_down_at)}`) : null) },
    { label: "Ice planet boosts", sort: (r) => r.boosted, desc: true,
      cell: (r) => (r.boosted ? h("div", {}, h("b", {}, fmtNum(r.boosted)), boostList(r)) : "–") },
    { label: "Red planet credits", sort: (r) => r.credits, desc: true,
      cell: (r) => (r.credits ? h("span", {}, fmtNum(r.credits), r.shipments > 1 ? h("span", { class: "muted" }, ` (${r.shipments} loads)`) : null) : "–") },
    { label: "Artifacts made quantum", cell: (r) => n(r.made_quantum), sort: (r) => r.made_quantum, desc: true },
    { label: "Artifacts picked up", cell: (r) => n(r.picked_up), sort: (r) => r.picked_up, desc: true },
    { label: "Artifacts dropped", cell: (r) => n(r.dropped), sort: (r) => r.dropped, desc: true },
    { label: "Rushed before it", cell: (r) => (r.rushed_hours ? `${r.rushed_hours}h` : "–"), sort: (r) => r.rushed_hours, desc: true },
  ];
  const foot = [
    h("b", {}, `Totals · ${fmtNum(t.members || rows.length)} members`),
    h("b", {}, `🛡️ ${fmtNum(t.standing || 0)} left · ✅ ${fmtNum(t.defeated || 0)} defeated`),
    h("b", {}, n(t.boosted)),
    h("b", {}, n(t.credits)),
    h("b", {}, n(t.made_quantum)), h("b", {}, n(t.picked_up)), h("b", {}, n(t.dropped)),
    h("b", {}, f.rushed_hours ? `${f.rushed_hours}h` : "–"),
  ];
  return sortableTable(`flareup-${f.id}`, cols, rows, "", { col: 1, dir: 1 }, foot);
}

async function viewFlareup(cid, fid) {
  const data = await api(`/api/quantumstars/${cid}/flareups/${fid}`);
  if (!data) return [h("h1", {}, "Flare-up not found")];
  const f = data.flareup;
  const t = f.totals || {};
  const standing = (f.members || []).filter((r) => r.base === "standing");
  return [
    h("p", { class: "muted" }, corpLink(cid, data.corporation_name || "Corporation"), " › Quantum Star"),
    h("h1", {}, `Flare-up ${f.status === "running" ? "on now" : "ended"} ${fmtDay(f.end)}`),
    h("p", {},
      f.start ? `Started ${fmtDate(f.start)} · ` : "",
      f.status === "running" ? ["ends ", countdown(f.end, "ended"), ` (${fmtDate(f.end)})`] : `ended ${fmtDate(f.end)}`,
      f.next_flareup_start ? ` · next flare-up ${fmtDate(f.next_flareup_start)}` : ""),
    f.estimated_end && f.status === "running"
      ? h("p", { class: "muted small" }, "The end time is worked out from the announced start and the flare-up's length; the game hasn't posted it yet.")
      : null,
    h("div", { class: "stats" },
      h("div", {}, h("span", { class: "big" }, t.bases ? `${fmtNum(t.defeated)} / ${fmtNum(t.bases)}` : fmtNum(t.defeated || 0)), h("span", {}, "Bases defeated")),
      h("div", {}, h("span", { class: "big" }, fmtNum(t.standing || 0)), h("span", {}, f.status === "running" ? "Bases left to defeat" : "Bases not destroyed")),
      h("div", {}, h("span", { class: "big" }, fmtNum(t.boosted || 0)), h("span", {}, "Ice planet boosts")),
      h("div", {}, h("span", { class: "big" }, fmtNum(t.credits || 0)), h("span", {}, "Red planet credits")),
      h("div", {}, h("span", { class: "big" }, fmtNum(t.made_quantum || 0)), h("span", {}, "Artifacts made quantum")),
      h("div", {}, h("span", { class: "big" }, f.rushed_hours ? `${f.rushed_hours}h` : "–"), h("span", {}, "Rushed before it"))),
    h("h2", {}, "Members"),
    flareupMembers(f),
    standing.length && f.status === "running"
      ? [h("h3", { class: "sub" }, `Bases left to defeat (${standing.length})`),
         h("p", {}, standing.map((r, i) => [i ? ", " : "", playerLink(r.player_id, r.name)]))]
      : null,
    h("h2", {}, "Who rushed it"),
    f.rushes.length
      ? table(["Member", "Hours", "Crystals"], f.rushes.map((r) => [r.player_id ? playerLink(r.player_id, r.name) : r.name, `${r.hours}h`, r.crystals ? fmtNum(r.crystals) : "–"]), "")
      : h("p", { class: "muted" }, "No rushes were posted in the round before this flare-up."),
    f.bases_left.length ? [h("h2", {}, "Bases not destroyed (the game's list)"), h("p", {}, f.bases_left.join(", "))] : null,
    h("h2", {}, "During the flare-up"),
    qsActivity(f.during, false),
  ];
}

function qsActivity(events, withCorp) {
  return table(withCorp ? ["When", "Corporation", "Event", "Details"] : ["When", "Event", "Details"],
    events.map((e) => [
      h("span", { title: fmtDate(e.at) }, fmtDate(e.at)),
      ...(withCorp ? [e.corporation_name ? corpLink(e.corporation_id, e.corporation_name) : "–"] : []),
      h("b", {}, qsLabel(e.event_type)),
      h("span", { class: "qs-details" }, qsDetails(e)),
    ]), "No Quantum Star activity yet.");
}

async function viewQuantumStars() {
  const data = await api("/api/quantumstars");
  const corps = data ? data.corps : [];
  return [
    h("h1", {}, "Quantum Stars"),
    corps.length
      ? h("ul", { class: "corp-tiles" }, corps.map(qsCard))
      : h("p", { class: "muted" }, "No Quantum Star posts yet. They'll appear here as the game posts them in the webhook channel."),
    corps.length ? [h("h2", {}, "Flare-ups"), corps.map((c) => [h("h3", { class: "sub" }, corpLink(c.corporation_id, c.name)), flareupTable(c.corporation_id, c.flareups)])] : null,
    h("h2", {}, "Recent activity"),
    qsActivity(data ? data.events : [], true),
  ];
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
    h("h2", {}, "In a Red Star now"),
    (data && data.in_progress || []).length
      ? table(["Corporation", "Star", "Pilots", "Started"],
          data.in_progress.map((r) => [
            corpLink(r.corporation_id, r.corporation_name || "–"),
            h("span", { class: r.dark ? "badge dark" : "badge" }, r.label),
            h("span", {}, (r.players || []).map((p, i) => [i ? ", " : "", p.player_id ? playerLink(p.player_id, p.name) : p.name])),
            h("span", { title: fmtDate(r.started_at) }, fmtRelative(r.started_at))]), "")
      : h("p", { class: "muted" }, "Nobody from our corps is in a Red Star right now."),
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
    table(["Season", "Event", ...corps.map((c) => c.name), "Total points", "Top point getters"],
      events.map((ev) => [seasonText(ev), eventLink(ev), ...corps.map((c) => corpEventCell(ev, c.corporation_id)), h("b", {}, fmtNum(ev.points)), topPointGetters(ev)]),
      "No Red Star Events recorded yet."),
  ];
}

// A season's three highest-scoring members: medal, name (linked), points and corp.
function topPointGetters(ev) {
  const top = ev.top_players || [];
  if (!top.length) return h("span", { class: "muted" }, "–");
  const medals = ["🥇", "🥈", "🥉"];
  return h("ol", { class: "top-three" }, top.map((p, i) => h("li", {},
    `${medals[i]} `, p.player_id ? playerLink(p.player_id, p.name) : p.name || "–",
    h("span", { class: "muted" }, ` · ${fmtNum(p.points)}${p.corporation_name ? ` · ${p.corporation_name}` : ""}`))),
    top.some((p) => p.covers_from) ? h("li", { class: "muted small" }, `seasons ${top[0].covers_from}–${ev.season} combined`) : null);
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

// #/members/<season event date | all>/<corp id | all>/<general | redstar | whitestar | quantumstar>
const MEMBER_VIEWS = [
  { id: "general", label: "General" },
  { id: "redstar", label: "Red Star" },
  { id: "whitestar", label: "White Star" },
  { id: "quantumstar", label: "Quantum Star" },
];

async function viewMembers(seasonSel, corpSel, view = "general") {
  const [data, ws, qs] = await Promise.all([
    api("/api/members"),
    view === "general" || view === "whitestar" ? api("/api/whitestars/members") : null,
    view === "general" || view === "quantumstar" ? api("/api/quantumstars/members") : null,
  ]);
  if (!data) return [h("h1", {}, "Members")];
  const season = view === "redstar" ? data.seasons.find((x) => x.event === seasonSel) || null : null;
  const corp = data.corporations.find((c) => c.corporation_id === corpSel) || null;
  const go = (sv, cv, vv = view) => { location.hash = `#/members/${sv || "all"}/${cv || "all"}/${vv}`; };
  const viewPick = h("select", { id: "view-pick", "aria-label": "Stats" },
    MEMBER_VIEWS.map((v) => h("option", { value: v.id, selected: v.id === view }, v.label)));
  viewPick.addEventListener("change", () => go(viewPick.value === "redstar" && season ? season.event : null, corp && corp.corporation_id, viewPick.value));
  const seasonPick = h("select", { id: "season-pick", "aria-label": "Season" },
    h("option", { value: "all" }, "All seasons"),
    data.seasons.map((x) => h("option", { value: x.event, selected: season && x.event === season.event },
      `${seasonText(x)} · ${eventName(x)}${x.players_from_season ? ` (players: seasons ${x.players_from_season}–${x.season})` : ""}`)));
  const corpPick = h("select", { id: "corp-pick", "aria-label": "Corporation" },
    h("option", { value: "all" }, "All our corps"),
    data.corporations.map((c) => h("option", { value: c.corporation_id, selected: corp && c.corporation_id === corp.corporation_id }, c.name)));
  seasonPick.addEventListener("change", () => go(seasonPick.value === "all" ? null : seasonPick.value, corp && corp.corporation_id, "redstar"));
  corpPick.addEventListener("change", () => go(season && season.event, corpPick.value === "all" ? null : corpPick.value));
  // Corps sort in the hub's order (Titans o Terror, Three Kitties, ...), not alphabetically.
  const corpRank = (name) => {
    const i = data.corporations.findIndex((c) => c.name === name);
    return name ? (i < 0 ? 100 : i) : null;
  };
  const nameCell = (p) => (p.player_id ? playerLink(p.player_id, p.name) : h("span", { title: "Seen only in the tracking sheet" }, p.name));
  let body;
  const current = data.players.filter((p) => p.member && (!corp || p.corporation_id === corp.corporation_id));
  const wsBy = new Map(((ws && ws.players) || []).map((p) => [p.player_id, p]));
  const qsBy = new Map(((qs && qs.players) || []).map((p) => [p.player_id, p]));
  const pct = (w) => (w && w.played ? Math.round((100 * w.win) / w.played) : null);
  if (view === "general") body = membersGeneral(current, wsBy, qsBy, nameCell, corpRank, pct);
  else if (view === "whitestar") body = membersWhiteStar(current, wsBy, nameCell, corpRank, pct);
  else if (view === "quantumstar") body = membersQuantum(current, qsBy, nameCell, corpRank);
  else if (season) {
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
            h("a", { href: `#/members/${later.event}/${corp ? corp.corporation_id : "all"}/redstar` }, `see seasons ${later.players_from_season}–${later.season}`), ".")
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
        { label: "White Stars", cell: (r) => fmtNum(r.ws), sort: (r) => r.ws || null, desc: true },
        { label: "W–L–D", cell: (r) => h("span", { title: r.p.white_stars ? `${winPct(r.p.white_stars)} won` : "" }, wldText(r.p.white_stars)),
          sort: (r) => (r.ws ? r.p.white_stars.win / r.ws : null), desc: true },
        { label: "Red Stars", cell: (r) => fmtNum(r.p.red_stars), sort: (r) => r.p.red_stars, desc: true },
        { label: "Solo", cell: (r) => {
            const solo = r.p.solo_red_stars || 0, all = solo + (r.p.shared_red_stars || 0);
            return all ? h("span", { title: `${solo} of ${all} Red Stars with a known crew run alone (${Math.round((100 * solo) / all)}%)` }, fmtNum(solo)) : "–";
          }, sort: (r) => r.p.solo_red_stars || null, desc: true },
        { label: "Last Red Star", cell: (r) => (r.p.last_red_star ? h("span", { title: fmtDate(r.p.last_red_star) }, fmtDay(r.p.last_red_star)) : "–"),
          sort: (r) => r.p.last_red_star, desc: true },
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
    h("div", { class: "filters" }, viewPick, view === "redstar" ? seasonPick : null, corpPick),
    body,
  ];
}

// The member with the most of something, for a highlight tile.
function leader(rows, value, label, fmt = fmtNum) {
  const vals = rows.map((r) => ({ r, v: value(r) || 0 })).sort((a, b) => b.v - a.v);
  const best = vals[0];
  if (!best || !best.v) return null;
  const tied = vals.filter((x) => x.v === best.v).length;
  return h("div", {}, h("span", { class: "big" }, fmt(best.v)), h("span", {}, label),
    h("span", { class: "small" }, tied > 1 ? `${fmtNum(tied)} members tied`
      : best.r.p.player_id ? playerLink(best.r.p.player_id, best.r.p.name) : best.r.p.name));
}

// General: each member's key numbers from every part of the game, and who leads in each.
function membersGeneral(current, wsBy, qsBy, nameCell, corpRank, pct) {
  const rows = current.map((p) => {
    const w = wsBy.get(p.player_id), q = qsBy.get(p.player_id);
    const rse = Object.values(p.rse).reduce((t, v) => t + v.points, 0);
    const last = [p.last_red_star, w && w.last_played, q && q.last].filter(Boolean).sort().pop() || null;
    return { p, w, q, rse, last, kills: (w && w.combat && w.combat.kills) || 0 };
  });
  const linked = rows.filter((r) => r.p.discord_linked).length;
  const quiet = rows.filter((r) => !r.last || Date.now() - new Date(r.last) >= 30 * 864e5).length;
  return [
    h("div", { class: "stats" },
      h("div", {}, h("span", { class: "big" }, fmtNum(rows.length)), h("span", {}, "Members"),
        quiet ? h("span", { class: "small" }, `${fmtNum(quiet)} not seen in 30+ days`) : null),
      h("div", {}, h("span", { class: "big" }, rows.length ? `${Math.round((100 * linked) / rows.length)}%` : "–"), h("span", {}, "Linked to Discord"),
        h("span", { class: "small" }, `${fmtNum(linked)} of ${fmtNum(rows.length)}`)),
      leader(rows, (r) => r.rse, "Most RSE points"),
      leader(rows, (r) => r.p.red_stars, "Most Red Stars"),
      leader(rows, (r) => r.w && r.w.win, "Most White Star wins"),
      leader(rows, (r) => r.kills, "Most ship kills")),
    h("p", { class: "muted" }, `${rows.length} current members: the key numbers from each part of the game. Pick Red Star, White Star or Quantum Star above for the full stats. Click a column heading to sort.`),
    sortableTable("members-general", [
      { label: "Player", cell: (r) => nameCell(r.p), sort: (r) => r.p.name },
      { label: "Corporation", cell: (r) => r.p.corporation_name || "–", sort: (r) => corpRank(r.p.corporation_name) },
      { label: "Discord", cell: (r) => (r.p.discord_linked ? h("span", { title: "Linked with /link", "aria-label": "Linked" }, "✓") : ""), sort: (r) => (r.p.discord_linked ? 1 : null), desc: true },
      { label: "Last active", cell: (r) => (r.last ? h("span", { title: fmtDate(r.last) }, fmtRelative(r.last)) : "–"), sort: (r) => r.last, desc: true },
      { label: "Red Stars", cell: (r) => fmtNum(r.p.red_stars), sort: (r) => r.p.red_stars, desc: true },
      { label: "RSE points", cell: (r) => h("b", {}, fmtNum(r.rse)), sort: (r) => r.rse || null, desc: true },
      { label: "White Stars", cell: (r) => (r.w ? fmtNum(r.w.played) : "–"), sort: (r) => (r.w ? r.w.played : null), desc: true },
      { label: "Won", cell: (r) => (pct(r.w) !== null ? `${pct(r.w)}%` : "–"), sort: (r) => pct(r.w), desc: true },
      { label: "Kills", cell: (r) => (r.kills ? fmtNum(r.kills) : "–"), sort: (r) => r.kills || null, desc: true },
      { label: "Flare-ups", cell: (r) => (r.q ? fmtNum(r.q.flareups) : "–"), sort: (r) => (r.q ? r.q.flareups : null), desc: true },
      { label: "Bases defeated", cell: (r) => (r.q ? fmtNum(r.q.defeated) : "–"), sort: (r) => (r.q ? r.q.defeated : null), desc: true },
    ], rows, "No members found.", { col: 3, dir: -1 }),
  ];
}

function membersWhiteStar(current, wsBy, nameCell, corpRank, pct) {
  const rows = current.map((p) => ({ p, w: wsBy.get(p.player_id) })).filter((r) => r.w);
  const c = (r, k) => (r.w.combat ? r.w.combat[k] || 0 : null);
  const num = (v) => (v ? fmtNum(v) : "–");
  return [
    h("div", { class: "stats" },
      leader(rows, (r) => r.w.played, "Most White Stars"),
      leader(rows, (r) => r.w.win, "Most wins"),
      leader(rows, (r) => r.w.best_streak, "Longest win streak"),
      leader(rows, (r) => c(r, "kills"), "Most ship kills"),
      leader(rows, (r) => c(r, "points"), "Most points delivered")),
    h("p", { class: "muted" }, `${rows.length} current members have flown a White Star. Kills, points and ships lost come from the game's posts, which the bot has read since December 2026; older matches count toward played and won only.`),
    sortableTable("members-ws", [
      { label: "Player", cell: (r) => nameCell(r.p), sort: (r) => r.p.name },
      { label: "Corporation", cell: (r) => r.p.corporation_name || "–", sort: (r) => corpRank(r.p.corporation_name) },
      { label: "Played", cell: (r) => fmtNum(r.w.played), sort: (r) => r.w.played, desc: true },
      { label: "W–L–D", cell: (r) => `${r.w.win}–${r.w.loss}–${r.w.draw}`, sort: (r) => r.w.win, desc: true },
      { label: "Won", cell: (r) => `${pct(r.w)}%`, sort: (r) => pct(r.w), desc: true },
      { label: "Best streak", cell: (r) => num(r.w.best_streak), sort: (r) => r.w.best_streak || null, desc: true },
      { label: "Teams", cell: (r) => Object.entries(r.w.teams || {}).sort((a, b) => b[1] - a[1]).map(([t, n]) => `${t} ${n}`).join(" · ") || "–", sort: (r) => Object.keys(r.w.teams || {}).join() },
      { label: "Kills", cell: (r) => num(c(r, "kills")), sort: (r) => c(r, "kills"), desc: true },
      { label: "Points", cell: (r) => num(c(r, "points")), sort: (r) => c(r, "points"), desc: true },
      { label: "Relics", cell: (r) => num(c(r, "relics")), sort: (r) => c(r, "relics"), desc: true },
      { label: "Ships lost", cell: (r) => num(c(r, "lost")), sort: (r) => c(r, "lost"), desc: true },
      { label: "Last played", cell: (r) => (r.w.last_played ? fmtDay(r.w.last_played) : "–"), sort: (r) => r.w.last_played, desc: true },
    ], rows, "No current member has a White Star recorded.", { col: 2, dir: -1 }),
  ];
}

function membersQuantum(current, qsBy, nameCell, corpRank) {
  const rows = current.map((p) => ({ p, q: qsBy.get(p.player_id) })).filter((r) => r.q);
  const num = (v) => (v ? fmtNum(v) : "–");
  return [
    h("div", { class: "stats" },
      leader(rows, (r) => r.q.flareups, "Most flare-ups"),
      leader(rows, (r) => r.q.defeated, "Most bases defeated"),
      leader(rows, (r) => r.q.shipments, "Most red planet shipments"),
      leader(rows, (r) => r.q.made_quantum, "Most artifacts made quantum"),
      leader(rows, (r) => r.q.rushed_hours, "Most hours rushed", (v) => `${fmtNum(v)}h`),
      leader(rows, (r) => r.q.rush_crystals, "Most crystals spent rushing")),
    h("p", { class: "muted" }, `${rows.length} current members have flown a Quantum Star flare-up since the bot began reading the game's posts.`),
    sortableTable("members-qs", [
      { label: "Player", cell: (r) => nameCell(r.p), sort: (r) => r.p.name },
      { label: "Corporation", cell: (r) => r.p.corporation_name || "–", sort: (r) => corpRank(r.p.corporation_name) },
      { label: "Flare-ups", cell: (r) => fmtNum(r.q.flareups), sort: (r) => r.q.flareups, desc: true },
      { label: "Bases defeated", cell: (r) => fmtNum(r.q.defeated), sort: (r) => r.q.defeated, desc: true },
      { label: "Left standing", cell: (r) => num(r.q.standing), sort: (r) => r.q.standing || null, desc: true },
      { label: "Made quantum", cell: (r) => num(r.q.made_quantum), sort: (r) => r.q.made_quantum || null, desc: true },
      { label: "Ice boosts", cell: (r) => num(r.q.boosted), sort: (r) => r.q.boosted || null, desc: true },
      { label: "Shipments", cell: (r) => num(r.q.shipments), sort: (r) => r.q.shipments || null, desc: true },
      { label: "Red planet credits", cell: (r) => num(r.q.credits), sort: (r) => r.q.credits || null, desc: true },
      { label: "Picked up", cell: (r) => num(r.q.picked_up), sort: (r) => r.q.picked_up || null, desc: true },
      { label: "Dropped", cell: (r) => num(r.q.dropped), sort: (r) => r.q.dropped || null, desc: true },
      { label: "Rushes", cell: (r) => num(r.q.rushes), sort: (r) => r.q.rushes || null, desc: true },
      { label: "Hours rushed", cell: (r) => (r.q.rushed_hours ? `${fmtNum(r.q.rushed_hours)}h` : "–"), sort: (r) => r.q.rushed_hours || null, desc: true },
      { label: "Crystals spent rushing", cell: (r) => num(r.q.rush_crystals), sort: (r) => r.q.rush_crystals || null, desc: true },
      { label: "Last flare-up", cell: (r) => fmtDay(r.q.last), sort: (r) => r.q.last, desc: true },
    ], rows, "No current member has a Quantum Star flare-up recorded.", { col: 2, dir: -1 }),
  ];
}

async function viewSearch(q) {
  const data = await api(`/api/players?name=${encodeURIComponent(q)}`);
  const players = data ? data.players : [];
  return [
    h("h1", {}, "Search"),
    h("p", { class: "muted" }, `Players matching “${q}”. Plain letters find styled names too: “tricky” finds Ƭʀιƈӄʏ.`),
    players.length
      ? h("ul", { class: "cards" }, players.map((p) => h("li", {}, playerLink(p.player_id, p.name),
          (p.aka || []).length ? h("span", { class: "muted" }, ` (${p.aka.join(", ")})`) : null,
          p.corporation_name ? h("div", { class: "muted" }, p.corporation_name) : null)))
      : h("p", { class: "muted" }, "No player found with that name."),
  ];
}

async function render() {
  const parts = location.hash.replace(/^#\/?/, "").split("/");
  app.replaceChildren(h("p", { class: "muted" }, "Loading…"));
  try {
    let nodes;
    if (parts[0] === "corp" && HEX64.test(parts[1] || "")) nodes = await viewCorp(parts[1]);
    else if (parts[0] === "player" && HEX64.test(parts[1] || "")) nodes = await viewPlayer(parts[1]);
    else if (parts[0] === "flareup" && HEX64.test(parts[1] || "") && /^\d{12}$/.test(parts[2] || "")) nodes = await viewFlareup(parts[1], parts[2]);
    else if (parts[0] === "whitestar" && HEX64.test(parts[1] || "") && HEX64.test(parts[2] || "")) nodes = await viewMatch(parts[1], parts[2]);
    else if (parts[0] === "whitestars") nodes = await viewWhiteStars();
    else if (parts[0] === "redstars" && /^\d{4}-\d{2}-\d{2}$/.test(parts[1] || "")) nodes = await viewRedStarEvent(parts[1]);
    else if (parts[0] === "redstars") nodes = await viewRedStars();
    else if (parts[0] === "quantumstars") nodes = await viewQuantumStars();
    else if (parts[0] === "members") {
      const sv = /^\d{4}-\d{2}-\d{2}$/.test(parts[1] || "") ? parts[1] : null;
      const cv = HEX64.test(parts[2] || "") ? parts[2] : null;
      const vv = MEMBER_VIEWS.some((v) => v.id === parts[3]) ? parts[3] : (sv ? "redstar" : "general");
      nodes = await viewMembers(sv, cv, vv);
    }
    else if (parts[0] === "tools") nodes = viewTools(parts[1] || "");
    else if (parts[0] === "about") nodes = await viewLore(parts[1] === "charter" ? "charter" : "history");
    else if (parts[0] === "history" || parts[0] === "charter") nodes = await viewLore(parts[0]); // old links
    else if (parts[0] === "search" && parts[1]) nodes = await viewSearch(decodeURIComponent(parts[1]).slice(0, 64));
    else nodes = await viewHome();
    app.replaceChildren(...nodes.flat(Infinity).filter((n) => n !== null && n !== undefined && n !== false));
    const title = nodes[0] && nodes[0].textContent;
    document.title = title && parts[0] ? `${title} · Titans Star Hub` : "Titans Star Hub";
    document.querySelectorAll("[data-nav]").forEach((a) => {
      const on = a.dataset.nav === (["whitestars", "redstars", "quantumstars", "members", "tools", "about"].includes(parts[0]) ? parts[0] : "");
      a.classList.toggle("on", on);
      if (on) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
    });
  } catch (err) {
    app.replaceChildren(h("p", { class: "error" }, "Couldn't load data. Please try again shortly."));
  }
}

// Search: suggestions as you type (styled names match plain letters), Enter for all results.
(() => {
  const form = document.getElementById("search");
  const input = document.getElementById("q");
  const list = h("ul", { class: "suggest", id: "q-suggest", role: "listbox", hidden: true });
  form.append(list);
  input.setAttribute("role", "combobox");
  input.setAttribute("aria-controls", "q-suggest");
  input.setAttribute("aria-expanded", "false");
  input.setAttribute("aria-autocomplete", "list");
  let items = [], active = -1, timer = null, seq = 0;
  const close = () => { list.hidden = true; input.setAttribute("aria-expanded", "false"); active = -1; };
  const mark = () => items.forEach((li, i) => li.setAttribute("aria-selected", String(i === active)));
  const go = (hash) => { close(); input.blur(); location.hash = hash; };
  input.addEventListener("input", () => {
    clearTimeout(timer);
    const q = input.value.trim();
    if (q.length < 2) { close(); return; }
    timer = setTimeout(async () => {
      const mine = ++seq;
      let data = null;
      try { data = await api(`/api/players?name=${encodeURIComponent(q)}`); } catch (e) { return; }
      if (mine !== seq) return;  // a newer query is on its way
      const found = (data ? data.players : []).slice(0, 8);
      items = found.map((p) => {
        const aka = (p.aka || []).length ? h("span", { class: "muted" }, ` (${p.aka.join(", ")})`) : null;
        const li = h("li", { role: "option" }, h("span", {}, p.name, aka), p.corporation_name ? h("span", { class: "muted" }, p.corporation_name) : null);
        li.addEventListener("mousedown", (e) => { e.preventDefault(); go(`#/player/${p.player_id}`); });
        li.dataset.id = p.player_id;
        return li;
      });
      list.replaceChildren(...(items.length ? items : [h("li", { class: "muted none" }, "No players found")]));
      list.hidden = false;
      input.setAttribute("aria-expanded", "true");
      active = -1;
    }, 180);
  });
  input.addEventListener("keydown", (e) => {
    if (list.hidden || !items.length) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      active = (active + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
      mark();
    } else if (e.key === "Escape") close();
  });
  input.addEventListener("blur", () => setTimeout(close, 100));
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    if (active >= 0 && items[active]) { go(`#/player/${items[active].dataset.id}`); return; }
    const q = input.value.trim();
    if (q) go(`#/search/${encodeURIComponent(q)}`);
  });
})();
window.addEventListener("hashchange", render);
render();
