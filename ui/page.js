import * as gl from "./lib/maplibre-gl.mjs";
import {area, colour, drawn, image, label, swatch} from "./symbols.js";

const $ = (id) => document.getElementById(id), el = (tag, props = {}, ...kids) => { const e = Object.assign(document.createElement(tag), props); e.append(...kids); return e; };
const copy = (x) => structuredClone(x), same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const TOKEN = document.querySelector("meta[name=token]").content;
const EMPTY = {type: "FeatureCollection", features: []};
const GROUPS = {names: "Place names", summits: "Summits, passes, huts", paths: "Paths and walking routes", roads: "Roads", railways: "Railways", buildings: "Buildings",
  works: "Constructions and symbols", water: "Water", vegetation: "Vegetation", terrain: "Relief and ground", slopes: "Slopes for ski touring", limits: "Limits"};
const PART = {area: "areas", line: "lines", point: "points"};
// Garmin zoom steps: metres in a pixel of the watch from which each appears, and the scale the watch shows then
const STEPS = {24: [3.3, "200 m and closer"], 23: [6, "up to 500 m"], 22: [12, "up to 1 km"], 21: [20, "up to 1.5 km"], 20: [39, "up to 3 km"], 18: [110, "up to 8 km"], 16: [900, "always"]};
const SCALES = [80, 120, 200, 300, 500, 800, 1000, 2000, 3000, 5000];       // metres
const BAR = 85;                                                             // length of the scale bar on the watch, in pixels
const UNIT = 360 / 2 ** 24 * 2048, WIDE = 5 * UNIT, HIGH = 3 * UNIT;        // tiles, as in ossau.py

let S, name, spec, saved, style, styleName, styleSaved, previews = {near: null, wide: null}, version = 0, stale = false, drawing = false, polling;

// ---------------------------------------------------------------- server

async function ask(path, body) {
  let r;
  try {
    r = await fetch("/api/" + path, body ? {method: "POST", headers: {"X-Token": TOKEN}, body: JSON.stringify(body)} : {});
  } catch {
    throw new Error("The program does not answer. Start it again in the Terminal: ./ossau ui");
  }
  const d = await r.json();
  if (!r.ok) throw new Error(d.error);
  return d;
}

let quiet;
function say(text, bad = false, stay = false) {
  $("say").textContent = text; $("say").hidden = !text; $("say").className = bad ? "bad" : "";
  clearTimeout(quiet);
  if (text && !stay) quiet = setTimeout(() => say(""), bad ? 9000 : 3500);
}
const attempt = (work) => async (...a) => { try { await work(...a); } catch (e) { say(e.message, true); } };

function remember(k, v) { try { localStorage.setItem("ossau." + k, JSON.stringify(v)); } catch { /* private window */ } }
function recall(k) { try { return JSON.parse(localStorage.getItem("ossau." + k)); } catch { return null; } }

// ---------------------------------------------------------------- the map

const wms = (l, f, s = "normal") => `https://data.geopf.fr/wmts?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0&LAYER=${l}&STYLE=${s}&TILEMATRIXSET=PM&FORMAT=image/${f}&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}`;
const BACKS = {
  ign: ["Plan IGN", wms("GEOGRAPHICALGRIDSYSTEMS.PLANIGNV2", "png"), 18, "IGN"],
  osm: ["OpenStreetMap", "https://tile.openstreetmap.org/{z}/{x}/{y}.png", 19, "© OpenStreetMap contributors"],
  photo: ["Aerial photos (IGN)", wms("ORTHOIMAGERY.ORTHOPHOTOS", "jpeg"), 19, "IGN"],
  scan25: ["My SCAN 25", location.origin + "/tiles/{z}/{x}/{y}", 16, "IGN SCAN 25"],
  none: ["No background"],
};
const map = new gl.Map({container: "map", style: {version: 8, sources: {}, layers: [{id: "paper", type: "background", paint: {"background-color": "#e9edf0"}}]},
  center: [1.6, 43.6], zoom: 6, maxZoom: 18, dragRotate: false, pitchWithRotate: false, attributionControl: {compact: true}});
map.touchZoomRotate.disableRotation();
map.addControl(new gl.NavigationControl({showCompass: false}), "top-right");
if (new URLSearchParams(location.search).has("test")) window.map = map;
map.setMissingStyleImageResolver(async (id) => {                            // labels are drawn when they are first needed
  const [kind, k, , ...rest] = id.split("|");
  if (kind !== "label" || map.hasImage(id)) return;
  const v = style.points[k] ?? {font: "small", colour: k.startsWith("contour") ? style.lines[k].colour : "black"};
  map.addImage(id, image(label(style, v, rest.join("|"))), {pixelRatio: 2});
});

const metres = (z = map.getZoom()) => 78271.517 * Math.cos(map.getCenter().lat * Math.PI / 180) / 2 ** z;       // in a pixel
const zoomFor = (m) => Math.log2(78271.517 * Math.cos(map.getCenter().lat * Math.PI / 180) / m);
const zoomFrom = (from) => zoomFor((STEPS[from ?? 24] ?? STEPS[24])[0]);

function background(k) {
  if (map.getLayer("back")) { map.removeLayer("back"); map.removeSource("back"); }
  const [, url, maxzoom, attribution] = BACKS[k] ?? BACKS.osm;
  if (url) {
    map.addSource("back", {type: "raster", tiles: [url], tileSize: 256, maxzoom, attribution});
    map.addLayer({id: "back", type: "raster", source: "back", paint: {"raster-fade-duration": 0}}, map.getStyle().layers[1]?.id);
  }
  remember("back", k);
  complained = false;
}
let complained = false;
map.on("error", (e) => {
  if (e.sourceId !== "back") return console.error(e.error);
  if (!complained && e.error?.status !== 404) say(`The background "${BACKS[$("back").value][0]}" does not answer`, true);
  complained = true;
});

