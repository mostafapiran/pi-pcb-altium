// The page of a Pi PCB review. DATA holds the review; DATA.live is set while a program answers the page, DATA.live.kicad when that is KiCad.
const TEXT = {
  en: {
    findings: "Findings", makers: "Manufacturers", numbers: "Numbers", facts: "Facts", all: "All", language: "فارسی", why: "Why", fix: "Fix", basis: "Basis",
    rules: "Related rules", select: "Select in KiCad", mark: "Add DRC markers", quiet: "Checks without findings", none: "Nothing to show with this filter.",
    maker: "Manufacturer", fits: "fits", problems: "does not fit", unknown: "no published figure", chosen: "Judged against", undeclared: "No manufacturer is declared. The board is judged against the closest one in the list.",
    makersText: "The board as drawn, compared with the limits each manufacturer publishes. Limits change; open the page before ordering.",
    factsText: "Tell the review what the board file does not contain. Currents decide the track and via checks, voltages the spacing.",
    net: "Net", current: "Current (A)", voltage: "Voltage (V)", rerun: "Review again", download: "Download pi-pcb.json", save: "Save beside the board", auto: "closest in the list",
    ratsnest: "Routing", open: "Open connections", crossings: "Crossings of the open connections", placement: "Crossings if all signals ran straight", detour: "Track length over the shortest tree",
    vias: "Vias", detours: "Longest detours", length: "Length", shortest: "Shortest", ratio: "Ratio", buses: "Buses", spread: "Length spread", inversions: "Order inversions", hint: "Drag to move, wheel to zoom, double click to fit",
    more: "more not listed", waived: "accepted", working: "Working…", lost: "The program behind this page has ended. Start the review again to use this button.", marked: "Markers added to KiCad's design rules window: ",
    selected: "Selected in KiCad: ", nothing: "KiCad did not find these items any more. Review again after edits.", saved: "Saved: ", fromFile: "The review reads the board file. Save the board in your PCB program before you review it again.", layers: "copper layers", peak: "Densest spot", outside: "of one layer",
  },
  fa: {
    findings: "یافته‌ها", makers: "سازنده‌ها", numbers: "اعداد", facts: "اطلاعات برد", all: "همه", language: "English", why: "علت", fix: "اصلاح", basis: "مبنا",
    rules: "قواعد مرتبط", select: "انتخاب در KiCad", mark: "افزودن نشانگر DRC", quiet: "بررسی‌های بدون یافته", none: "با این فیلتر موردی نیست.",
    maker: "سازنده", fits: "قابل ساخت", problems: "ناسازگار", unknown: "بدون عدد منتشرشده", chosen: "مقایسه با", undeclared: "سازنده‌ای اعلام نشده است. برد با نزدیک‌ترین سازندهٔ فهرست سنجیده شد.",
    makersText: "مقایسهٔ برد فعلی با حدودی که هر سازنده منتشر کرده است. این حدود تغییر می‌کند؛ پیش از سفارش صفحهٔ سازنده را ببینید.",
    factsText: "آنچه در فایل برد نیست اینجا وارد کنید. جریان، بررسی ترک و ویا را ممکن می‌کند و ولتاژ، بررسی فاصله را.",
    net: "نت", current: "جریان (A)", voltage: "ولتاژ (V)", rerun: "بررسی دوباره", download: "دریافت pi-pcb.json", save: "ذخیره کنار برد", auto: "نزدیک‌ترین سازندهٔ فهرست",
    ratsnest: "مسیرکشی", open: "اتصال‌های باز", crossings: "تقاطع اتصال‌های باز", placement: "تقاطع‌ها اگر همهٔ سیگنال‌ها مستقیم بودند", detour: "طول ترک نسبت به کوتاه‌ترین درخت",
    vias: "ویا", detours: "بلندترین مسیرهای اضافه", length: "طول", shortest: "کوتاه‌ترین", ratio: "نسبت", buses: "گذرگاه‌ها", spread: "پراکندگی طول", inversions: "جابه‌جایی ترتیب", hint: "کشیدن برای جابه‌جایی، چرخ ماوس برای بزرگ‌نمایی، دوبار کلیک برای نمای کامل",
    more: "مورد دیگر فهرست نشده", waived: "پذیرفته‌شده", working: "در حال انجام…", lost: "برنامهٔ پشت این صفحه بسته شده است. برای استفاده از این دکمه بررسی را از نو اجرا کنید.", marked: "نشانگر اضافه‌شده به پنجرهٔ DRC در KiCad: ",
    selected: "انتخاب‌شده در KiCad: ", nothing: "KiCad این اجزا را پیدا نکرد. پس از ویرایش، بررسی را تکرار کنید.", saved: "ذخیره شد: ", fromFile: "بررسی از روی فایل برد انجام می‌شود. پیش از بررسی دوباره، برد را در نرم‌افزار طراحی ذخیره کنید.", layers: "لایهٔ مسی", peak: "شلوغ‌ترین نقطه", outside: "از یک لایه",
  },
};
const COLORS = { "F.Cu": "#d9574f", "B.Cu": "#5b93d6" };
const INNER = ["#7fc87f", "#ce7d2c", "#4fcbcb", "#db628b", "#a7a5c6", "#28ccd9", "#e8b2a7", "#f2eda1"];
const ORDER = ["safety", "error", "warning", "info"];
const state = { language: DATA.language || "en", tab: "findings", severity: "all", current: null, opened: new Set(), hidden: new Set() };
let facts = null;

