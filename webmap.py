"""Vector tiles: the same objects and the same styles, for web pages and applications.

A map becomes a folder that any web server can publish:
  map.pmtiles     the tiles, one file, with the objects of every style
  styles/*.json   each of our styles, translated for MapLibre
  sprites/        patterns, icons and drawn lines of each style      fonts/   letters for the names
  index.html      a page to look at the map
"""
import glob, gzip, json, math, os, shutil, subprocess, sys
import numpy as np, shapely
import tilejoin
from drawing import Drawing
from style import HERE, Style

# Garmin zoom step -> size of a pixel, in metres, from which it shows on the watch (as in ui/page.js)
STEPS = {24: 3.3, 23: 6, 22: 12, 21: 20, 20: 39, 18: 110, 16: 900}
TOP = 14                                        # closest level of the tiles; viewers enlarge them beyond
FONTS = {"small": ("Source Sans 3 Regular", 12), "normal": ("Source Sans 3 Semibold", 14), "large": ("Source Sans 3 Semibold", 18)}
ITALIC = {"hamlet", "water_name", "stream_name", "valley", "relief", "peak", "pass", "leisure"}
RANK = {"contour": 0, "contour_ice": 0, "contour_index": 1, "contour_index_ice": 1, "contour_out": 1, "contour_out_ice": 1, "gravel": 60, "ramp": 61, "road4": 62, "road3": 63, "road2": 64, "road1": 65, "motorway": 66,
        "loop": 80, "gr": 81}


def zoom_of(step, lat):
    """Web zoom level (tiles of 512 pixels) from which a Garmin step shows."""
    return math.log2(78271.517 * math.cos(math.radians(lat)) / STEPS[step])


def all_styles():
    return {os.path.basename(f)[:-5]: Style(os.path.basename(f)[:-5]) for f in sorted(glob.glob(os.path.join(HERE, "styles", "*.json")))}


def data_style():
    """What the tiles hold: every class, the contours of the finest style, so that each style finds what it needs."""
    s = Style("topo25").data
    s["title"] = "All objects"
    for part in ("areas", "lines", "points"):
        for v in s[part].values():
            v.pop("show", None)
            v.pop("min_area", None)
    return s


def levels(lat):
    """First and last tile level of each class, from all the styles."""
    out = {}
    def note(k, a, b):
        lo, hi = max(0, math.floor(zoom_of(a, lat))), TOP if b >= 24 else min(TOP, math.floor(zoom_of(b + 1, lat)))
        x = out.get(k)
        out[k] = (min(lo, x[0]), max(hi, x[1])) if x else (lo, hi)
    for s in all_styles().values():
        for part in ("areas", "lines", "points"):
            for k, v in s.data[part].items():
                least, most = v.get("from", 24), v.get("to", 24)
                if "far_fill" in v:
                    least = 23
                if part == "areas" and "at" in v.get("far", {}):
                    note(k + "_far", least, v["far"]["at"])
                    least = v["far"]["at"] + 1
                note(k, least, most)
    return out


# ---------------------------------------------------------------- tiles

class Export(Drawing):
    """The objects of one of our tiles, as lines of GeoJSON for tippecanoe. k = class, n = name, h = height of a contour, m = 1 in mountains."""
    heights = True

    def __init__(self, clip, *args):
        super().__init__(clip.buffer(2), *args)         # a small overlap hides the joints between our tiles
        self.lines, self.levels, self.mountains = [], {}, 0

    def add(self, k, geoms, names=None, far=False):
        if k not in self.classes:
            raise KeyError(f"{k} is not in classes.json")
        if not self.shows(k):
            return
        names = names if names is not None else [None] * len(geoms)
        found = [(shapely.force_2d(g), n) for g, n in zip(geoms, names) if g is not None and not g.is_empty]
        if not found:
            return
        shapes = np.array([g for g, _ in found], dtype=object)
        kind = shapely.get_type_id(shapes)
        if kind[0] in (0, 4):                           # a point belongs to one tile only, or its name would show twice
            shapes = shapely.centroid(shapes)
            keep = shapely.contains(self.clip.buffer(-2), shapes)
            cut, found = shapes[keep], [f for f, y in zip(found, keep) if y]
        else:
            polygon = np.isin(kind, (3, 6))
            cut = shapely.intersection(np.where(polygon, shapely.buffer(shapes, 0), shapes), self.clip)
            cut = shapely.simplify(cut, .3)
        cut = shapely.transform(cut, lambda c: np.round(np.column_stack(self.tr.transform(c[:, 0], c[:, 1])), 6))
        name, contour = k + "_far" * far, k.startswith("contour")
        lo, hi = self.levels.get(name, (TOP, TOP))
        extra = f'"tippecanoe":{{"layer":"{self.classes[k]["group"]}","minzoom":{lo},"maxzoom":{hi}}}'
        for g, (_, n) in zip(cut, found):
            if g.is_empty:
                continue
            p = f'"k":"{name}"'
            if contour:
                p += f',"h":{int(n)},"m":{self.mountains}' if n else ""
            elif isinstance(n, str) and n:
                p += f',"n":{json.dumps(n, ensure_ascii=False)}'
            for part in getattr(g, "geoms", [g]) if g.geom_type == "GeometryCollection" else [g]:
                self.lines.append(f'{{"type":"Feature",{extra},"properties":{{{p}}},"geometry":{shapely.to_geojson(part)}}}')

    def write(self, path):
        with gzip.open(path, "wt", encoding="utf-8", compresslevel=1) as f:
            f.write("\n".join(self.lines) + "\n")