const RANK = {contour: 0, contour_ice: 0, contour_index: 1, contour_index_ice: 1, contour_out: 1, contour_out_ice: 1, gravel: 60, ramp: 61, road4: 62, road3: 63, road2: 64, road1: 65, motorway: 66, loop: 80, gr: 81};

/** Is this class drawn? The map decides; a style may leave some out, that the map can bring back. */
const isOn = (k, v = partOf(k)[k]) => !spec.hide?.includes(k) && (v.show !== false || !!spec.show?.includes(k));

/** Draws the previews again with the style as it is now: the detailed one close up, the wide one when zoomed out. */
function paint() {
  for (const l of map.getStyle().layers) if (l.id.startsWith("p|")) map.removeLayer(l.id);
  for (const i of map.listImages()) map.removeImage(i);
  version++;
  const cut = zoomFrom(23);
  if (previews.wide) paintOne("wide", 0, previews.near ? cut : 24);
  if (previews.near) paintOne("near", previews.wide ? cut : 0, 24);
}

function paintOne(source, low, high) {
  const first = "area-line";
  const is = (k, v) => v?.min_area ? ["all", ["==", ["get", "k"], k], [">=", ["get", "a"], v.min_area]] : ["==", ["get", "k"], k];
  /** A layer between two zoom steps, if there is anything of it in this preview. */
  const put = (id, type, filter, from, to, more) => {
    const minzoom = Math.max(low, zoomFrom(from)), maxzoom = Math.min(high, to >= 24 ? 24 : zoomFrom(to + 1));
    if (minzoom < maxzoom) map.addLayer({id: `p|${source}|${id}`, source, type, filter, minzoom: Math.max(0, minzoom), maxzoom, ...more}, first);
  };
  const seen = (part) => Object.entries(style[part]).filter(([k, v]) => isOn(k, v));

  map.addLayer({id: `p|${source}|bg`, source: "sheet-" + source, type: "fill", minzoom: low, maxzoom: high, paint: {"fill-color": colour(style, style.areas.bg.fill)}}, first);
  for (const [k, v] of seen("areas").filter(([k]) => k !== "bg").sort((a, b) => a[1].order - b[1].order)) {
    const from = v.from ?? 24, to = v.to ?? 24;
    if (v.pattern) {
      const id = `area|${k}|${version}`;
      if (!map.hasImage(id)) map.addImage(id, image(area(style, v)));
      if (v.far) put(k + "-far", "fill", is(k + "_far"), from, v.far.at, {paint: {"fill-pattern": id}});
      put(k, "fill", is(k, v), v.far ? v.far.at + 1 : from, to, {paint: {"fill-pattern": id}});
    } else if (v.fill && v.far_fill) {
      put(k + "-far", "fill", is(k, v), 23, 23, {paint: {"fill-color": colour(style, v.far_fill)}});
      put(k, "fill", is(k, v), 24, 24, {paint: {"fill-color": colour(style, v.fill)}});
    } else if (v.fill) put(k, "fill", is(k, v), from, to, {paint: {"fill-color": colour(style, v.fill), "fill-antialias": !k.startsWith("wood")}});
  }
  // a line may have two looks: close up and zoomed out
  const looks = seen("lines").flatMap(([k, v], i) => {
    const rank = RANK[k] ?? 10 + i / 100, from = v.from ?? 24, to = v.to ?? 24;
    return v.far ? [[k, v, rank, Math.max(from, v.far.at + 1), to, k], [k, v.far, rank, from, v.far.at, k + "-far"]] : [[k, v, rank, from, to, k]];
  }).sort((a, b) => a[2] - b[2]);
  const round = {"line-cap": "round", "line-join": "round"};
  for (const tier of [looks.filter((l) => l[2] < 60), looks.filter((l) => l[2] >= 60)]) {
    for (const [k, v, , from, to, id] of tier) {
      if (v.edge) put(id + "-edge", "line", is(k), from, to, {layout: round, paint: {"line-color": colour(style, v.edge_colour), "line-width": v.width + 2 * v.edge}});
    }
    for (const [k, v, , from, to, id] of tier) {
      if (v.drawing) {
        const im = `line|${k}|${version}`;
        if (!map.hasImage(im)) map.addImage(im, image(drawn(style, v)));
        put(id, "line", is(k), from, to, {paint: {"line-pattern": im, "line-width": v.drawing.length}});
      } else put(id, "line", is(k), from, to, {layout: round, paint: {"line-color": colour(style, v.colour), "line-width": v.width}});
    }
  }
  for (const [k, v] of seen("lines")) {
    if (!k.startsWith("contour_index") && !/^(motorway|road\d)$/.test(k)) continue;
    put(k + "-n", "symbol", ["all", ["==", ["get", "k"], k], ["has", "n"]], Math.max(v.from ?? 24, 23), 24,
      {layout: {"symbol-placement": "line", "symbol-spacing": 260, "icon-image": ["concat", `label|${k}|${version}|`, ["get", "n"]], "icon-rotation-alignment": "map"}});
  }
  for (const [k, v] of seen("points").reverse()) {                          // the last layer added keeps its labels when they collide
    put(k, "symbol", is(k), v.from ?? 24, v.to ?? 24, {layout: {"icon-image": ["concat", `label|${k}|${version}|`, ["coalesce", ["get", "n"], ""]], "icon-padding": 1}});
  }
}
let waiting;
const repaint = () => { clearTimeout(waiting); waiting = setTimeout(paint, 60); };

