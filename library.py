"""The data library: finds what an area needs, downloads it, checks it and prepares it.

  France      BD TOPO and RGE ALTI 5 m from IGN's download service, one file for each department;
              OpenStreetMap from Geofabrik, one file for each region
  elsewhere   OpenStreetMap from Geofabrik; heights from Mapterhorn, which gathers open elevation models of the world

Everything goes to one folder ("library" in config.json, else data/):
  bdtopo/D031_2026-09-15.gpkg   rge_alti/D031_2021-05-12.tif   osm/midi-pyrenees.osm.pbf   heights/10_515_375.tif
A path given in "data" of config.json always comes first: files that are already on this computer are never downloaded again.
"""
import glob, hashlib, json, math, os, re, shutil, ssl, sys, tempfile, time, urllib.error, urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
IGN = os.environ.get("OSSAU_IGN", "https://data.geopf.fr/telechargement")
GEOFABRIK = os.environ.get("OSSAU_GEOFABRIK", "https://download.geofabrik.de")
MAPTERHORN = os.environ.get("OSSAU_MAPTERHORN", "https://tiles.mapterhorn.com")
MKGMAP = os.environ.get("OSSAU_MKGMAP", "https://www.mkgmap.org.uk/download/mkgmap-r4924.zip")
MKGMAP_SUM = "8f1ebdc44e83ef147d6cef4d38f00001366e89e57b3a92623110689622bde527"     # SHA-256 of its mkgmap.jar
CREDIT = "OpenStreetMap contributors; heights Mapterhorn (mapterhorn.com/attribution)"
TILE = 360 / 2 ** 24 * 2048                     # as in ossau.py: maps are made of whole tiles
FINE, CELL = 13, 10                             # Mapterhorn: zoom level of the heights, and of the squares they are kept in
LEAST = 3e6                                     # a department that holds less than 3 km2 of the area is left out
PRODUCTS = {                                    # name in map files: (IGN's name, folder, title wanted, label, size once ready / size of the archive)
    "bdtopo_france": ("BDTOPO", "bdtopo", r"^BDTOPO_[\d-]+_TOUSTHEMES_GPKG_LAMB93_{zone}_(\d{{4}}-\d\d-\d\d)$", "BD TOPO", 6.2),
    "dem_france": ("RGEALTI", "rge_alti", r"^RGEALTI_[\d-]+_5M_ASC_LAMB93[^_]*_{zone}_(\d{{4}}-\d\d-\d\d)$", "RGE ALTI 5 m", 1.6),
}
SHEETS = {"bdtopo_france": ".gpkg", "dem_france": ".tif"}      # the files Ossau reads


class Trouble(Exception):
    """Something to tell the user."""


# ---------------------------------------------------------------- web

def _context():
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def web(url, start=0, method="GET"):
    head = {"User-Agent": "ossau (maps for watches)"}
    if start:
        head["Range"] = f"bytes={start}-"
    return urllib.request.urlopen(urllib.request.Request(url, headers=head, method=method), timeout=60, context=_context() if url.startswith("https") else None)


def refused(e, url):
    """A server that limits downloads is left alone: insisting gets people banned."""
    if e.code not in (403, 429):
        return
    wait = e.headers.get("Retry-After") if e.headers else None
    raise Trouble(f"{url.split('/')[2]} limits downloads and refuses this one for now. Try again "
                  + (f"in {max(1, round(int(wait) / 60))} minutes" if wait and wait.isdigit() else "in a few hours") + ": what was received is kept")


def read(url):
    for wait in (1, 4, 0):
        try:
            with web(url) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            refused(e, url)
            if e.code < 500 or not wait:
                raise Trouble(f"{url.split('/')[2]} answers {e.code} for {url}")
        except OSError as e:
            if not wait:
                raise Trouble(f"{url.split('/')[2]} cannot be reached: {getattr(e, 'reason', e)}")
        time.sleep(wait)


_seen = {}