const $ = (id) => document.getElementById(id);
const t = (key) => TEXT[state.language][key];
const both = (entry) => (entry ? entry[state.language] || entry.en : "");
function make(tag, options = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(options)) {
    if (key === "class") node.className = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (value !== undefined && value !== null && value !== false) node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat()) if (child !== null && child !== undefined) node.append(child);
  return node;
}
// Latin runs ("Board Setup", "zone GND B.Cu", "(154.3, 90.3)", "(H1، J2)") keep their own direction inside Persian sentences.
const LATIN = /\([^()\u0600-\u060b\u060d-\u06ff\u200c]*[0-9A-Za-z][^()\u0600-\u060b\u060d-\u06ff\u200c]*\)|[A-Za-z+/~][^\u0600-\u06ff\u200c]*|[<>]\d[\d.]*/g;
function sentence(text) {
  if (state.language !== "fa") return [text];
  const parts = [];
  let at = 0;
  for (const match of text.matchAll(LATIN)) {
    let run = match[0];
    if (!run.startsWith("(")) {
      run = run.split(/:\s+(?=[\d.])/)[0].replace(/[\s.,:;–-]+$/, "");
      while ((run.match(/\)/g) || []).length > (run.match(/\(/g) || []).length) run = run.slice(0, run.lastIndexOf(")")).trimEnd();
      while ((run.match(/\(/g) || []).length > (run.match(/\)/g) || []).length) run = run.slice(0, run.lastIndexOf("(")).trimEnd();
    }
    if (!run) continue;
    if (match.index > at) parts.push(text.slice(at, match.index));
    parts.push(make("bdi", { dir: "ltr" }, run));
    at = match.index + run.length;
  }
  parts.push(text.slice(at));
  return parts;
}
const tone = (finding) => (finding.status === "open" ? "open" : finding.severity);

function notice(text, bad = false) {
  $("notice").textContent = text;
  $("notice").className = bad ? "bad" : "";
  $("notice").hidden = !text;
}

async function ask(path, body) {
  if (!DATA.live) throw new Error(t("lost"));
  let answer;
  try {
    answer = await fetch(DATA.live.base + path, { method: "POST", headers: { "Content-Type": "application/json", "X-Pi-PCB-Token": DATA.live.token }, body: JSON.stringify(body || {}) });
  } catch (error) {
    throw new Error(t("lost"));
  }
  const data = await answer.json();
  if (!answer.ok) throw new Error(data.error || answer.statusText);
  return data;
}