// ---------------------------------------------------------------- area

const corners = [0, 1, 2, 3].map((i) => {
  const e = el("div", {title: "Drag to change the area"});
  e.style.cssText = "width:14px;height:14px;background:#fff;border:2px solid var(--gr);cursor:move";
  const m = new gl.Marker({element: e, draggable: true});
  m.on("drag", () => {
    const {lng, lat} = m.getLngLat(), b = [...spec.bbox];
    b[i % 2 ? 2 : 0] = lng; b[i < 2 ? 1 : 3] = lat;
    if (b[0] < b[2] && b[1] < b[3]) setArea(b, m);
  });
  m.on("dragend", () => setArea(spec.bbox));
  return m;
});

function tilesIn(b) {
  const x0 = Math.floor(b[0] / WIDE), x1 = Math.ceil(b[2] / WIDE), y0 = Math.floor(b[1] / HIGH), y1 = Math.ceil(b[3] / HIGH);
  return {x0, x1, y0, y1, n: (x1 - x0) * (y1 - y0)};
}

function setArea(b, moving) {
  spec.bbox = b && b.map((v) => Math.round(v * 1e5) / 1e5);
  showArea(moving);
  changed(); lookSoon();
}

function showArea(moving) {
  const b = spec.bbox;
  if (!map.getSource("area")) return;
  corners.forEach((m, i) => {
    if (!b) return m.remove();
    if (m !== moving) m.setLngLat([b[i % 2 ? 2 : 0], b[i < 2 ? 1 : 3]]).addTo(map);
  });
  map.getSource("area").setData(b ? {type: "Polygon", coordinates: [[[b[0], b[1]], [b[2], b[1]], [b[2], b[3]], [b[0], b[3]], [b[0], b[1]]]]} : EMPTY);
  const lines = [];
  let text;
  if (b) {
    const t = tilesIn(b), km = (d, c) => Math.round(d * 111.2 * c), jobs = S.jobs, per = spec.source === "osm" ? 1.5 : 2.1, minutes = t.n * 21 / jobs / 60;
    if (t.n < 1500) {
      for (let x = t.x0; x <= t.x1; x++) lines.push([[x * WIDE, t.y0 * HIGH], [x * WIDE, t.y1 * HIGH]]);
      for (let y = t.y0; y <= t.y1; y++) lines.push([[t.x0 * WIDE, y * HIGH], [t.x1 * WIDE, y * HIGH]]);
    }
    text = `${km(b[2] - b[0], Math.cos((b[1] + b[3]) / 2 * Math.PI / 180))} × ${km(b[3] - b[1], 1)} km, ${t.n} tile${t.n > 1 ? "s" : ""} of about 17 × 15 km at most, always drawn whole. `
      + (t.n > 1500 ? "Only land is drawn." : `Roughly up to ${t.n * per < 950 ? Math.max(1, Math.round(t.n * per)) + " MB" : (t.n * per / 1000).toFixed(1) + " GB"} and ${minutes < 1.5 ? "a minute or two" : Math.round(minutes) + " minutes"} to build.`);
  } else text = spec.country ? `The whole country (${spec.area_name ?? spec.country}). Draw an area to make a smaller map.` : "Draw the area of the map.";
  map.getSource("grid").setData({type: "MultiLineString", coordinates: lines});
  $("area-text").textContent = text;
  [0, 1, 2, 3].forEach((i) => { if (document.activeElement !== $("b" + i)) $("b" + i).value = b ? b[i] : ""; });
  $("see-area").textContent = b || !spec.country ? "Show all" : "Show country";
  $("see-area").disabled = !b;
}

function draw(on) {
  drawing = on;
  $("draw").textContent = on ? "Cancel" : "Draw area";
  map.getCanvas().style.cursor = on ? "crosshair" : "";
  map.dragPan[on ? "disable" : "enable"]();
  say(on ? "Press on one corner of the area and drag to the opposite one" : "", false, true);
}
$("draw").onclick = () => draw(!drawing);
map.on("mousedown", (e) => {
  if (!drawing) return;
  const a = e.lngLat, move = (m) => {
    const b = m.lngLat;
    if (a.lng !== b.lng && a.lat !== b.lat) setArea([Math.min(a.lng, b.lng), Math.min(a.lat, b.lat), Math.max(a.lng, b.lng), Math.max(a.lat, b.lat)]);
  };
  map.on("mousemove", move);
  map.once("mouseup", () => { map.off("mousemove", move); draw(false); });
});
addEventListener("keydown", (e) => { if (e.key === "Escape" && drawing) draw(false); });
const seeArea = (animate = true) => spec.bbox && map.fitBounds([[spec.bbox[0], spec.bbox[1]], [spec.bbox[2], spec.bbox[3]]], {padding: 60, animate});
$("see-area").onclick = () => seeArea();
$("bbox-open").onclick = () => { $("bbox").hidden = !$("bbox").hidden; $("bbox-open").setAttribute("aria-expanded", !$("bbox").hidden); };
[0, 1, 2, 3].forEach((i) => $("b" + i).onchange = () => {
  const b = [0, 1, 2, 3].map((j) => parseFloat($("b" + j).value.replace(",", ".")));
  if (b.every(Number.isFinite)) b[0] < b[2] && b[1] < b[3] ? setArea(b) : say("West must be smaller than east, and south smaller than north", true);
});

// ---------------------------------------------------------------- legend

const partOf = (k) => style[PART[S.classes[k].kind]];
let open = null;