def once(key, work):
    """Answers of the servers are kept for an hour."""
    t, v = _seen.get(key, (0, None))
    if time.time() - t > 3600:
        v = work()
        _seen[key] = (time.time(), v)
    return v


# ---------------------------------------------------------------- geography

def whole_tiles(b):
    """The area really drawn."""
    w, h = 5 * TILE, 3 * TILE
    return [math.floor(b[0] / w) * w, math.floor(b[1] / h) * h, math.ceil(b[2] / w) * w, math.ceil(b[3] / h) * h]


def departments():
    with open(os.path.join(HERE, "sources", "departments.json"), encoding="utf-8") as f:
        return json.load(f)


def in_france(bbox):
    """Departments of the area: code -> name, region of Geofabrik."""
    import shapely
    from shapely.geometry import box
    area, out = box(*bbox), {}
    km2 = (111320 ** 2) * math.cos(math.radians((bbox[1] + bbox[3]) / 2))
    least = min(LEAST, area.area * km2 * .02)
    for code, d in departments().items():
        if sum(shapely.make_valid(shapely.Polygon(p)).intersection(area).area for p in d["outline"] if len(p) > 3) * km2 > least:
            out[code] = d
    return out


def cells(bbox):
    """Squares of heights around an area."""
    n = 2 ** CELL
    x = lambda lon: int((lon + 180) / 360 * n)
    y = lambda lat: int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n)
    m = .004                                    # contours need a little more than the area
    return [(i, j) for i in range(x(bbox[0] - m), x(bbox[2] + m) + 1) for j in range(y(bbox[3] + m), y(bbox[1] - m) + 1)]