def tool(name):
    """Programs that come with the Python package tippecanoe."""
    for p in (os.path.join(os.path.dirname(sys.executable), name), shutil.which(name)):
        if p and os.path.exists(p):
            return p
    sys.exit("tippecanoe is missing: start ./ossau again, it installs it")


def run(*args):
    p = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if p.returncode:
        sys.exit(p.stdout[-600:])


def build_tile(job, draw):
    """One of our tiles, cut into web tiles. They are joined at the end: a web tile can hold parts of several of ours."""
    lat = (job["bbox"][1] + job["bbox"][3]) / 2
    kind = type("Tile", (Export,), {})
    first = kind.__init__
    def start(self, *a):
        first(self, *a)
        self.levels = levels(job.get("lat", lat))
    kind.__init__ = start
    d = draw(job["settings"], job["bbox"], kind)
    src, out = os.path.join(job["folder"], "objects.geojson.gz"), os.path.join(job["folder"], "tiles.mbtiles")
    d.write(src)
    run(tool("tippecanoe"), "-o", out, "--force", "--quiet", "-z", str(TOP), "-Z", str(min(a for a, _ in d.levels.values())), "-r1",
        "--no-feature-limit", "--no-tile-size-limit", "--no-tiny-polygon-reduction-at-maximum-zoom", "--simplification=4", "--detect-shared-borders", src)
    print(len(d.lines), "objects")
    shutil.move(out, job["out"])


# ---------------------------------------------------------------- styles

def sprite(images, path):
    """Puts small images together in one, at normal and double size. images: name -> array (rows, columns, 4)."""
    import rasterio, warnings
    index, place, x, y, row, W = {}, [], 0, 0, 0, 256
    for k, a in sorted(images.items(), key=lambda i: -i[1].shape[0]):
        h, w = a.shape[:2]
        if x + w > W:
            x, y, row = 0, y + row, 0
        place.append((k, a, x, y))
        x, row = x + w, max(row, h)
    H = max(1, y + row)
    for scale, tail in ((1, ""), (2, "@2x")):
        sheet = np.zeros((H * scale, W * scale, 4), "uint8")
        for k, a, x, y in place:
            b = a.repeat(scale, 0).repeat(scale, 1)
            sheet[y * scale:y * scale + b.shape[0], x * scale:x * scale + b.shape[1]] = b
            index[k] = {"x": x * scale, "y": y * scale, "width": b.shape[1], "height": b.shape[0], "pixelRatio": scale}
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            with rasterio.open(path + tail + ".png", "w", driver="PNG", width=W * scale, height=H * scale, count=4, dtype="uint8") as d:
                d.write(sheet.transpose(2, 0, 1))
        for x in glob.glob(glob.escape(path + tail) + ".png.aux.xml"):
            os.remove(x)
        with open(path + tail + ".json", "w") as f:
            json.dump(index, f)


def rgba(c):
    return [int(c[i:i + 2], 16) for i in (1, 3, 5)] + [255]


def art(rows, ink, ground=None):
    """Drawing made of # and anything else -> image."""
    m = np.array([[c == "#" for c in r] for r in rows])
    a = np.zeros((*m.shape, 4), "uint8")
    if ground:
        a[:] = rgba(ground)
    a[m] = rgba(ink)
    return a