function legend() {
  const box = $("groups"), was = new Set([...box.querySelectorAll("details[open]")].map((d) => d.dataset.group)), find = $("find").value.trim().toLowerCase(), focus = document.activeElement?.dataset?.id;
  box.replaceChildren();
  for (const [g, title] of Object.entries(GROUPS)) {
    const all = Object.entries(S.classes).filter(([k, c]) => c.group === g && partOf(k)[k]).map(([k]) => k);
    const ks = all.filter((k) => !find || S.classes[k].label.toLowerCase().includes(find));
    if (!ks.length) continue;
    const on = all.filter((k) => isOn(k)).length;
    const sw = el("input", {type: "checkbox", checked: on > 0, indeterminate: on > 0 && on < all.length, ariaLabel: `Draw ${title.toLowerCase()}`});
    sw.dataset.id = "group-" + g;
    sw.onclick = (e) => { e.stopPropagation(); hide(all, on === all.length); };
    const head = el("summary", {}, el("span", {}, title, el("span", {className: "count", textContent: on < all.length ? `  ${on} of ${all.length}` : ""})), sw);
    const d = el("details", {className: "group", open: !!find || was.has(g)}, head);
    d.dataset.group = g;
    for (const k of ks) d.append(...item(k));
    box.append(d);
  }
  if (focus) box.querySelector(`[data-id="${focus}"]`)?.focus({preventScroll: true});
  if (!box.children.length) box.append(el("p", {textContent: "No object has this name."}));
}

function item(k) {
  const c = S.classes[k], v = partOf(k)[k], off = !isOn(k), sample = el("canvas", {ariaHidden: true});
  swatch(sample, style, c.kind, v);
  const title = el("button", {className: "name", textContent: c.label, ariaExpanded: open === k});
  title.dataset.id = "name-" + k;
  title.onclick = () => { open = open === k ? null : k; legend(); };
  const sw = el("input", {type: "checkbox", checked: !off, ariaLabel: `Draw: ${c.label}`});
  sw.dataset.id = "draw-" + k;
  sw.onchange = () => hide([k], !sw.checked);
  const row = el("div", {className: "item" + (off ? " off" : "")}, sample, title, sw);
  return open === k ? [row, editor(k, c, v, sample)] : [row];
}

function hide(ks, off) {
  const h = new Set(spec.hide ?? []), s = new Set(spec.show ?? []);
  for (const k of ks) {
    if (partOf(k)[k].show === false) { h.delete(k); s[off ? "delete" : "add"](k); } else h[off ? "add" : "delete"](k);
  }
  for (const [key, set] of [["hide", h], ["show", s]]) if (set.size || saved[key]) spec[key] = [...set].sort(); else delete spec[key];
  legend(); repaint(); changed();
}

function editor(k, c, v, sample) {
  const box = el("div", {className: "edit"});
  const set = (key, x) => {
    if (x === null || x === "") delete v[key]; else v[key] = x;
    swatch(sample, style, c.kind, v); repaint(); changed();
    undo.hidden = same(v, styleSaved[PART[c.kind]][k]);
  };
  const field = (text, input, wide) => box.append(el("label", {className: wide ? "wide" : ""}, text, input));
  const pick = (text, key) => {
    const i = el("input", {type: "color", value: colour(style, v[key]) ?? "#ffffff"});
    i.oninput = () => set(key, i.value.toUpperCase());
    field(text, i);
  };
  const choose = (text, value, options, then, wide) => {
    const s = el("select", {}, ...options.map(([x, t]) => new Option(t, x, false, String(x) === String(value))));
    s.onchange = () => then(s.value);
    field(text, s, wide);
  };
  const count = (text, key, min, max, step = 1) => {
    const i = el("input", {type: "number", min, max, step, value: v[key] ?? 0});
    i.oninput = () => { const n = parseFloat(i.value); if (n >= min && n <= max) set(key, key === "min_area" && !n ? null : n); };
    field(text, i);
  };
  if (c.kind === "area") {
    if (v.fill) pick("Ground", "fill");
    if (v.pattern) pick("Pattern colour", "ink");
    if (v.far_fill) pick("Zoomed out", "far_fill");
    if (v.pattern) choose("Pattern", v.pattern, Object.keys(style.patterns).map((p) => [p, p[0].toUpperCase() + p.slice(1)]), (p) => set("pattern", p));
    if (k !== "cliff" && k !== "urban" && !k.startsWith("slope")) count("Leave out below (m²)", "min_area", 0, 1e6, 10);
  } else if (c.kind === "line") {
    pick("Colour", "colour");
    if (!v.drawing) {
      if (v.edge) pick("Edge", "edge_colour");
      count("Width (pixels)", "width", 1, 12);
      if (v.edge) count("Edge width", "edge", 1, 4);
    }
    if (v.far) {
      const i = el("input", {type: "color", value: colour(style, v.far.colour)});
      i.oninput = () => set("far", {...v.far, colour: i.value.toUpperCase()});
      field("Zoomed out", i);
      const w = el("input", {type: "number", min: 1, max: 12, value: v.far.width});
      w.oninput = () => { if (w.value >= 1 && w.value <= 12) set("far", {...v.far, width: +w.value}); };
      field("Width zoomed out", w);
    }
  } else {
    pick("Text colour", "colour");
    choose("Text size", v.font, [["small", "Small"], ["normal", "Normal"], ["large", "Large"]], (f) => set("font", f));
    choose("Symbol", v.icon ?? "", [["", "None"], ...Object.keys(style.icons).map((i) => [i, i[0].toUpperCase() + i.slice(1)])], (i) => set("icon", i || null));
  }
  if (!v.far_fill) choose("Shown at watch scales", v.from ?? 24, [...new Set([...style.levels, v.from ?? 24])].sort((a, b) => b - a).map((l) => [l, STEPS[l]?.[1] ?? l]), (l) => set("from", +l), true);
  const undo = el("button", {className: "back", textContent: "Undo changes", hidden: same(v, styleSaved[PART[c.kind]][k])});
  undo.onclick = () => { partOf(k)[k] = copy(styleSaved[PART[c.kind]][k]); legend(); repaint(); changed(); };
  box.append(undo);
  return box;
}