// ---- header and tabs --------------------------------------------------------------------------
function renderHeader() {
  const { board, counts, verdict } = DATA.review;
  document.documentElement.lang = state.language;
  document.documentElement.dir = state.language === "fa" ? "rtl" : "ltr";
  $("board-name").textContent = board.name;
  $("board-facts").replaceChildren(make("bdi", { dir: "ltr" }, `${board.size_mm[0]} × ${board.size_mm[1]} mm`), ` · ${board.copper_layers.length} ${t("layers")} · `, make("bdi", { dir: "ltr" }, DATA.review.manufacturer.name));
  const words = DATA.words;
  const parts = [make("strong", {}, both(words.verdicts[verdict]))];
  for (const key of ORDER) if (counts[key]) parts.push(make("span", { class: key }, make("i", { class: "dot" }), ` ${both(words.severity[key])} ${counts[key]}`));
  if (counts.open) parts.push(make("span", { class: "open" }, make("i", { class: "dot" }), ` ${both(words.status.open)} ${counts.open}`));
  $("verdict").replaceChildren(...parts);
  $("language").textContent = t("language");
  $("again").textContent = t("rerun");
  $("again").hidden = !DATA.live;
  $("again").title = DATA.live && !DATA.live.kicad ? t("fromFile") : "";
  $("mark").textContent = t("mark");
  $("mark").hidden = !(DATA.live && DATA.live.kicad);
  $("hint").textContent = t("hint");
  $("tabs").replaceChildren(...["findings", "makers", "numbers", "facts"].map((name) => make("button", {
    type: "button", role: "tab", "aria-selected": String(state.tab === name), onclick: () => { state.tab = name; render(); },
  }, t(name))));
}

// ---- findings ---------------------------------------------------------------------------------
function renderFindings() {
  const { findings, checks } = DATA.review;
  const definitions = Object.fromEntries(DATA.definitions.checks.map((entry) => [entry.id, entry]));
  const nodes = [];
  const present = ORDER.filter((key) => findings.some((finding) => finding.severity === key));
  nodes.push(make("div", { class: "filters" }, ["all", ...present].map((key) => make("button", {
    type: "button", "aria-pressed": String(state.severity === key), onclick: () => { state.severity = key; render(); },
  }, key === "all" ? t("all") : both(DATA.words.severity[key])))));
  const shown = findings.filter((finding) => state.severity === "all" || finding.severity === state.severity);
  const groups = new Map();
  for (const finding of shown) {
    const key = finding.severity + finding.check;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(finding);
  }
  const sorted = [...groups.values()].sort((a, b) => ORDER.indexOf(a[0].severity) - ORDER.indexOf(b[0].severity));
  for (const group of sorted) {
    const definition = definitions[group[0].check];
    const key = group[0].severity + group[0].check;
    const open = state.opened.has(key) || group.length <= 3 || group.includes(state.current);
    const check = checks.find((entry) => entry.id === group[0].check);
    const box = make("div", { class: `group ${tone(group[0])}` }, make("button", {
      type: "button", "aria-expanded": String(open), onclick: () => { state.opened.has(key) ? state.opened.delete(key) : state.opened.add(key); render(); },
    }, make("i", { class: "dot" }), make("span", { class: "title" }, both(definition.title)), make("span", { class: "code" }, `${definition.id} · ${group.length}`)));
    if (open) {
      for (const finding of group) box.append(findingRow(finding));
      if (check && check.hidden_findings) box.append(make("p", { class: "advice" }, `+${check.hidden_findings} ${t("more")}`));
      box.append(advice(definition, group[0]));
    }
    nodes.push(box);
  }
  if (!sorted.length) nodes.push(make("p", { class: "text" }, t("none")));
  for (const remark of DATA.review.remarks || []) nodes.splice(1, 0, make("p", { class: "text" }, sentence(both(remark))));
  const quiet = checks.filter((entry) => !findings.some((finding) => finding.check === entry.id));
  nodes.push(make("h2", {}, t("quiet")), make("table", {}, make("tbody", {}, quiet.map((entry) => make("tr", {},
    make("td", { class: entry.status === "pass" ? "good" : "open" }, make("i", { class: "dot" })),
    make("td", {}, both(entry.title), make("div", { class: "text" }, entry.note ? both(entry.note) : `${both(DATA.words.status[entry.status])}: ${entry.examined}`)),
    make("td", { class: "n" }, make("bdi", { dir: "ltr" }, entry.id)))))));
  return nodes;
}
function findingRow(finding) {
  const row = make("div", {
    class: `finding ${finding.waived ? "waived" : ""}`, role: "button", tabindex: 0, "aria-current": String(state.current === finding),
    onclick: () => { state.current = finding; showPlaces(finding); render(); },
    onkeydown: (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); row.click(); } },
  }, sentence(finding.message[state.language]));
  if (finding.waived) row.append(` (${t("waived")}: ${finding.waived})`);
  if (state.current === finding && DATA.live && DATA.live.kicad && finding.items.length) {
    row.append(make("div", {}, make("button", { type: "button", class: "main", onclick: (event) => { event.stopPropagation(); selectInEditor(finding); } }, t("select"))));
  }
  return row;
}
function advice(definition, finding) {
  const box = make("div", { class: "advice" }, make("p", {}, make("b", {}, `${t("why")}: `), sentence(both(definition.why))), make("p", {}, make("b", {}, `${t("fix")}: `), sentence(finding.fix[state.language])));
  const sources = definition.limits.map((key) => DATA.limits[key].source);
  if (sources.length) {
    box.append(make("p", {}, make("b", {}, `${t("basis")}:`)), make("ul", { class: "basis", dir: "ltr" }, sources.map((source) => make("li", {},
      source.url ? make("a", { href: source.url, target: "_blank", rel: "noopener" }, source.document) : source.document,
      source.edition ? `, ${source.edition}` : "", source.locator ? ` · ${source.locator}` : ""))));
  }
  if (DATA.library && definition.rules.length) box.append(make("p", {}, make("b", {}, `${t("rules")}: `), make("bdi", { dir: "ltr" }, definition.rules.join(", "))));
  return box;
}
async function selectInEditor(finding) {
  try {
    const answer = await ask("/select", { items: finding.items });
    notice(answer.selected ? t("selected") + answer.selected : t("nothing"), !answer.selected);
  } catch (error) { notice(error.message, true); }
}