def translate(style, name, lat, hidden, credit, bounds):
    """A style of ours as a MapLibre style, and the images it needs."""
    d, col, classes, images, layers = style.data, style.colour, style.classes, {}, []
    at = lambda step: round(zoom_of(step, lat), 2)
    group = lambda k: classes[k]["group"]
    seen = lambda part: [(k, v) for k, v in d[part].items() if k not in hidden]

    def put(i, k, kind, least, most, paint=None, layout=None, more=None, also=""):
        test = ["==", ["get", "k"], k + also]
        y = {"id": i, "type": kind, "source": "map", "source-layer": group(k), "minzoom": max(0, at(least)), "filter": ["all", test, *more] if more else test}
        if most < 24:
            y["maxzoom"] = at(most + 1)
        if y.get("maxzoom", 99) <= y["minzoom"]:
            return
        if layout:
            y["layout"] = layout
        y["paint"] = paint or {}
        layers.append(y)

    layers.append({"id": "background", "type": "background", "paint": {"background-color": col(d["areas"]["bg"]["fill"])}})
    for k, v in sorted(((k, v) for k, v in seen("areas") if k != "bg"), key=lambda a: a[1]["order"]):
        least, most = v.get("from", 24), v.get("to", 24)
        if v.get("pattern"):
            images[k] = art(d["patterns"][v["pattern"]], col(v["ink"]), col(v.get("fill")))
            paint = {"fill-pattern": k}
        elif v.get("fill"):
            paint = {"fill-color": col(v["fill"]), "fill-antialias": group(k) == "buildings"}
        else:
            continue
        if "at" in v.get("far", {}):
            put(k + "-far", k, "fill", least, v["far"]["at"], paint, also="_far")
            least = v["far"]["at"] + 1
        if "far_fill" in v:
            put(k + "-far", k, "fill", 23, 23, {"fill-color": col(v["far_fill"])})
            least = 24
        put(k, k, "fill", least, most, paint)

    t, looks = d["terrain"], []
    for n, (k, v) in enumerate(seen("lines")):
        rank, least, most = RANK.get(k, 10 + n / 100), v.get("from", 24), v.get("to", 24)
        if "far" in v:
            looks += [(rank, k, v, max(least, v["far"]["at"] + 1), most, k), (rank, k, v["far"], least, v["far"]["at"], k + "-far")]
        else:
            looks.append((rank, k, v, least, most, k))
    # contours of the tiles are every 5 or 10 m; a style keeps those it wants
    low, high = (t["low_country"], t["mountains"]) if t["interval"] == "auto" else (t["interval"], t["interval"])
    step = lambda n: ["case", ["==", ["get", "m"], 1], high * n, low * n]
    every = lambda n: ["==", ["%", ["get", "h"], step(n)], 0]
    index = every(t["index_every"])
    both = lambda k: ["in", ["get", "k"], ["literal", ["contour_ice", "contour_index_ice"] if k.endswith("_ice") else ["contour", "contour_index"]]]
    round_ = {"line-cap": "round", "line-join": "round"}
    looks.sort(key=lambda a: a[0])
    for tier in ([x for x in looks if x[0] < 60], [x for x in looks if x[0] >= 60]):
        for _, k, v, least, most, i in tier:
            if v.get("edge"):
                put(i + "-edge", k, "line", least, most, {"line-color": col(v["edge_colour"]), "line-width": v["width"] + 2 * v["edge"]}, round_)
        for _, k, v, least, most, i in tier:
            if k in ("contour", "contour_index", "contour_ice", "contour_index_ice"):
                test = index if "index" in k else ["all", every(1), ["!", index]]
                layers.append({"id": i, "type": "line", "source": "map", "source-layer": group(k), "minzoom": at(least),
                               "filter": ["all", both(k), test], "layout": round_,
                               "paint": {"line-color": col(v["colour"]), "line-width": v["width"] * .8}})
            elif "drawing" in v:
                images["line-" + k] = art(v["drawing"], col(v["colour"]))
                put(i, k, "line", least, most, {"line-pattern": "line-" + k, "line-width": len(v["drawing"])})
            else:
                put(i, k, "line", least, most, {"line-color": col(v["colour"]), "line-width": v["width"]}, round_)

    halo = {"text-halo-color": "rgba(255,255,255,0.85)", "text-halo-width": 1.4}
    along = lambda text, size: {"symbol-placement": "line", "symbol-spacing": 300, "text-field": text, "text-font": [FONTS["small"][0]], "text-size": size}
    for k, v in seen("lines"):
        if k in ("contour_index", "contour_index_ice"):
            layers.append({"id": k + "-name", "type": "symbol", "source": "map", "source-layer": group(k), "minzoom": at(23),
                           "filter": ["all", both(k), index],
                           "layout": along(["to-string", ["get", "h"]], 11), "paint": {"text-color": col(v["colour"]), **halo}})
        elif k in ("motorway", "road1", "road2", "road3", "road4"):
            put(k + "-name", k, "symbol", min(23, 24), 24, {"text-color": "#333333", **halo}, along(["get", "n"], 11), [["has", "n"]])
    for k, v in reversed(seen("points")):               # the last layers keep their names when there is no room for all
        font, size = FONTS[v["font"]]
        layout = {"text-field": ["coalesce", ["get", "n"], ""], "text-font": ["Source Sans 3 Italic" if k in ITALIC and v["font"] == "small" else font],
                  "text-size": size, "text-max-width": 9, "text-padding": 3}
        if v.get("icon"):
            icon = d["icons"][v["icon"]]
            a = np.zeros((len(icon["rows"]), len(icon["rows"][0]), 4), "uint8")
            for q, c in icon["colours"].items():
                a[np.array([[x == q for x in r] for r in icon["rows"]])] = rgba(col(c))
            a = a.repeat(2, 0).repeat(2, 1)
            images["icon-" + k] = a
            layout.update({"icon-image": "icon-" + k, "text-anchor": "top", "text-offset": [0, round((a.shape[0] / 2 + 1) / size, 2)], "text-optional": True})
        put(k, k, "symbol", v.get("from", 24), v.get("to", 24), {"text-color": col(v["colour"]), **halo}, layout)
    return {"version": 8, "name": d["title"], "metadata": {"about": d.get("about", ""), "made-by": "Ossau"},
            "center": [round((bounds[0] + bounds[2]) / 2, 4), round((bounds[1] + bounds[3]) / 2, 4)], "zoom": 12,
            "sources": {"map": {"type": "vector", "url": "pmtiles://../map.pmtiles", "attribution": credit}},
            "sprite": f"../sprites/{name}", "glyphs": "../fonts/{fontstack}/{range}.pbf", "layers": layers}, images