function common() {
  const t = style.terrain, labels = {interval: ["auto", 5, 10, 20, 25, 50]};
  $("interval").replaceChildren(...labels.interval.map((x) => new Option(x === "auto" ? `${t.low_country} m, ${t.mountains} m in mountains` : `${x} m everywhere`, x, false, String(x) === String(t.interval))));
  $("cliff").value = t.cliff_angle; $("cliff-out").textContent = t.cliff_angle + "°";
  $("colours").replaceChildren(...Object.keys(style.colours).map((c) => {
    const i = el("input", {type: "color", value: style.colours[c]});
    i.oninput = () => { style.colours[c] = i.value.toUpperCase(); repaint(); changed(); };
    i.onchange = legend;
    return el("label", {}, i, el("span", {textContent: (c[0].toUpperCase() + c.slice(1)).replace("_", " ")}));
  }));
}
$("interval").onchange = () => { const v = $("interval").value; style.terrain.interval = v === "auto" ? v : +v; needsPreview(); changed(); };
$("cliff").oninput = () => { style.terrain.cliff_angle = +$("cliff").value; $("cliff-out").textContent = $("cliff").value + "°"; };
$("cliff").onchange = () => { needsPreview(); changed(); };
$("find").oninput = legend;

// ---------------------------------------------------------------- preview

const isWide = () => metres() > STEPS[23][0];

function previewText() {
  $("preview").textContent = stale ? "Update preview" : isWide() ? "Preview 20 km here" : "Preview 5 km here";
}
function needsPreview() {
  stale = !!(previews.near || previews.wide);
  previewText();
}
function noPreview() {
  previews = {near: null, wide: null}; stale = false;
  paint(); previewText(); $("compare").disabled = true;
}

$("preview").onclick = attempt(async () => {
  const kind = isWide() ? "wide" : "near", c = stale && previews[kind] ? previews[kind].center : map.getCenter();
  const h = kind === "wide" ? .09 : .0225, w = h / Math.cos(c.lat * Math.PI / 180), b = [c.lng - w, c.lat - h, c.lng + w, c.lat + h];
  $("preview").disabled = true;
  say(kind === "wide" ? "Drawing 20 × 20 km, without the details. This takes 15 to 60 seconds." : "Drawing 5 × 5 km around the centre. This takes 5 to 15 seconds.", false, true);
  try {
    const data = await ask("preview", {map: spec, style, bbox: b, wide: kind === "wide"});
    if (stale) { previews = {near: null, wide: null}; stale = false; }
    previews[kind] = {center: c};
    map.getSource(kind).setData(data);
    map.getSource("sheet-" + kind).setData({type: "Polygon", coordinates: [[[b[0], b[1]], [b[2], b[1]], [b[2], b[3]], [b[0], b[3]], [b[0], b[1]]]]});
    paint();
    if (metres() > 60) map.easeTo({center: c, zoom: zoomFor(28)});
    $("compare").disabled = false; previewText();
    say(data.features.length ? "" : "There is nothing to draw here with this data", !data.features.length);
  } finally { $("preview").disabled = false; }
});
let hinted = null;
map.on("zoomend", () => {
  previewText();
  if (!previews.wide || previews.near || isWide() || hinted === previews.wide) return;
  hinted = previews.wide;                                                   // said once for each preview
  say("The 20 km preview leaves out details at this scale, such as paths. Press Preview 5 km here to see everything.");
});
const compare = (on) => map.getStyle().layers.filter((l) => l.id.startsWith("p|")).forEach((l) => map.setLayoutProperty(l.id, "visibility", on ? "none" : "visible"));
$("compare").onpointerdown = () => { compare(true); addEventListener("pointerup", () => compare(false), {once: true}); };
$("compare").onkeydown = (e) => { if (e.key === " " && !e.repeat) compare(true); };
$("compare").onkeyup = (e) => { if (e.key === " ") compare(false); };

function lens() {
  const m = metres() * BAR, r = 10 ** Math.floor(Math.log10(m)), n = Math.round(m / r * 10) / 10 * r;
  $("lens-scale").firstElementChild.textContent = n >= 1000 ? `${+(n / 1000).toPrecision(2)} km` : `${Math.round(n)} m`;
}
$("watch").onclick = () => {
  const on = $("lens").hidden;
  $("lens").hidden = !on; $("steps").hidden = !on; $("watch").setAttribute("aria-pressed", on);
  if (on) step(0);
};
function step(d) {
  const now = metres() * BAR, i = SCALES.reduce((a, s, j) => Math.abs(Math.log(s / now)) < Math.abs(Math.log(SCALES[a] / now)) ? j : a, 0);
  map.easeTo({zoom: zoomFor(SCALES[Math.max(0, Math.min(SCALES.length - 1, i + d))] / BAR), duration: 200});
}
$("closer").onclick = () => step(-1);
$("farther").onclick = () => step(1);
map.on("move", lens);
map.on("moveend", () => remember("view", [map.getCenter().lng, map.getCenter().lat, map.getZoom()]));