// ---- manufacturers ----------------------------------------------------------------------------
function renderMakers() {
  const { manufacturer, manufacturer_fit: fit } = DATA.review;
  const titles = Object.fromEntries(DATA.definitions.checks.map((entry) => [entry.id, both(entry.title)]));
  const named = (codes) => codes.map((code) => `${titles[code]} (${code})`).join(state.language === "fa" ? "، " : "; ");
  return [
    make("p", { class: "text" }, `${t("chosen")}: `, make("bdi", { dir: "ltr" }, manufacturer.name), manufacturer.declared ? "" : `. ${t("undeclared")}`),
    make("p", { class: "text" }, t("makersText")),
    make("table", {}, make("tbody", {}, fit.map((entry) => make("tr", {},
      make("td", { class: entry.problems.length ? "warning" : "good" }, make("i", { class: "dot" })),
      make("td", {}, make("a", { href: entry.source, target: "_blank", rel: "noopener" }, make("bdi", { dir: "ltr" }, entry.name)),
        make("div", { class: "text" }, entry.problems.length ? `${t("problems")}: ${named(entry.problems)}` : t("fits")),
        entry.unknown.length ? make("div", { class: "text" }, `${t("unknown")}: ${named(entry.unknown)}`) : ""))))),
  ];
}

// ---- numbers ----------------------------------------------------------------------------------
function renderNumbers() {
  const figures = DATA.review.metrics;
  const line = (name, value) => make("tr", {}, make("td", {}, name), make("td", { class: "n" }, make("bdi", { dir: "ltr" }, value === null || value === undefined ? "–" : String(value))));
  const nodes = [make("h2", {}, t("ratsnest")), make("table", {}, make("tbody", {},
    line(t("open"), figures.ratsnest.open_connections), line(t("crossings"), figures.ratsnest.crossings), line(t("placement"), figures.placement.crossings),
    line(t("detour"), figures.signal_nets.mean_detour), line(t("vias"), figures.tracks.vias), line(`${t("peak")} (${t("outside")})`, `${Math.round(figures.congestion.peak * 100)}%`)))];
  if (figures.worst_detours.length) {
    nodes.push(make("h2", {}, t("detours")), make("table", {}, make("thead", {}, make("tr", {}, [t("net"), t("length"), t("shortest"), t("ratio"), t("vias")].map((name) => make("th", {}, name)))),
      make("tbody", {}, figures.worst_detours.map((row) => make("tr", {}, make("td", {}, make("bdi", { dir: "ltr" }, row.net)), make("td", { class: "n" }, row.length_mm), make("td", { class: "n" }, row.shortest_mm), make("td", { class: "n" }, row.detour), make("td", { class: "n" }, row.vias))))));
  }
  if (figures.buses.length) {
    nodes.push(make("h2", {}, t("buses")), make("table", {}, make("thead", {}, make("tr", {}, [t("net"), "", t("spread"), t("inversions")].map((name) => make("th", {}, name)))),
      make("tbody", {}, figures.buses.map((row) => make("tr", {}, make("td", {}, make("bdi", { dir: "ltr" }, row.bus)), make("td", { class: "n" }, make("bdi", { dir: "ltr" }, `${row.routed}/${row.nets}`)), make("td", { class: "n" }, row.spread_mm === undefined ? "–" : make("bdi", { dir: "ltr" }, `${row.spread_mm} mm`)),
        make("td", { class: "n" }, row.order_inversions ? make("bdi", { dir: "ltr" }, `${row.order_inversions.inversions}/${row.order_inversions.of} (${row.order_inversions.between.join("–")})`) : "–"))))));
  }
  return nodes;
}

