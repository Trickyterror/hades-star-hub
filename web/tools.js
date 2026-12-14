// Titans Star Hub tools: calculators that run entirely in the browser.
// Nothing typed or pasted here is sent anywhere. Uses h(), table() and fmtNum() from app.js.
"use strict";

// ---- Chain Ray (from the corp's Titan_ChainRay_Calc workbook) --------------------------
// level: [damage, support damage, added distance]
const CHAIN_RAY = {
  "Chain Ray": {
    6: [1080, 1296, 10], 7: [1224, 1464, 12], 8: [1404, 1680, 14], 9: [1620, 1944, 16], 10: [1884, 2256, 18],
    11: [2160, 2592, 20], 12: [2484, 2976, 23], 13: [2844, 3408, 26], 14: [3300, 3960, 29], 15: [3780, 4536, 32],
  },
  "Chain Ray Turret": {
    1: [900, 900, 7], 2: [960, 960, 8], 3: [1020, 1020, 9], 4: [1080, 1080, 10], 5: [1224, 1224, 12],
    6: [1404, 1404, 14], 7: [1620, 1620, 16], 8: [1884, 1884, 18], 9: [2160, 2160, 20], 10: [2484, 2484, 23],
    11: [2844, 2844, 26], 12: [3300, 3300, 29], 13: [3780, 3780, 32], 14: [4200, 4200, 32], 15: [4800, 4800, 32],
  },
};
const CR_BASE_DISTANCE = 160;

function chainRayResult(slots) {
  const stat = (s) => (s.type === "None" ? [0, 0, 0] : CHAIN_RAY[s.type][s.level]);
  const [primary, ...supports] = slots;
  const used = supports.filter((s) => s.type !== "None");
  return {
    damage: stat(primary)[0] + used.reduce((t, s) => t + stat(s)[1], 0),
    distance: CR_BASE_DISTANCE + used.reduce((t, s) => t + stat(s)[2], 0),  // the primary adds none
    supporters: used.length,
    rows: slots.map((s, i) => ({ ...s, base: i === 0 ? stat(s)[0] : 0, support: i ? stat(s)[1] : 0, added: i ? stat(s)[2] : 0 })),
  };
}

function viewChainRay() {
  const slots = [
    { label: "Primary", type: "Chain Ray Turret", level: 11, none: false },
    { label: "Support #1", type: "None", level: 13, none: true },
    { label: "Support #2", type: "None", level: 11, none: true },
  ];
  const out = { damage: h("span", { class: "big gold" }), distance: h("span", { class: "big" }), supporters: h("span", { class: "big" }) };
  const tbody = h("tbody", {});
  const levelsFor = (type) => (type === "None" ? [] : Object.keys(CHAIN_RAY[type]).map(Number));
  const update = () => {
    const r = chainRayResult(slots);
    out.damage.textContent = fmtNum(r.damage);
    out.distance.textContent = fmtNum(r.distance);
    out.supporters.textContent = `${r.supporters} / 2`;
    r.rows.forEach((row, i) => {
      const cells = tbody.children[i].children;
      cells[3].textContent = i === 0 ? fmtNum(row.base) : "–";
      cells[4].textContent = i ? fmtNum(row.support) : "–";
      cells[5].textContent = i ? `+${row.added}` : "–";
    });
  };
  slots.forEach((s) => {
    const typeSel = h("select", { "aria-label": `${s.label} weapon` },
      [...(s.none ? ["None"] : []), ...Object.keys(CHAIN_RAY)].map((t) => h("option", { value: t, selected: t === s.type }, t)));
    const levelSel = h("select", { "aria-label": `${s.label} level` });
    const fillLevels = () => {
      const lv = levelsFor(s.type);
      if (lv.length && !lv.includes(s.level)) s.level = lv[lv.length - 1];
      levelSel.replaceChildren(...lv.map((l) => h("option", { value: l, selected: l === s.level }, `Level ${l}`)));
      levelSel.disabled = !lv.length;
    };
    typeSel.addEventListener("change", () => { s.type = typeSel.value; fillLevels(); update(); });
    levelSel.addEventListener("change", () => { s.level = Number(levelSel.value); update(); });
    fillLevels();
    tbody.append(h("tr", {}, h("th", { scope: "row" }, s.label), h("td", {}, typeSel), h("td", {}, levelSel), h("td", {}), h("td", {}), h("td", {})));
  });
  update();
  return [
    h("h1", {}, "Chain Ray calculator"),
    h("p", { class: "muted" }, "White Star damage and reach for a Chain Ray (or turret) with up to two supporting Chain Rays."),
    h("div", { class: "stats" },
      h("div", { class: "feature" }, out.damage, h("span", {}, "Total damage"), h("span", { class: "small" }, "primary damage + support damage")),
      h("div", {}, out.distance, h("span", {}, "Total distance"), h("span", { class: "small" }, `${CR_BASE_DISTANCE} + supports' added distance`)),
      h("div", {}, out.supporters, h("span", {}, "Supporters"), h("span", { class: "small" }, "at most 2"))),
    h("h2", {}, "Weapons"),
    h("div", { class: "table-wrap tool" }, h("table", {},
      h("thead", {}, h("tr", {}, ["Slot", "Weapon", "Level", "Damage", "Support damage", "Added distance"].map((x) => h("th", { scope: "col" }, x)))),
      tbody)),
    h("p", { class: "muted" }, "The primary weapon adds no distance; each supporting Chain Ray adds its distance to the base 160."),
    h("details", { class: "data" }, h("summary", {}, "Weapon reference"),
      table(["Weapon", "Level", "Damage", "Support damage", "Added distance"],
        Object.entries(CHAIN_RAY).flatMap(([t, lv]) => Object.entries(lv).map(([l, v]) => [t, l, fmtNum(v[0]), fmtNum(v[1]), `+${v[2]}`])), "")),
  ];
}