$("search").onsubmit = attempt(async (e) => {
  e.preventDefault();
  const q = $("place").value.trim(), m = q.match(/^(-?\d+(?:\.\d+)?)[ ,;]+(-?\d+(?:\.\d+)?)$/);
  if (!q) return;
  if (m) return map.jumpTo({center: [+m[2], +m[1]], zoom: 13});
  const c = map.getCenter();
  let r;
  try { r = await (await fetch(`https://nominatim.openstreetmap.org/search?format=json&limit=1&viewbox=${c.lng - 3},${c.lat + 3},${c.lng + 3},${c.lat - 3}&q=${encodeURIComponent(q)}`)).json(); }
  catch { throw new Error("The place search does not answer. Coordinates work: 42.79, 0.59"); }
  if (!r.length) throw new Error(`No place found for "${q}"`);
  map.jumpTo({center: [+r[0].lon, +r[0].lat], zoom: 13});
});

// ---------------------------------------------------------------- choosing and saving

const mapDirty = () => !same(spec, saved), styleDirty = () => !same(style, styleSaved);

function changed() {
  $("map-save").textContent = mapDirty() ? "Save" : "Save as";
  $("style-save").hidden = !styleDirty();
}

// what a map is drawn from: everything but its area and its look
const KEYS = ["source", "data", "dem", "crs", "country", "area_name", "credit"];
const drawnFrom = (m) => Object.fromEntries(KEYS.filter((k) => m[k] != null && !(k === "crs" && m.dem === "heights")).map((k) => [k, m[k]]));
const FRANCE = {source: "bdtopo", data: {bdtopo: "bdtopo_france", osm: "osm_france"}, dem: "dem_france"};
let needs = null, asked = 0;

function fields() {
  $("title").value = spec.title;
  choices(); say(""); look();
}
$("title").onchange = () => { spec.title = $("title").value.trim() || spec.title; $("title").value = spec.title; changed(); };

function choices() {
  const now = JSON.stringify(drawnFrom(spec)), all = new Map([[JSON.stringify(FRANCE), "France: IGN BD TOPO"]]);
  for (const m of [spec, ...Object.values(S.maps)]) {
    const k = JSON.stringify(drawnFrom(m));
    const there = m === spec || [...Object.values(m.data), m.dem].every((d) => S.data[d]);        // offered when its files are here
    if (there && !all.has(k)) all.set(k, m.source === "bdtopo" ? `France: ${Object.values(m.data)[0]}` : `OpenStreetMap: ${m.area_name ?? m.data.osm.replace("osm_", "").replaceAll("-", " ").replace(/^./, (c) => c.toUpperCase())}${m.dem === "heights" ? "" : " (your files)"}`);
  }
  for (const x of needs?.suggested ?? []) {
    const k = JSON.stringify({source: "osm", data: {osm: "osm_" + x.id}, dem: "heights", area_name: x.name, credit: needs.credit});
    all.set(k, `OpenStreetMap: ${x.name}${x.share < .97 ? ` (${Math.round(x.share * 100)}% of the area)` : ""}`);
  }
  $("data").replaceChildren(...[...all].map(([k, t]) => new Option(t, k, false, k === now)));
  if (!needs?.suggested && spec.bbox) $("data").append(new Option("OpenStreetMap: look for this area...", "look"));
}
$("data").onchange = attempt(async () => {
  if ($("data").value === "look") {
    $("data").value = JSON.stringify(drawnFrom(spec));
    await look(true);
    const n = needs?.suggested?.length;
    return say(n ? `Found for this area: ${needs.suggested.map((x) => x.name).join(", ")}. Choose in the list.` : needs?.wrong.at(-1) ?? "OpenStreetMap has no extract here", !n);
  }
  take(JSON.parse($("data").value));
});
function take(d) {
  for (const k of KEYS) delete spec[k];
  Object.assign(spec, copy(d));
  if (spec.dem === "heights" && needs?.crs) spec.crs = needs.crs;
  choices(); showArea(); needsPreview(); changed(); look();
}

/** Asks which data the area needs, and shows what is here and what must be downloaded. */
let later;
function lookSoon() { clearTimeout(later); later = setTimeout(attempt(look), 700); }
async function look(suggest = false) {
  clearTimeout(later);
  const turn = ++asked, before = needs?.suggested;
  if (!spec.bbox && !spec.country) {
    needs = {rows: [], wrong: ["Draw the area of the map first"], ready: false};
    showNeeds();
    return $("needs-text").textContent = "Draw an area to see which data it needs.";
  }
  $("needs-text").textContent = "Looking at the data of this area...";
  let p;
  try { p = await ask("plan", {map: spec, suggest: suggest === true || spec.dem === "heights"}); } catch (e) { p = {rows: [], wrong: [e.message], ready: false}; }
  if (turn !== asked) return;
  needs = p;
  if (spec.dem === "heights" && p.crs && p.crs !== spec.crs) { spec.crs = p.crs; changed(); }
  if (!same(before, p.suggested)) choices();
  showNeeds();
}
function showNeeds() {
  const p = needs, busy = S.build?.state === "running";
  $("needs").replaceChildren(...p.rows.map((r) => {
    const bad = r.note, li = el("li", {className: bad ? "bad" : r.missing.length ? "missing" : ""}, el("span", {textContent: r.what}), el("span", {textContent: r.missing.length && r.size ? (r.about ? "about " : "") + size(r.size) : ""}));
    const names = (a) => a.length > 5 ? a.slice(0, 4).join(", ") + ` and ${a.length - 4} more` : a.join(", ");
    li.append(el("small", {textContent: bad ? `${r.maker}. ${r.note}` : r.own ? `${r.maker}: your own files` : `${r.maker}: ${r.missing.length ? names(r.missing) + (r.here.length ? `. ${r.here.length} already here` : "") : names(r.here) + ", already here"}`}));
    if (r.unused?.length) li.append(el("small", {textContent: `Not used in this folder: ${names(r.unused)}`}));
    return li;
  }));
  const best = p.france === false && spec.source === "bdtopo" && p.suggested?.[0];
  $("needs-text").textContent = best ? `BD TOPO only covers France. For this area, use OpenStreetMap: ${best.name}.` : p.rows.length ? "" : p.wrong[0] ?? "";
  $("fetch").hidden = !(best || (p.size && !p.wrong.length));
  $("fetch").disabled = busy;
  $("fetch").textContent = best ? "Use OpenStreetMap" : `Download ${size(p.size)}`;
  $("fetch").onclick = attempt(async () => {
    if (best) return take({source: "osm", data: {osm: "osm_" + best.id}, dem: "heights", area_name: best.name, credit: p.credit});
    await ask("fetch", {map: spec});
    await watch();
  });
  if (p.size && !best && !p.wrong.length) $("needs-text").textContent = `Kept in ${p.library}. It will take about ${size(p.room)} there; ${size(p.free)} are free.`;
}