// ---- facts ------------------------------------------------------------------------------------
function startFacts() {
  const nets = {};
  for (const [name, entry] of Object.entries(DATA.review.profile.nets || {})) nets[name] = { ...entry };
  facts = { ...(DATA.live && DATA.live.profile ? DATA.live.profile : {}), nets };
}
function profileToSend() {
  const nets = {};
  for (const [name, entry] of Object.entries(facts.nets)) {
    const kept = Object.fromEntries(Object.entries(entry).filter(([, value]) => value !== null && value !== undefined && value !== ""));
    if (Object.keys(kept).length) nets[name] = kept;
  }
  return { schema: "pi-pcb/profile/1", ...facts, language: state.language, nets };
}
function renderFacts() {
  if (!facts) startFacts();
  const field = (net, key, inferred) => make("input", {
    type: "number", step: "any", min: key === "current" ? 0 : undefined, "aria-label": `${net} ${t(key)}`, placeholder: inferred ?? "", value: facts.nets[net]?.[key] ?? "",
    onchange: (event) => { facts.nets[net] = { ...facts.nets[net], [key]: event.target.value === "" ? null : Number(event.target.value) }; },
  });
  const choose = make("select", { "aria-label": t("maker"), onchange: (event) => { if (event.target.value) facts.fab = event.target.value; else delete facts.fab; } },
    make("option", { value: "" }, t("auto")), Object.entries(DATA.fabs).map(([key, fab]) => make("option", { value: key, selected: facts.fab === key }, fab.name)));
  const nodes = [make("p", { class: "text" }, t("factsText"), DATA.live && !DATA.live.kicad ? ` ${t("fromFile")}` : ""), make("label", {}, `${t("maker")}: `, choose), make("h2", {}, t("net")),
    make("table", {}, make("thead", {}, make("tr", {}, [t("net"), t("current"), t("voltage")].map((name) => make("th", {}, name)))),
      make("tbody", {}, DATA.review.supplies.map((row) => make("tr", {}, make("td", {}, make("bdi", { dir: "ltr" }, row.net)), make("td", {}, field(row.net, "current")), make("td", {}, field(row.net, "voltage", row.voltage))))))];
  const buttons = make("div", { class: "row" });
  if (DATA.live) buttons.append(make("button", { type: "button", class: "main", onclick: rerun }, t("rerun")));
  if (DATA.live && DATA.live.can_save) buttons.append(make("button", { type: "button", onclick: saveProfile }, t("save")));
  buttons.append(make("button", { type: "button", onclick: downloadProfile }, t("download")));
  nodes.push(buttons);
  return nodes;
}
async function rerun() {
  if (!facts) startFacts();
  notice(t("working"));
  try {
    const answer = await ask("/review", { profile: profileToSend() });
    DATA.review = answer.review;
    DATA.drawing = answer.drawing;
    state.current = null;
    notice("");
    state.tab = "findings";
    prepareDrawing();
    render();
    draw();
  } catch (error) { notice(error.message, true); }
}
async function saveProfile() {
  try { notice(t("saved") + (await ask("/save-profile", { profile: profileToSend() })).path); } catch (error) { notice(error.message, true); }
}
function downloadProfile() {
  const link = make("a", { href: URL.createObjectURL(new Blob([JSON.stringify(profileToSend(), null, 2)], { type: "application/json" })), download: "pi-pcb.json" });
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

function render() {
  renderHeader();
  const pages = { findings: renderFindings, makers: renderMakers, numbers: renderNumbers, facts: renderFacts };
  const box = $("content");
  const top = box.scrollTop;
  box.replaceChildren(...pages[state.tab]());
  box.scrollTop = top;
}

// ---- the board --------------------------------------------------------------------------------
const canvas = $("board");
const pen = canvas.getContext("2d");
const view = { scale: 1, x: 0, y: 0 };
let shapes = {};
const colorOf = (layer) => COLORS[layer] || INNER[(Number(layer.replace(/\D/g, "")) - 1) % INNER.length] || "#999";
function pathOf(points, path = new Path2D(), close = true) {
  path.moveTo(points[0], points[1]);
  for (let index = 2; index < points.length; index += 2) path.lineTo(points[index], points[index + 1]);
  if (close) path.closePath();
  return path;
}
function prepareDrawing() {
  shapes = {};
  for (const [layer, content] of Object.entries(DATA.drawing.layers)) {
    const zones = new Path2D(), pads = new Path2D(), widths = new Map();
    for (const zone of content.zones) if (zone.length > 5) pathOf(zone, zones);
    for (const pad of content.pads) if (pad.length > 5) pathOf(pad, pads);
    for (const [x0, y0, x1, y1, width] of content.tracks) {
      if (!widths.has(width)) widths.set(width, new Path2D());
      widths.get(width).moveTo(x0, y0);
      widths.get(width).lineTo(x1, y1);
    }
    shapes[layer] = { zones, pads, widths };
  }
  const edges = new Path2D(), rings = new Path2D(), holes = new Path2D();
  for (const edge of DATA.drawing.edges) pathOf(edge, edges, false);
  for (const [outline, x, y, drill] of DATA.drawing.through) {
    if (outline.length > 5) pathOf(outline, rings);
    if (drill) { holes.moveTo(x + drill / 2, y); holes.arc(x, y, drill / 2, 0, 7); }
  }
  for (const [x, y, diameter, drill] of DATA.drawing.vias) {
    rings.moveTo(x + diameter / 2, y); rings.arc(x, y, diameter / 2, 0, 7);
    holes.moveTo(x + drill / 2, y); holes.arc(x, y, drill / 2, 0, 7);
  }
  shapes.common = { edges, rings, holes };
  $("layers").replaceChildren(...Object.keys(DATA.drawing.layers).map((layer) => make("label", {}, make("input", {
    type: "checkbox", checked: !state.hidden.has(layer), onchange: (event) => { event.target.checked ? state.hidden.delete(layer) : state.hidden.add(layer); draw(); },
  }), make("i", { style: `background:${colorOf(layer)}` }), (DATA.drawing.titles || {})[layer] || layer)));
}
function fit(bounds = DATA.drawing.bounds, margin = 0.06) {
  const width = canvas.clientWidth, height = canvas.clientHeight;
  const spanX = Math.max(bounds[2] - bounds[0], 1), spanY = Math.max(bounds[3] - bounds[1], 1);
  view.scale = Math.min(width / spanX, height / spanY) * (1 - 2 * margin);
  view.x = width / 2 - ((bounds[0] + bounds[2]) / 2) * view.scale;
  view.y = height / 2 - ((bounds[1] + bounds[3]) / 2) * view.scale;
}
let waiting = false;
function draw() {
  if (waiting) return;
  waiting = true;
  requestAnimationFrame(() => { waiting = false; paint(); });
}
function paint() {
  const ratio = window.devicePixelRatio || 1;
  const width = canvas.clientWidth, height = canvas.clientHeight;
  if (canvas.width !== Math.round(width * ratio) || canvas.height !== Math.round(height * ratio)) {
    canvas.width = Math.round(width * ratio); canvas.height = Math.round(height * ratio);
  }
  pen.setTransform(1, 0, 0, 1, 0, 0);
  pen.clearRect(0, 0, canvas.width, canvas.height);
  pen.setTransform(view.scale * ratio, 0, 0, view.scale * ratio, view.x * ratio, view.y * ratio);
  pen.lineCap = "round";
  for (const layer of Object.keys(DATA.drawing.layers).reverse()) {
    if (state.hidden.has(layer)) continue;
    const { zones, pads, widths } = shapes[layer];
    pen.fillStyle = pen.strokeStyle = colorOf(layer);
    pen.globalAlpha = 0.22; pen.fill(zones, "evenodd");
    pen.globalAlpha = 0.85; pen.fill(pads);
    for (const [size, path] of widths) { pen.lineWidth = Math.max(size, 0.6 / view.scale); pen.stroke(path); }
  }
  pen.globalAlpha = 1;
  pen.fillStyle = "#c9a227"; pen.fill(shapes.common.rings);
  pen.fillStyle = "#07130f"; pen.fill(shapes.common.holes);
  pen.strokeStyle = "#d8dfae"; pen.lineWidth = 1.4 / view.scale; pen.stroke(shapes.common.edges);
  if (view.scale * 1000 > 9) {
    pen.fillStyle = "#e9efe9"; pen.textAlign = "center"; pen.textBaseline = "middle";
    pen.font = `${11 / view.scale}px "Segoe UI", sans-serif`;
    for (const [name, x, y, , box] of DATA.drawing.parts) {
      const room = Math.max(box[2] - box[0], box[3] - box[1]) * view.scale;
      if (room > 6 * name.length) pen.fillText(name, x, y);          // a name wider than its part only covers the neighbours
    }
  }
  if (state.current) {
    pen.strokeStyle = "#ffe14d"; pen.fillStyle = "rgba(255, 225, 77, .18)"; pen.lineWidth = 2.2 / view.scale;
    for (const [x, y] of state.current.places) { pen.beginPath(); pen.arc(x * 1000, y * 1000, 11 / view.scale, 0, 7); pen.fill(); pen.stroke(); }
  }
}
function showPlaces(finding) {
  const places = finding.places.length ? finding.places : finding.at ? [finding.at] : [];
  if (!places.length) return;
  const near = places.slice(0, 40);
  const xs = near.map((place) => place[0] * 1000), ys = near.map((place) => place[1] * 1000);
  const pad = 4000;
  fit([Math.min(...xs) - pad, Math.min(...ys) - pad, Math.max(...xs) + pad, Math.max(...ys) + pad], 0.05);
  if (finding.layer) state.hidden.delete(finding.layer);
  draw();
}
let grip = null;
canvas.addEventListener("pointerdown", (event) => { grip = [event.clientX, event.clientY]; canvas.setPointerCapture(event.pointerId); });
canvas.addEventListener("pointermove", (event) => { if (!grip) return; view.x += event.clientX - grip[0]; view.y += event.clientY - grip[1]; grip = [event.clientX, event.clientY]; draw(); });
canvas.addEventListener("pointerup", () => { grip = null; });
canvas.addEventListener("dblclick", () => { fit(); draw(); });
function zoom(factor, x, y) { view.x = x - (x - view.x) * factor; view.y = y - (y - view.y) * factor; view.scale *= factor; draw(); }
canvas.addEventListener("wheel", (event) => { event.preventDefault(); const box = canvas.getBoundingClientRect(); zoom(Math.exp(-event.deltaY * 0.0015), event.clientX - box.left, event.clientY - box.top); }, { passive: false });
canvas.addEventListener("keydown", (event) => {
  const steps = { ArrowLeft: [40, 0], ArrowRight: [-40, 0], ArrowUp: [0, 40], ArrowDown: [0, -40] };
  if (steps[event.key]) { view.x += steps[event.key][0]; view.y += steps[event.key][1]; draw(); event.preventDefault(); }
  if (event.key === "+" || event.key === "=") zoom(1.25, canvas.clientWidth / 2, canvas.clientHeight / 2);
  if (event.key === "-") zoom(0.8, canvas.clientWidth / 2, canvas.clientHeight / 2);
});
new ResizeObserver(() => { if (!state.current) fit(); draw(); }).observe(canvas);

$("language").addEventListener("click", () => { state.language = state.language === "fa" ? "en" : "fa"; render(); });
$("again").addEventListener("click", rerun);
$("mark").addEventListener("click", async () => {
  try { notice(t("marked") + (await ask("/mark", {})).markers); } catch (error) { notice(error.message, true); }
});
if (DATA.live) setInterval(() => { fetch(DATA.live.base + "/alive", { headers: { "X-Pi-PCB-Token": DATA.live.token } }).catch(() => {}); }, 5000);
if (["findings", "makers", "numbers", "facts"].includes(location.hash.slice(1))) state.tab = location.hash.slice(1);
prepareDrawing();
fit();
render();
draw();