// ---- Hydrogen (from the corp's Hydrogen_Calculator workbook) ---------------------------
// Module level 0-15: Genesis hydrogen, Enrich multiplier, Hydrogen Replicator multiplier.
const GENESIS = [0, 60, 70, 80, 90, 100, 120, 140, 160, 180, 200, 240, 280, 320, 400, 500];
const ENRICH = [1, 1.01, 1.02, 1.03, 1.04, 1.05, 1.06, 1.08, 1.1, 1.12, 1.16, 1.2, 1.24, 1.28, 1.32, 1.4];
const HREP = [1, 1.04, 1.08, 1.12, 1.16, 1.2, 1.25, 1.3, 1.35, 1.4, 1.45, 1.5, 1.6, 1.7, 1.8, 2];
const GENESIS_COUNTED = 7;  // only the 7 strongest Genesis modules count
const PLANETS = [["No planet in the sector", 1], ["Level 1 planet", 2], ["Level 5 planet", 3], ["Level 10 planet", 6]];
const DEPOSITS = [["Level 1 planet", 300], ["Level 5 planet", 750], ["Level 10 planet", 150]];
const clampLv = (v) => Math.max(0, Math.min(15, Math.round(Number(v) || 0)));

function hydrogenResult(miners) {
  const on = miners.filter((m) => m.on);
  const genesis = on.map((m) => GENESIS[clampLv(m.genesis)]).sort((a, b) => b - a).slice(0, GENESIS_COUNTED).reduce((t, v) => t + v, 0);
  const enrich = on.reduce((t, m) => t * ENRICH[clampLv(m.enrich)], 1);
  return { genesis, enrich, base: genesis * enrich, counted: Math.min(on.length, GENESIS_COUNTED), selected: on.length };
}

// Reads the bot's %export table (tab- or comma-separated, with a header row). Runs in the browser only.
function parseExport(text) {
  const lines = text.split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
  if (lines.length < 2) return [];
  const sep = lines[0].includes("\t") ? "\t" : lines[0].includes(";") ? ";" : ",";
  const split = (l) => l.split(sep).map((c) => c.trim().replace(/^"|"$/g, ""));
  const head = split(lines[0]).map((x) => x.toLowerCase());
  const col = (n) => head.indexOf(n);
  const [name, gen, enr, rep, miner] = ["name", "genesis", "enrich", "hydroreplicator", "miner"].map(col);
  if (name < 0 || gen < 0) return [];
  return lines.slice(1).map(split).filter((r) => r[name]).slice(0, 40).map((r) => ({
    on: true, name: r[name].slice(0, 40), genesis: clampLv(r[gen]), enrich: clampLv(enr >= 0 ? r[enr] : 0),
    hrep: clampLv(rep >= 0 ? r[rep] : 0), miner: miner >= 0 ? clampLv(r[miner]) : null,
  }));
}