async function useStyle(n) {
  style = await ask("style/" + n); styleSaved = copy(style); styleName = n;
  $("style").value = n; $("about").textContent = S.styles[n].about;
  common(); legend(); repaint(); changed();
}
$("style").onchange = attempt(async () => {
  const n = $("style").value;
  if (styleDirty() && !await question("Change style?", `Your changes to ${S.styles[styleName].title} are not saved and will be lost.`, "Change style")) return $("style").value = styleName;
  const terrain = style.terrain;
  await useStyle(n);
  spec.style = n; changed();
  if (!same(terrain, style.terrain)) needsPreview();
});

const BLANK = {title: "My map", ...FRANCE, style: "topo25", cell: 5};
async function useMap(n, see = true) {
  name = n; spec = copy(S.maps[n] ?? BLANK); saved = copy(spec);
  $("map-name").value = n; remember("map", n);
  await useStyle(spec.style);
  fields(); showArea(); changed();
  if (see) seeArea(false);
}
$("map-name").onchange = attempt(async () => {
  const n = $("map-name").value;
  if ((mapDirty() || styleDirty()) && !await question("Open another map?", "Changes to this one are not saved and will be lost.", "Open")) return $("map-name").value = name;
  noPreview();
  await useMap(n);
});

function lists() {
  $("map-name").replaceChildren(new Option("New map", "", false, !name), ...Object.keys(S.maps).map((n) => new Option(n, n, false, n === name)));
  $("style").replaceChildren(...Object.entries(S.styles).map(([n, t]) => new Option(t.title, n, false, n === styleName)));
}
async function refresh() { S = await ask("state"); lists(); job(); }

/** A dialog. With "then", asks for a name and calls then(name, replace) until it succeeds. */
function question(title, text, button, value, then) {
  const d = $("ask"), ok = d.querySelector("button.main"), input = $("ask-name");
  d.querySelector("h2").textContent = title; d.querySelector("p").textContent = text; ok.textContent = button;
  $("ask-label").hidden = !then; input.value = value ?? ""; $("ask-error").textContent = "";
  let replace = false;
  input.oninput = () => { replace = false; ok.textContent = button; $("ask-error").textContent = ""; };
  return new Promise((done) => {
    d.onclose = () => done(d.returnValue === "ok");
    d.returnValue = "no";
    d.querySelector("form").onsubmit = async (e) => {
      if (!then || e.submitter?.value === "no") return;
      e.preventDefault();
      try { await then(input.value.trim(), replace); d.close("ok"); } catch (err) {
        const exists = /already exists/.test(err.message);
        $("ask-error").textContent = exists ? err.message + ". Press Replace to overwrite it." : err.message;
        if (exists) { replace = true; ok.textContent = "Replace"; }
      }
    };
    d.showModal();
    if (then) input.select();
  });
}

async function saveStyle() {
  const mine = !S.ours.includes(styleName);
  return question("Save the style", "It keeps only what differs from the style it comes from. Small letters, digits, _ and -.", "Save style", mine ? styleName : "my_" + styleName, async (n, replace) => {
    const title = S.styles[n]?.title ?? n.replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());
    await ask("save-style", {name: n, title, base: styleName, style, replace});
    await refresh();
    spec.style = n;
    await useStyle(n);
    say(`Style saved: ${title}`);
  });
}
async function saveMap() {
  if (styleDirty() && !await saveStyle()) return false;
  const start = spec.source === "osm" ? "osm25_" : "topo25_";
  return question("Save the map", "The file for the watch takes this name. Small letters, digits, _ and -.", "Save map", mapDirty() && !same(spec.bbox, saved.bbox) ? start + "my_area" : name, async (n, replace) => {
    if (!(n in S.maps) && spec.title === saved.title) spec.title = (spec.source === "osm" ? "OSM 25 " : "Topo 25 ") + n.replace(/^(osm|topo)25_/, "").replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());
    await ask("save-map", {name: n, map: spec, replace});
    await refresh();
    await useMap(n, false); lists();
    say(`Map saved: ${n}`);
  });
}
$("style-save").onclick = attempt(saveStyle);
$("map-save").onclick = attempt(saveMap);

// ---------------------------------------------------------------- building

const time = (s) => s < 90 ? `${Math.max(1, Math.round(s))} s` : `${Math.round(s / 60)} min`;
const size = (b) => b < 1e9 ? `${Math.max(1, Math.round(b / 1e6))} MB` : `${(b / 1e9).toFixed(1)} GB`;