def finish(s, first, tiles, boxes, out, credit):
    """Joins the tiles and writes the folder of the map."""
    os.makedirs(out, exist_ok=True)
    for x in ("styles", "sprites"):
        shutil.rmtree(os.path.join(out, x), ignore_errors=True)
        os.makedirs(os.path.join(out, x))
    b = [min(x[0] for x in boxes), min(x[1] for x in boxes), max(x[2] for x in boxes), max(x[3] for x in boxes)]
    lat = (b[1] + b[3]) / 2
    part = os.path.join(os.path.dirname(tiles[0]), "joined.pmtiles")
    print("Joining the tiles", flush=True)
    tilejoin.join(tiles, part, {"name": s["title"], "description": "Made with Ossau", "attribution": credit}, b)
    shutil.copyfile(part, os.path.join(out, "map.pmtiles"))
    os.remove(part)
    listed = []
    for name, style in all_styles().items():
        text, images = translate(style, name, lat, style.hidden(s["hide"], s["show"]), credit, b)
        with open(os.path.join(out, "styles", name + ".json"), "w", encoding="utf-8") as f:
            json.dump(text, f, ensure_ascii=False, indent=1)
        sprite(images, os.path.join(out, "sprites", name))
        listed.append([name, text["name"]])
    web, lib = os.path.join(HERE, "web"), os.path.join(HERE, "ui", "lib")
    shutil.copytree(os.path.join(web, "fonts"), os.path.join(out, "fonts"), dirs_exist_ok=True)
    os.makedirs(os.path.join(out, "lib"), exist_ok=True)
    for f in (*(os.path.join(lib, x) for x in ("maplibre-gl.mjs", "maplibre-gl-worker.mjs", "maplibre-gl.css", "maplibre-LICENSE.txt")),
              *(os.path.join(web, x) for x in ("pmtiles.js", "pmtiles-LICENSE.txt")), os.path.join(HERE, "ui", "icon.svg")):
        shutil.copyfile(f, os.path.join(out, "lib", os.path.basename(f)))
    with open(os.path.join(web, "index.html"), encoding="utf-8") as f:
        page = f.read()
    info = {"title": s["title"], "styles": listed, "first": first, "bounds": [round(x, 4) for x in b]}
    with open(os.path.join(out, "index.html"), "w", encoding="utf-8") as f:
        f.write(page.replace("/*INFO*/null", json.dumps(info, ensure_ascii=False).replace("</", "<\\/")).replace("%TITLE%", s["title"].replace("<", "")))