const HYDRO_KEY = "tsh-hydrogen-miners";
function loadMiners() {
  try {
    const saved = JSON.parse(localStorage.getItem(HYDRO_KEY) || "null");
    if (Array.isArray(saved) && saved.length) return saved.slice(0, 40);
  } catch (e) { /* storage unavailable: start fresh */ }
  return [{ on: true, name: "", genesis: 10, enrich: 10, hrep: 10, miner: null }];
}
function saveMiners(miners) {
  try { localStorage.setItem(HYDRO_KEY, JSON.stringify(miners)); } catch (e) { /* not kept between visits */ }
}

function viewHydrogen() {
  let miners = loadMiners();
  let depositor = 0;
  const levelSelect = (value, label, onChange) => {
    const sel = h("select", { "aria-label": label }, Array.from({ length: 16 }, (_, l) => h("option", { value: l, selected: l === value }, l)));
    sel.addEventListener("change", () => onChange(Number(sel.value)));
    return sel;
  };
  const tbody = h("tbody", {});
  const results = h("div", {});
  const deposit = h("div", {});
  const customAmount = h("input", { type: "number", min: 0, step: 1, inputmode: "numeric", placeholder: "Custom amount", "aria-label": "Custom hydrogen amount" });
  customAmount.addEventListener("input", () => renderDeposit());

  function renderResults() {
    const r = hydrogenResult(miners);
    results.replaceChildren(
      h("div", { class: "stats" },
        h("div", { class: "feature" }, h("span", { class: "big gold" }, fmtNum(Math.round(r.base))), h("span", {}, "Hydrogen per sector (no planet)"),
          h("span", { class: "small" }, `${r.selected} miner${r.selected === 1 ? "" : "s"} contributing`)),
        h("div", {}, h("span", { class: "big" }, fmtNum(r.genesis)), h("span", {}, "Genesis total"), h("span", { class: "small" }, `best ${r.counted} of up to ${GENESIS_COUNTED}`)),
        h("div", {}, h("span", { class: "big" }, `×${r.enrich.toFixed(2)}`), h("span", {}, "Enrich multiplier"), h("span", { class: "small" }, "every contributing Enrich"))),
      h("div", { class: "table-wrap" }, h("table", {},
        h("thead", {}, h("tr", {}, h("th", { scope: "col" }, "Sector"), h("th", { scope: "col" }, "Multiplier"), h("th", { scope: "col" }, "Hydrogen"))),
        h("tbody", {}, PLANETS.map(([label, x]) => h("tr", {}, h("td", {}, label), h("td", {}, `×${x}`), h("td", {}, h("b", {}, fmtNum(Math.round(r.base * x))))))))));
  }

  function renderDeposit() {
    const m = miners[depositor] || miners[0];
    const mult = m ? HREP[clampLv(m.hrep)] : 1;
    const custom = Number(customAmount.value);
    const rows = [...DEPOSITS, ...(custom > 0 ? [["Custom amount", custom]] : [])];
    const pick = h("select", { "aria-label": "Miner depositing hydrogen" },
      miners.map((x, i) => h("option", { value: i, selected: i === depositor }, `${x.name || `Miner ${i + 1}`} (H-Rep ${clampLv(x.hrep)})`)));
    pick.addEventListener("change", () => { depositor = Number(pick.value); renderDeposit(); });
    deposit.replaceChildren(
      h("div", { class: "filters" }, pick, customAmount),
      h("p", { class: "muted" }, `Hydrogen Replicator ×${mult.toFixed(2)}: the planet receives that much more than the miner drops off.`),
      h("div", { class: "table-wrap" }, h("table", {},
        h("thead", {}, h("tr", {}, h("th", { scope: "col" }, "Target"), h("th", { scope: "col" }, "Needed"), h("th", { scope: "col" }, "Miner deposits"))),
        h("tbody", {}, rows.map(([label, need]) => h("tr", {}, h("td", {}, label), h("td", {}, fmtNum(need)), h("td", {}, h("b", {}, fmtNum(Math.ceil(need / mult))))))))));
  }

  function renderRows() {
    tbody.replaceChildren(...miners.map((m, i) => {
      const on = h("input", { type: "checkbox", checked: m.on, "aria-label": "Contributing" });
      on.addEventListener("change", () => { m.on = on.checked; changed(false); });
      const name = h("input", { type: "text", value: m.name, maxlength: 40, placeholder: `Miner ${i + 1}`, "aria-label": "Name" });
      name.addEventListener("input", () => { m.name = name.value; changed(false); });
      const del = h("button", { type: "button", class: "icon", "aria-label": `Remove ${m.name || `miner ${i + 1}`}` }, "✕");
      del.addEventListener("click", () => { miners.splice(i, 1); if (!miners.length) miners = loadDefault(); depositor = 0; changed(true); });
      return h("tr", {}, h("td", {}, on), h("td", {}, name),
        h("td", {}, levelSelect(m.genesis, "Genesis level", (v) => { m.genesis = v; changed(false); })),
        h("td", {}, levelSelect(m.enrich, "Enrich level", (v) => { m.enrich = v; changed(false); })),
        h("td", {}, levelSelect(m.hrep, "Hydrogen Replicator level", (v) => { m.hrep = v; changed(false); })),
        h("td", {}, del));
    }));
  }
  const loadDefault = () => [{ on: true, name: "", genesis: 10, enrich: 10, hrep: 10, miner: null }];
  function changed(rows) {
    saveMiners(miners);
    if (rows) renderRows();
    renderResults();
    renderDeposit();
  }

  const add = h("button", { type: "button", class: "more" }, "+ Add miner");
  add.addEventListener("click", () => { if (miners.length < 40) miners.push({ on: true, name: "", genesis: 10, enrich: 10, hrep: 10, miner: null }); changed(true); });
  const clear = h("button", { type: "button", class: "more ghost" }, "Clear");
  clear.addEventListener("click", () => { miners = loadDefault(); depositor = 0; changed(true); });
  const paste = h("textarea", { rows: 4, placeholder: "Paste the output of %export from Discord here (with its header row)…", "aria-label": "Paste %export output" });
  const pasteMsg = h("p", { class: "muted small" });
  const usePaste = h("button", { type: "button", class: "more" }, "Use pasted players");
  usePaste.addEventListener("click", () => {
    const found = parseExport(paste.value);
    if (!found.length) { pasteMsg.textContent = "Couldn't read that: it needs the header row with Name, genesis, enrich and hydroreplicator columns."; return; }
    miners = found; depositor = 0; paste.value = "";
    pasteMsg.textContent = `Loaded ${found.length} players. Untick anyone not mining this sector.`;
    changed(true);
  });

  renderRows(); renderResults(); renderDeposit();
  return [
    h("h1", {}, "Hydrogen calculator"),
    h("p", { class: "muted" }, "Hydrogen from a White Star sector: the best 7 Genesis modules, multiplied by every Enrich, then by the planet in the sector."),
    h("h2", {}, "Miners"),
    h("div", { class: "table-wrap tool" }, h("table", {},
      h("thead", {}, h("tr", {}, ["Mining", "Player", "Genesis", "Enrich", "H-Rep", ""].map((x) => h("th", { scope: "col" }, x)))), tbody)),
    h("div", { class: "tool-actions" }, add, clear),
    h("details", { class: "data" }, h("summary", {}, "Fill from Discord %export"),
      h("p", { class: "muted" }, "Run %export in Discord and paste the table here. It's read in your browser only and never sent anywhere."),
      paste, h("div", { class: "tool-actions" }, usePaste), pasteMsg),
    h("h2", {}, "Hydrogen output"), results,
    h("h2", {}, "Hydrogen to deposit"),
    h("p", { class: "muted" }, "How much a miner must drop off for a planet's requirement, after their Hydrogen Replicator bonus."),
    deposit,
    h("details", { class: "data" }, h("summary", {}, "Module levels"),
      table(["Level", "Genesis", "Enrich", "H-Rep"], GENESIS.map((g, l) => [l, fmtNum(g), `×${ENRICH[l]}`, `×${HREP[l]}`]), "")),
  ];
}

function viewTools(which) {
  if (which === "chainray") return viewChainRay();
  if (which === "hydrogen") return viewHydrogen();
  const card = (href, title, text) => h("li", { class: "tool-card" }, h("a", { href }, title), h("p", { class: "muted" }, text));
  return [
    h("h1", {}, "Tools"),
    h("ul", { class: "cards" },
      card("#/tools/chainray", "Chain Ray calculator", "Damage and distance for a Chain Ray or turret with up to two supporting Chain Rays."),
      card("#/tools/hydrogen", "Hydrogen calculator", "Hydrogen per White Star sector from your miners' Genesis and Enrich, and how much to deposit with H-Rep.")),
  ];
}