$("build").onclick = attempt(async () => {
  await look();
  if (needs.wrong.length) throw new Error(needs.wrong[0]);
  if (!needs.ready && !await question("Download the data first?", `This map needs ${size(needs.size)} of data that is not on this computer. The map is built just after.`, "Download, then build")) return;
  if ((mapDirty() || styleDirty()) && !await saveMap()) return;
  await ask("build", {map: name, fetch: !needs.ready, web: $("kind").value === "web"});
  await watch();
});
$("stop").onclick = attempt(async () => { await ask("stop", {}); await watch(); });

function job() {
  const b = S.build;
  $("job").hidden = !b;
  $("build").disabled = b?.state === "running";
  if (!b) return;
  const failed = b.failed ? `, ${b.failed} to try again` : "", bar = $("job-bar");
  const get = b.kind === "fetch", load = b.load, share = load && Math.min(1, load.done / (load.of || 1));
  $("job-text").textContent = {
    running: load ? `${load.step}: ${Math.floor(share * 100)}% of ${size(load.of)}${load.speed ? `, ${(load.speed / 1e6).toFixed(1)} MB/s` : ""}${b.left ? `, about ${time(b.left)} left` : ""}` : get ? b.log.at(-1) ?? "Starting" : b.total ? `Building ${b.map}: ${b.done} of ${b.total} tiles${failed}${b.left ? `, about ${time(b.left)} left` : ""}` : `Building ${b.map}: ${b.log.at(-1) ?? "starting"}`,
    done: get ? "The data is ready" : `${b.map}${b.web ? " for the web" : ".img"} is ready, built in ${time(b.seconds)}`,
    stopped: get || !b.total ? "Stopped. The next download carries on from there" : `Stopped: ${b.done} of ${b.total} tiles are kept for next time`,
    failed: get || !b.total ? b.log.at(-1) ?? "It did not work" : `${b.map} could not be built. See the details.`,
  }[b.state];
  if (load && b.state !== "done") bar.value = share; else if (b.state === "running" && !b.total) bar.removeAttribute("value"); else bar.value = b.state === "done" ? 1 : b.done / (b.total || 1);
  $("stop").hidden = b.state !== "running";
  $("log").querySelector("pre").textContent = b.log.join("\n");
}
async function watch() {
  clearTimeout(polling);
  S = await ask("state"); job();
  if (S.build?.state === "running") { polling = setTimeout(attempt(watch), 1000); if (needs) $("fetch").disabled = true; } else if (needs && !needs.ready) await look();
}
$("log-open").onclick = () => $("log").showModal();

const nameBuild = () => $("build").textContent = $("kind").value === "web" ? "Build for the web" : "Build for the watch";
$("kind").value = recall("kind") ?? "";
$("kind").onchange = () => { remember("kind", $("kind").value); nameBuild(); };
nameBuild();
$("files-open").onclick = attempt(async () => {
  await refresh();
  $("files-where").textContent = S.files.length ? `In ${S.output}. Copy an .img file to the Garmin folder of the watch; a web map is a folder to put on any web server.` : "No map yet. Press Build to make one.";
  $("files").querySelector("table").replaceChildren(...S.files.map((f) => {
    const go = (t, app) => { const b = el("button", {textContent: t}); b.onclick = attempt(() => ask("show", {file: f.file, app}).catch((e) => { $("files-where").textContent = e.message; })); return b; };
    return el("tr", {}, el("td", {textContent: f.file}), el("td", {textContent: size(f.size)}), el("td", {textContent: new Date(f.time * 1000).toLocaleString([], {day: "numeric", month: "short", hour: "2-digit", minute: "2-digit"})}),
      el("td", {}, ...(f.web ? [Object.assign(el("button", {textContent: "Open"}), {onclick: () => window.open(`/web/${encodeURIComponent(f.file)}/`, "_blank")}), ...(S.mac ? [go("Show in Finder")] : [])] : S.mac ? [go("Open in GPXSee", "gpxsee"), go("Show in Finder")] : [])));
  }));
  $("files").showModal();
});
document.querySelectorAll("[data-close]").forEach((b) => b.onclick = () => b.closest("dialog").close());
addEventListener("beforeunload", (e) => { if (spec && (mapDirty() || styleDirty())) e.preventDefault(); });

// ---------------------------------------------------------------- start

map.once("load", attempt(async () => {
  S = await ask("state");
  for (const s of ["sheet-near", "sheet-wide", "near", "wide", "grid", "area"]) map.addSource(s, {type: "geojson", data: EMPTY, ...(s === "near" && {tolerance: .2, maxzoom: 16})});
  map.addLayer({id: "area-line", type: "line", source: "area", paint: {"line-color": "#c4149f", "line-width": 2}});
  map.addLayer({id: "grid", type: "line", source: "grid", paint: {"line-color": "#c4149f", "line-width": 1, "line-opacity": .28}}, "area-line");
  S.backgrounds.forEach((title, i) => BACKS["own" + i] = [title, `${location.origin}/back/${i}/{z}/{x}/{y}`, 17, title]);
  $("back").replaceChildren(...Object.entries(BACKS).filter(([k]) => k !== "scan25" || S.scan25).map(([k, [t]]) => new Option(t, k)));
  const back = recall("back");
  $("back").value = back in BACKS && (back !== "scan25" || S.scan25) ? back : "ign";
  $("back").onchange = () => background($("back").value);
  background($("back").value);
  lists();
  const last = recall("map"), view = recall("view");
  await useMap(last in S.maps ? last : "", !view);
  if (view) map.jumpTo({center: view.slice(0, 2), zoom: view[2]});
  lens(); job(); previewText();
  if (S.build?.state === "running") watch();
}));