def metric_system(bbox):
    lon, lat = (bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2
    return (32600 if lat >= 0 else 32700) + int((lon + 180) // 6) % 60 + 1


# ---------------------------------------------------------------- what is on this computer

def own(conf, name):
    """Files of the user, given in config.json."""
    p = conf["data"].get(name)
    if not p:
        return []
    return sorted(glob.glob(p, recursive=True)) if "*" in p else [p] if os.path.exists(p) else []


def kept(conf, folder, start, end):
    """The newest file of the library with such a name."""
    f = sorted(glob.glob(os.path.join(glob.escape(os.path.join(conf["library"], folder)), glob.escape(start) + "*" + end)))
    return f[-1] if f else None


def of_department(conf, name, code):
    """The newest file of a department, wherever it is in its folder and under any name that holds its code, such as D031:
    an archive of IGN can be unpacked there as it is."""
    top, end = os.path.join(conf["library"], PRODUCTS[name][1]), SHEETS[name]
    code, best = re.compile(rf"(?<![A-Za-z0-9]){code}(?![A-Za-z0-9])", re.I), None
    for f in glob.glob(os.path.join(glob.escape(top), "**", "*" + end), recursive=True):
        inside = os.path.relpath(f, top)
        if code.search(inside):
            days = re.findall(r"\d{4}-\d\d-\d\d", inside)
            best = max(best or ("",), (days[-1] if days else "", os.path.getsize(f), f))
    return best and best[2]


def not_used(conf, name):
    """What lies in the folder of a product and cannot be used: a file without the code of its department, an archive not unpacked."""
    top, out = os.path.join(conf["library"], PRODUCTS[name][1]), []
    for x in sorted(os.listdir(top)) if os.path.isdir(top) else []:
        p = os.path.join(top, x)
        if x.startswith("."):
            continue
        if re.search(r"\.(7z|zip)(\.\d+)?$", x, re.I):
            out.append(f"{x} (unpack it first)")
            continue
        inside = glob.glob(os.path.join(glob.escape(p), "**", "*" + SHEETS[name]), recursive=True) if os.path.isdir(p) else [p] if x.endswith(SHEETS[name]) else []
        if not inside:
            if os.path.isdir(p) or not x.endswith(("-wal", "-shm", "-journal", ".xml")):
                out.append(f"{x} (no {SHEETS[name]} file)")
        elif not any(re.search(r"(?<![A-Za-z0-9])D\d(\d|A|B|\d\d|\d[AB])(?![A-Za-z0-9])", os.path.relpath(f, top), re.I) for f in inside):
            out.append(f"{x} (no department code, such as D031, in its name)")
    return out


def wanted(conf, name, bbox):
    """Files of the library that a map needs for one of its data names: list of (what, path or None)."""
    lib = conf["library"]
    if name in PRODUCTS:
        return [(f"{d['name']} ({c})", of_department(conf, name, "D" + c.zfill(3)), "D" + c.zfill(3)) for c, d in in_france(bbox).items()]
    if name == "osm_france":
        return [(r, kept(conf, "osm", r + ".osm.pbf", ""), r) for r in sorted({d["region"] for d in in_france(bbox).values()})]
    if name == "heights":
        paths = [(c, os.path.join(lib, "heights", "{}_{}_{}.tif".format(CELL, *c))) for c in cells(bbox)]
        return [(f"square {c[0]}, {c[1]}", p if os.path.exists(p) else None, c) for c, p in paths]
    if name.startswith("osm_"):
        return [(name[4:], kept(conf, "osm", name[4:] + ".osm.pbf", ""), name[4:])]
    raise Trouble(f"No data is called \"{name}\": give its path in {conf['file']}")


def usable(conf, name):
    """A model of heights that config.json does not know is replaced by those of Mapterhorn."""
    return "heights" if name.startswith("dem_") and name not in PRODUCTS and name not in conf["data"] else name


def files(conf, name, bbox, whole=True):
    """Paths of one of the data of a map, for the area. Stops with a message when something is missing."""
    name = usable(conf, name)
    mine = own(conf, name)
    if mine:
        return mine
    if conf["data"].get(name) and name not in PRODUCTS and not name.startswith("osm_") and name != "heights":
        raise Trouble(f"File not found: {conf['data'][name]} (data \"{name}\" of {conf['file']})")
    if not bbox:
        raise Trouble("Draw the area of the map first")
    found = wanted(conf, name, whole_tiles(bbox) if whole else bbox)
    missing = [what for what, path, _ in found if not path]
    if missing:
        raise Trouble("Data to download first: " + ", ".join(missing[:6]) + ("..." if len(missing) > 6 else ""))
    if not found:
        raise Trouble("This area is outside France: choose OpenStreetMap in \"Data\"")
    return [p for _, p, _ in found]


# ---------------------------------------------------------------- catalogues

def feed(url):
    """Entries of an Atom feed of IGN: title, address, size and checksum."""
    out, page, pages = [], 1, 1
    while page <= pages:
        try:
            root = ET.fromstring(read(f"{url}{'&' if '?' in url else '?'}page={page}"))
        except ET.ParseError:
            raise Trouble(f"{url.split('/')[2]} gives an answer that cannot be read. Try again later")
        get = lambda e, k: next((v for a, v in e.attrib.items() if a.rsplit("}", 1)[-1] == k), None)
        pages = int(get(root, "pagecount") or 1)
        for e in root:
            if e.tag.endswith("}entry"):
                sub = {c.tag.rsplit("}", 1)[-1]: c for c in e}
                link = next((c for c in e if c.tag.endswith("}link") and get(c, "href")), None)
                size = next((get(c, "length") for c in (e, *e) if get(c, "length")), None)
                # the entries of files have no title, only those of editions do
                text, title, name = ((sub[k].text or "").strip() if k in sub else "" for k in ("content", "title", "id"))
                out.append({"title": title, "url": get(link, "href") if link is not None else name,
                            "size": int(size or 0), "md5": text.lower() if re.fullmatch(r"[0-9a-fA-F]{32}", text) else None})
        page += 1
    return out


def ign(name, zone):
    """The newest edition of a product for a department: its date and its files."""
    product, _, title, label, _ = PRODUCTS[name]
    form = "GPKG" if name == "bdtopo_france" else "ASC"
    def look():
        editions = {}
        for e in feed(f"{IGN}/resource/{product}?zone={zone}&format={form}"):
            m = re.match(title.format(zone=zone), e["title"])
            if m:
                editions[m[1]] = e["title"]
        if not editions:
            raise Trouble(f"IGN's server has no {label} for {zone}")
        date = max(editions)
        parts = [f for f in feed(f"{IGN}/resource/{product}/{editions[date]}") if re.search(r"\.7z(\.\d+)?$", f["url"])]
        if not parts:
            raise Trouble(f"No file found on IGN's server for {editions[date]}")
        return {"date": date, "files": sorted(parts, key=lambda f: f["url"])}
    return once((name, zone), look)


def extracts(conf):
    """Geofabrik's list of extracts, kept in the library for a month."""
    path = os.path.join(conf["library"], "geofabrik.json")
    if not os.path.exists(path) or time.time() - os.path.getmtime(path) > 30 * 86400:
        try:
            data = read(GEOFABRIK + "/index-v1.json")
            json.loads(data)
            os.makedirs(conf["library"], exist_ok=True)
            with open(path + ".part", "wb") as f:
                f.write(data)
            os.replace(path + ".part", path)
        except Trouble:
            if not os.path.exists(path):
                raise
    with open(path, encoding="utf-8") as f:
        return {f["properties"]["id"]: f for f in json.load(f)["features"]}


def suggested(conf, bbox):
    """Extracts that hold the whole area, else its centre, smallest first. Continents are left out."""
    import shapely
    from shapely.geometry import box, shape
    found = []
    for i, f in extracts(conf).items():
        p = f["properties"]
        if not f.get("geometry") or not p.get("parent") or not p.get("urls", {}).get("pbf"):
            continue
        g = shapely.make_valid(shape(f["geometry"]))
        share = g.intersection(box(*bbox)).area / box(*bbox).area
        if share > .02:
            found.append((share, g.area, i, p))
    best = max((f[0] for f in found), default=0)
    found = sorted((f for f in found if f[0] > best * .5), key=lambda f: f[1])
    out, most = [], 0
    for share, _, i, p in found:                # a larger one is only worth it when it holds more of the area
        if share > most + .02:
            out.append({"id": i.replace("/", "-"), "key": i, "name": re.sub(r"<[^>]+>", " ", p["name"]), "share": round(share, 3), "url": p["urls"]["pbf"]})
            most = share
    return out[:4]


def extract(conf, name):
    for i, f in extracts(conf).items():
        if i.replace("/", "-") == name:
            return f
    raise Trouble(f"Geofabrik has no extract called {name}")


def pbf(conf, name):
    """Size and checksum of an extract."""
    def look():
        url = extract(conf, name)["properties"]["urls"]["pbf"].replace("https://download.geofabrik.de", GEOFABRIK)
        try:
            with web(url, method="HEAD") as r:
                size = int(r.headers.get("Content-Length") or 0)
                latest, url = url, r.geturl()               # "latest" leads to a dated file, which alone can be resumed another day
        except urllib.error.HTTPError as e:
            refused(e, url)
            raise Trouble(f"Geofabrik answers {e.code} for {url}")
        except OSError as e:
            raise Trouble(f"Geofabrik cannot be reached: {e}")
        m = None
        for u in dict.fromkeys((url, latest)):
            try:
                m = re.match(r"[0-9a-f]{32}", read(u + ".md5").decode("ascii", "ignore"))
                break
            except Trouble:
                pass
        return {"url": url, "size": size, "md5": m and m[0]}
    return once(("pbf", name), look)


# ---------------------------------------------------------------- the plan

def plan(conf, spec, online=True):
    """What a map needs: one row for each kind of data, with what is here and what must be downloaded."""
    bbox = spec.get("bbox")
    names = {**spec["data"], "dem": spec["dem"]}
    labels = {"bdtopo": "Map objects", "osm": "Trails, scree, rock" if spec["source"] == "bdtopo" else "Map objects", "dem": "Heights"}
    makers = {"bdtopo_france": "BD TOPO, IGN", "dem_france": "RGE ALTI 5 m, IGN", "heights": "Mapterhorn"}
    rows, todo, wrong = [], [], []
    if not os.path.exists(conf["mkgmap"]):
        rows.append({"what": "Writer of Garmin maps", "maker": "mkgmap", "here": [], "missing": ["release r4924"], "size": 3.4e6, "about": True})
        todo.append({"name": "mkgmap", "key": "", "title": "mkgmap", "size": 3.4e6})
    area = bbox and whole_tiles(bbox)
    france = bool(bbox) and bool(in_france(bbox))             # the area as drawn: its whole tiles may reach a little further
    for role, name in names.items():
        name = usable(conf, name)
        row = {"what": labels.get(role, role), "maker": makers.get(name, "OpenStreetMap" if name.startswith("osm") else name), "here": [], "missing": [], "size": 0}
        rows.append(row)
        if own(conf, name):
            row["own"] = True
            continue
        if not area:
            row["note"] = "Draw an area first"
            continue
        try:
            found = [] if name in (*PRODUCTS, "osm_france") and not france else wanted(conf, name, area)
        except Trouble as e:
            row["note"] = str(e)
            wrong.append(str(e))
            continue
        if not found:
            row["note"] = "The area is outside France"
            row["outside"] = True
            wrong.append(row["note"])
            continue
        if name in PRODUCTS and any(not p for _, p, _ in found):
            row["unused"] = not_used(conf, name)
        if name == "heights":
            miss = [k for _, p, k in found if not p]
            row["here"] = [f"{len(found) - len(miss)} squares"] if len(miss) < len(found) else []
            if miss:
                row["missing"], row["size"], row["about"] = [f"{len(miss)} square{'s' * (len(miss) > 1)} of about 28 km"], len(miss) * 16e6, True
                todo += [{"name": name, "key": k, "title": f"Heights, square {k[0]} {k[1]}", "size": 16e6} for k in miss]
            continue
        row["here"] = [w for w, p, _ in found if p]
        miss = [(w, k) for w, p, k in found if not p]
        row["missing"] = [w for w, _ in miss]
        if miss and online:
            def size(m):
                f = ign(name, m[1]) if name in PRODUCTS else {"files": [pbf(conf, m[1])]}
                return {"name": name, "key": m[1], "title": f"{row['maker'].split(',')[0]}, {m[0]}", "size": sum(x["size"] for x in f["files"]), "date": f.get("date")}
            try:
                with ThreadPoolExecutor(4) as pool:
                    got = list(pool.map(size, miss))
                row["size"] = sum(g["size"] for g in got)
                todo += got
            except Trouble as e:
                row["note"] = str(e)
                wrong.append(str(e))
    total = sum(t["size"] for t in todo)
    room = sum(t["size"] * (PRODUCTS[t["name"]][4] if t["name"] in PRODUCTS else 2.5 if t["name"] != "heights" else 1.5) for t in todo)
    os.makedirs(conf["library"], exist_ok=True)
    free = shutil.disk_usage(conf["library"]).free
    return {"rows": rows, "todo": todo, "size": total, "room": room, "free": free, "library": conf["library"], "wrong": wrong,
            "ready": not wrong and all(not r["missing"] and "note" not in r for r in rows)}


# ---------------------------------------------------------------- downloading

class Progress:
    """Prints a line that the interface understands, at most twice a second."""

    def __init__(self, total):
        self.total, self.before, self.last = total, 0, 0

    def __call__(self, title, done, always=False):
        if always or time.time() - self.last > .5:
            self.last = time.time()
            print(f"PROGRESS {int(self.before + done)} {int(self.total)} {title}", flush=True)


def fetch(f, path, say):
    """Downloads one file, carries on where it stopped, and checks its size and checksum."""
    part = path + ".part"
    for turn in range(8):
        start = os.path.getsize(part) if os.path.exists(part) else 0
        if f["size"] and start >= f["size"]:
            break
        try:
            with web(f["url"], start) as r:
                if start and r.status != 206:
                    start = 0
                with open(part, "ab" if start else "wb") as g:
                    while True:
                        b = r.read(1 << 20)
                        if not b:
                            break
                        g.write(b)
                        start += len(b)
                        say(start)
            if not f["size"] or start >= f["size"]:
                break
        except urllib.error.HTTPError as e:
            refused(e, f["url"])
            if e.code == 416:
                os.remove(part)
            elif e.code < 500:
                raise Trouble(f"{f['url'].split('/')[2]} answers {e.code} for {os.path.basename(path)}")
        except OSError as e:
            if turn == 7:
                raise Trouble(f"The download of {os.path.basename(path)} stops: {e}. Try again: it carries on from there")
        time.sleep(min(2 ** turn, 30) if turn else 1)
    if f["size"] and os.path.getsize(part) != f["size"]:
        wrong = os.path.getsize(part) > f["size"]
        if wrong:
            os.remove(part)
        raise Trouble(f"{os.path.basename(path)} is not complete. Try again")
    if f.get("md5"):
        h = hashlib.md5()
        with open(part, "rb") as g:
            while b := g.read(1 << 22):
                h.update(b)
        if h.hexdigest() != f["md5"]:
            os.remove(part)
            raise Trouble(f"{os.path.basename(path)} was damaged on the way (wrong checksum) and has been deleted. Try again")
    os.replace(part, path)


def joined(parts, path):
    """An archive in several parts is made whole again."""
    if len(parts) == 1:
        return parts[0]
    with open(path, "wb") as out:
        for p in parts:
            with open(p, "rb") as f:
                shutil.copyfileobj(f, out, 1 << 22)
    return path


def take_out(archive, folder, right):
    """Unpacks the files wanted from a 7z archive. Returns their paths."""
    import py7zr
    with py7zr.SevenZipFile(archive) as z:
        want = [n for n in z.getnames() if right(n)]
        if not want:
            raise Trouble(f"{os.path.basename(archive)} does not hold what was expected")
        z.extract(path=folder, targets=want)
    return [os.path.join(folder, n) for n in want]


def one_grid(sheets, out):
    """Joins the many sheets of RGE ALTI into one compressed GeoTIFF, by rows of sheets to spare memory."""
    import numpy as np, rasterio
    from rasterio.transform import from_origin
    info = []
    for p in sheets:
        with rasterio.open(p) as d:
            info.append((d.bounds.left, d.bounds.top, d.width, d.height, d.transform.a, d.nodata, p))
    cell = info[0][4]
    x0, y1 = min(i[0] for i in info), max(i[1] for i in info)
    col, row = (lambda x: round((x - x0) / cell)), (lambda y: round((y1 - y) / cell))
    w, h = max(col(i[0]) + i[2] for i in info), max(row(i[1]) + i[3] for i in info)
    rows = {}
    for i in info:
        rows.setdefault(row(i[1]), []).append(i)
    with rasterio.open(out, "w", driver="GTiff", width=w, height=h, count=1, dtype="float32", crs="EPSG:2154", transform=from_origin(x0, y1, cell, cell),
                       nodata=-99999, tiled=True, blockxsize=256, blockysize=256, compress="deflate", predictor=3, bigtiff="if_safer") as g:
        rest, at = np.zeros((0, w), "float32"), 0
        def put(a, last=False):
            nonlocal rest, at
            rest = np.concatenate([rest, a]) if len(a) else rest
            n = len(rest) if last else len(rest) // 256 * 256              # whole blocks only, or the file grows
            if n:
                g.write(rest[:n], 1, window=rasterio.windows.Window(0, at, w, n))
                rest, at = rest[n:].copy(), at + n
        here = 0
        for r in sorted(rows):
            if r > here:                                                    # no sheet there
                put(np.full((r - here, w), -99999, "float32"))
                here = r
            deep = max(i[3] for i in rows[r])
            a = np.full((deep, w), -99999, "float32")
            for left, _, iw, ih, _, nodata, p in rows[r]:
                with rasterio.open(p) as d:
                    v = d.read(1).astype("float32")
                if nodata is not None:
                    v[v == nodata] = -99999
                v[v < -1000] = -99999
                c = col(left)
                a[:ih, c:c + iw] = np.where(v > -99999, v, a[:ih, c:c + iw])
            put(a)
            here = r + deep
        put(np.zeros((0, w), "float32"), last=True)


def heights(cell, path, say):
    """One square of Mapterhorn's heights as a GeoTIFF. Where no fine model exists, the coarser one is used."""
    import numpy as np, rasterio
    from rasterio.io import MemoryFile
    from rasterio.transform import from_origin
    side, size = 2 ** (FINE - CELL), 512

    def tile(z, x, y):
        try:
            with web(f"{MAPTERHORN}/{z}/{x}/{y}.webp") as r:
                data = r.read()
        except urllib.error.HTTPError as e:
            if e.code in (204, 404):
                return None
            data = read(f"{MAPTERHORN}/{z}/{x}/{y}.webp")
        except OSError:
            data = read(f"{MAPTERHORN}/{z}/{x}/{y}.webp")
        if not data:
            return None
        with MemoryFile(data) as m, m.open() as d:
            r, g, b = d.read([1, 2, 3]).astype("float32")
        return r * 256 + g + b / 256 - 32768

    out, X, Y = np.full((side * size, side * size), np.nan, "float32"), cell[0] * side, cell[1] * side
    fine = {}
    with ThreadPoolExecutor(4) as pool:
        spots = [(i, j) for j in range(side) for i in range(side)]
        for n, (s, a) in enumerate(zip(spots, pool.map(lambda s: tile(FINE, X + s[0], Y + s[1]), spots)), 1):
            fine[s] = a
            say(n / len(spots) * 15e6)
        coarse = sorted({(i // 2, j // 2) for (i, j), a in fine.items() if a is None})
        below = dict(zip(coarse, pool.map(lambda s: tile(FINE - 1, X // 2 + s[0], Y // 2 + s[1]), coarse)))
    from scipy.ndimage import zoom
    big = {k: zoom(a, 2, order=1, mode="nearest", grid_mode=True) for k, a in below.items() if a is not None}
    for (i, j), a in fine.items():
        if a is None and (i // 2, j // 2) in big:
            a = big[i // 2, j // 2][j % 2 * size:(j % 2 + 1) * size, i % 2 * size:(i % 2 + 1) * size]
        if a is not None:
            out[j * size:(j + 1) * size, i * size:(i + 1) * size] = a
    if np.isnan(out).all():
        raise Trouble("Mapterhorn has no heights here")
    world = 2 * math.pi * 6378137
    m = world / 2 ** CELL
    with rasterio.open(path, "w", driver="GTiff", width=side * size, height=side * size, count=1, dtype="float32", crs="EPSG:3857", nodata=-99999,
                       transform=from_origin(cell[0] * m - world / 2, world / 2 - cell[1] * m, m / side / size, m / side / size),
                       tiled=True, blockxsize=256, blockysize=256, compress="deflate", predictor=3) as g:
        g.write(np.where(np.isnan(out), -99999, out).astype("float32"), 1)


def get_mkgmap(conf, down, say):
    """The program that writes Garmin files, from its own site. Only the release we know is accepted."""
    import zipfile
    path, folder = os.path.join(down, "mkgmap.zip"), os.path.dirname(conf["mkgmap"])
    fetch({"url": MKGMAP, "size": 0}, path, say)
    with tempfile.TemporaryDirectory(dir=down) as tmp:
        with zipfile.ZipFile(path) as z:
            z.extractall(tmp)
        jar = next(iter(glob.glob(os.path.join(glob.escape(tmp), "**", "mkgmap.jar"), recursive=True)), None)
        if not jar:
            raise Trouble("The mkgmap archive does not hold what was expected")
        with open(jar, "rb") as f:
            if hashlib.sha256(f.read()).hexdigest() != MKGMAP_SUM:
                raise Trouble("The mkgmap received is not the one expected, so it was not installed. Install it by hand: www.mkgmap.org.uk")
        os.makedirs(os.path.dirname(folder), exist_ok=True)
        shutil.move(os.path.dirname(jar), folder)
    os.remove(path)


def download(conf, spec):
    """Brings everything a map still needs. Safe to stop and start again."""
    print("Looking for the data of this area", flush=True)
    p = plan(conf, spec)
    if p["wrong"]:
        raise Trouble(p["wrong"][0])
    if not p["todo"]:
        print("All the data is already here", flush=True)
        return
    if p["room"] * 1.1 > p["free"]:
        raise Trouble(f"Not enough room on the disk: about {p['room'] / 1e9:.0f} GB needed in {conf['library']}, {p['free'] / 1e9:.0f} GB free")
    say, down = Progress(p["size"]), os.path.join(conf["library"], "incoming")
    os.makedirs(down, exist_ok=True)
    for t in p["todo"]:
        name, key, title = t["name"], t["key"], t["title"]
        step = lambda done: say("Downloading " + title, done)
        print(title + (f", {t['size'] / 1e6:.0f} MB" if name != "heights" else ""), flush=True)
        if name == "mkgmap":
            get_mkgmap(conf, down, step)
        elif name == "heights":
            folder = os.path.join(conf["library"], "heights")
            os.makedirs(folder, exist_ok=True)
            tmp = os.path.join(down, "heights.tif")
            heights(key, tmp, step)
            os.replace(tmp, os.path.join(folder, "{}_{}_{}.tif".format(CELL, *key)))
        elif name in PRODUCTS:
            folder, edition = os.path.join(conf["library"], PRODUCTS[name][1]), ign(name, key)
            os.makedirs(folder, exist_ok=True)
            parts, before = [], 0
            for f in edition["files"]:
                path = os.path.join(down, os.path.basename(f["url"]))
                if not os.path.exists(path) or f["size"] and os.path.getsize(path) != f["size"]:
                    fetch(f, path, lambda n, b=before: step(b + n))
                parts.append(path)
                before += f["size"]
            say("Unpacking " + title, before, always=True)
            whole = joined(parts, os.path.join(down, key + ".7z"))
            with tempfile.TemporaryDirectory(dir=down) as tmp:
                if name == "bdtopo_france":
                    got = max(take_out(whole, tmp, lambda n: n.endswith(".gpkg")), key=os.path.getsize)
                    os.replace(got, os.path.join(folder, f"{key}_{edition['date']}.gpkg"))
                else:
                    # the archive also holds distances and sources, on grids of the same form
                    sheets = take_out(whole, tmp, lambda n: n.lower().endswith(".asc") and "_MNT_" in os.path.basename(n))
                    say("Joining the sheets of " + title, before, always=True)
                    one_grid(sheets, os.path.join(tmp, "x.tif"))
                    os.replace(os.path.join(tmp, "x.tif"), os.path.join(folder, f"{key}_{edition['date']}.tif"))
            for f in {*parts, whole}:
                os.remove(f)
        else:
            folder = os.path.join(conf["library"], "osm")
            os.makedirs(folder, exist_ok=True)
            f = pbf(conf, key)
            path = os.path.join(down, os.path.basename(f["url"]))
            for old in glob.glob(os.path.join(glob.escape(down), glob.escape(key) + "-*.osm.pbf.part")):
                if old != path + ".part":                   # begun another day: the file has changed since
                    os.remove(old)
            fetch(f, path, step)
            with open(os.path.join(folder, key + ".outline.json"), "w", encoding="utf-8") as f:
                json.dump(extract(conf, key)["geometry"], f)
            os.replace(path, os.path.join(folder, key + ".osm.pbf"))
        say.before += t["size"]
        say("Ready: " + title, 0, always=True)
    print("All the data is here", flush=True)
