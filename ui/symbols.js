// Draws the symbols of a style on canvases: patterns, lines, icons and labels, pixel for pixel as in the Garmin file.
const TEXT = {small: 11, normal: 13.5, large: 17};

export const colour = (style, c) => c ? (style.colours[c] ?? c) : null;

function canvas(w, h) {
  const c = document.createElement("canvas");
  c.width = w; c.height = h;
  return [c, c.getContext("2d", {willReadFrequently: true})];
}
const pixels = (c) => c.getContext("2d").getImageData(0, 0, c.width, c.height);

/** Ground colour and pattern of an area, 32 x 32. */
export function area(style, a) {
  const [c, g] = canvas(32, 32);
  const fill = colour(style, a.fill), rows = a.pattern && style.patterns[a.pattern];
  if (fill) { g.fillStyle = fill; g.fillRect(0, 0, 32, 32); }
  if (rows) {
    g.fillStyle = colour(style, a.ink);
    rows.forEach((r, y) => [...r].forEach((p, x) => p === "#" && g.fillRect(x, y, 1, 1)));
  }
  return c;
}

/** A drawn line: rows of 32 pixels that follow its direction. */
export function drawn(style, l) {
  const [c, g] = canvas(32, l.drawing.length);
  g.fillStyle = colour(style, l.colour);
  l.drawing.forEach((r, y) => [...r].forEach((p, x) => p === "#" && g.fillRect(x, y, 1, 1)));
  return c;
}

function icon(style, p) {
  const i = p.icon && style.icons[p.icon];
  if (!i) return null;
  const [c, g] = canvas(i.rows[0].length * 2, i.rows.length * 2);
  i.rows.forEach((r, y) => [...r].forEach((q, x) => {
    if (i.colours[q]) { g.fillStyle = colour(style, i.colours[q]); g.fillRect(x * 2, y * 2, 2, 2); }
  }));
  return c;
}

/** Icon with its name below, or the name alone. Twice the size, for sharp text. */
export function label(style, p, name) {
  const size = TEXT[p.font] ?? 11, i = icon(style, p), font = `500 ${size}px "Helvetica Neue", Arial, sans-serif`;
  const [, probe] = canvas(1, 1);
  probe.font = font;
  const w = Math.ceil(Math.max(name ? probe.measureText(name).width + 6 : 0, i?.width ?? 0, 1)), top = i ? i.height : 0, h = top + (name ? size + 5 : 0) || 1;
  const [c, g] = canvas(w * 2, h * 2);
  g.scale(2, 2);
  g.imageSmoothingEnabled = false;
  if (i) g.drawImage(i, Math.round((w - i.width) / 2), 0);
  if (name) {
    g.font = font; g.textAlign = "center"; g.textBaseline = "top"; g.lineJoin = "round";
    g.strokeStyle = "#ffffffd9"; g.lineWidth = 3; g.strokeText(name, w / 2, top + 2.5);
    g.fillStyle = colour(style, p.colour); g.fillText(name, w / 2, top + 2.5);
  }
  return c;
}

export const image = (c) => pixels(c);

/** The sample shown in the legend. */
export function swatch(c, style, kind, v) {
  const W = 52, H = 24, g = c.getContext("2d");
  c.width = W * 2; c.height = H * 2;
  g.scale(2, 2);
  g.imageSmoothingEnabled = false;
  if (kind === "area") {
    g.fillStyle = "#fff"; g.fillRect(0, 0, W, H);
    g.fillStyle = g.createPattern(area(style, v), "repeat"); g.fillRect(0, 0, W, H);
    g.strokeStyle = "#b4c0ca"; g.lineWidth = 1; g.strokeRect(.5, .5, W - 1, H - 1);
  } else if (kind === "line") {
    if (v.drawing) {
      const d = drawn(style, v), y = Math.round((H - d.height) / 2);
      g.drawImage(d, 0, y); g.drawImage(d, 32, y);
    } else {
      const e = v.edge ?? 0, y = Math.round((H - v.width) / 2);
      if (e) { g.fillStyle = colour(style, v.edge_colour); g.fillRect(0, y - e, W, v.width + 2 * e); }
      g.fillStyle = colour(style, v.colour); g.fillRect(0, y, W, v.width);
    }
  } else {
    const i = icon(style, v);
    if (i) {
      const s = Math.min(1, H / i.height);
      g.drawImage(i, (W - i.width * s) / 2, (H - i.height * s) / 2, i.width * s, i.height * s);
    } else {
      g.fillStyle = colour(style, v.colour); g.font = `500 ${TEXT[v.font] ?? 11}px "Helvetica Neue", Arial, sans-serif`;
      g.textAlign = "center"; g.textBaseline = "middle"; g.fillText("Abc", W / 2, H / 2 + 1);
    }
  }
}
