#!/usr/bin/env python3
"""Topographic vector maps for Garmin watches.

  ./ossau ui                                     user interface, in the browser
  ./ossau list                                   maps, styles and groups of objects
  ./ossau build luchon_topo25                    builds a whole map; run it again after a stop, it carries on
  ./ossau build luchon_topo25 --bbox W S E N     only an area, as luchon_topo25_part.img
  options: --style NAME  --hide buildings hedge ...  --jobs N  --out FILE.img  --relief

config.json   where the data and mkgmap are on this computer
maps/*.json   one file per map: source, data, area, style, family number
styles/       how objects look        classes.json   what objects exist
sources/      one module per kind of data: turns it into those classes
"""
import argparse, glob, hashlib, importlib, json, multiprocessing, os, shutil, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor, as_completed

HERE = os.path.dirname(os.path.abspath(__file__))
UNIT = 360 / 2 ** 24 * 2048             # tiles must follow this grid, or thin gaps show between them
WIDE, HIGH = 5, 3                       # tile size in units: about 17 x 15 km in France
JOB_MEMORY = 3                          # GB for each tile being built


# ---------------------------------------------------------------- settings

def read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        sys.exit(f"File not found: {path}")
    except json.JSONDecodeError as e:
        sys.exit(f"{path}: {e}")


def config():
    """config.json, with full paths. Everything in it is optional."""
    path = os.path.abspath(os.environ.get("OSSAU_CONFIG", os.path.join(HERE, "config.json")))
    conf = read_json(path) if os.path.exists(path) or "OSSAU_CONFIG" in os.environ else {}
    full = lambda p: os.path.normpath(os.path.join(os.path.dirname(path), os.path.expanduser(p)))
    given = full(conf["mkgmap"]) if conf.get("mkgmap") else ""
    # without a mkgmap of the user, the one that library.py downloads
    conf.update(file=path, mkgmap=given if os.path.exists(given) else os.path.join(HERE, "tools", "mkgmap-r4924", "mkgmap.jar"), memory=conf.get("memory", "3000m"), work=full(conf.get("work", "work")),
                output=full(conf.get("output", "output")), library=full(conf.get("library", "data")),
                data={k: full(v) for k, v in conf.get("data", {}).items()})
    return conf


def settings(conf, spec, key, bbox=None, style=None, hide=(), relief=False, part=False):
    """Everything a build needs, from the content of a map file, config.json and the options."""
    import library
    area = bbox or spec.get("bbox")

    def data(name):
        """The files of config.json, or else those of the library that this area needs."""
        try:
            return library.files(conf, name, area, whole=key != "preview")
        except library.Trouble as e:
            sys.exit(str(e))

    def single(name):
        f = data(name)
        return f[0] if len(f) == 1 else f
    s = {"map": key + ("_part" if part else ""), "title": spec["title"] + (" part" if part else ""), "source": spec["source"],
         # a map drawn with other colours must not share its family number, or the watch mixes them
         "family": spec["family"] + (500 if part else 0), "bbox": area,
         "data": {k: single(v) for k, v in spec["data"].items()}, "dem": data(spec["dem"]), "cell": spec.get("cell", 5),
         "crs": spec.get("crs") or source_module(spec["source"]).CRS, "country": spec.get("country"),
         "credit": spec.get("credit") if library.usable(conf, spec["dem"]) == spec["dem"] else library.CREDIT, "area_name": spec.get("area_name"),
         "style": style or spec["style"], "hide": sorted(set(spec.get("hide", [])) | set(hide)), "show": spec.get("show", []), "relief": relief}
    if not 60000 < s["family"] < 65000:
        sys.exit("The family number must be between 60001 and 64999: lower ones are used by other maps")
    return s


def source_module(name):
    return importlib.import_module("sources." + name)


def source_of(s):
    return source_module(s["source"])


def signature(s):
    """Short code that changes with the settings, the style, the programs or the data: finished tiles are valid for one code only."""
    from style import Style
    h = hashlib.sha1(json.dumps([s, Style(s["style"]).data], sort_keys=True).encode())
    # only the programs that draw this map, so that work on another source does not make its tiles out of date
    src = source_of(s)
    used = {m.__file__ for n, m in sys.modules.items() if n.startswith("sources.") and (n == src.__name__ or n.split(".")[1] in src.USES)}
    for f in sorted(used) + [os.path.join(HERE, x) for x in ("ossau.py", "drawing.py", "terrain.py", "style.py", "classes.json")]:
        with open(f, "rb") as g:
            h.update(g.read())
    for f in [*src.signature(s), *s["dem"]]:
        h.update(f"{os.path.basename(f)} {os.path.getsize(f)} {int(os.path.getmtime(f))}".encode())
    return h.hexdigest()[:8]


# ---------------------------------------------------------------- mkgmap

def mkgmap(tools, s, folder, *args, **run):
    """Runs mkgmap with the options that must be the same for every tile of a map."""
    src, name = source_of(s), s["title"]
    subprocess.run(["java", "-Xmx" + tools["memory"], "-jar", tools["mkgmap"], "--output-dir=" + folder,
                    f"--family-id={s['family']}", "--product-id=1", "--family-name=" + name, "--series-name=" + name, "--description=" + name,
                    "--area-name=" + (s["area_name"] or src.AREA), "--copyright-message=" + (s["credit"] or src.CREDIT), "--code-page=1252", "--lower-case", "--draw-priority=26",
                    *args], check=True, **run)


# ---------------------------------------------------------------- one tile

def draw(s, bbox, kind):
    """The objects of a rectangle given in degrees, in a drawing of the given kind."""
    import geopandas as gpd
    from shapely.geometry import box
    from style import Style
    from terrain import Terrain
    style, src = Style(s["style"]), source_of(s)
    # the frame is a rectangle in degrees, so slightly tilted in the metric system of the source
    frame = gpd.GeoSeries([box(*bbox).segmentize(.005)], crs=4326).to_crs(s["crs"]).iloc[0]
    drawing = kind(frame, s["crs"], style.classes, style.hidden(s["hide"], s["show"]), style.smallest())
    tile, terrain = src.Source(s, frame), Terrain(s["dem"], frame, s["cell"], s["crs"], style.data["terrain"])
    tile.ground(drawing)
    terrain.draw(drawing, tile.sea)
    tile.objects(drawing, terrain)
    return drawing


def preview(job):
    """Objects of a small area as GeoJSON, for the user interface."""
    from drawing import Sketch
    s = job["settings"]
    source_of(s).prepare(s)
    draw(s, job["bbox"], Sketch).write(job["out"])


def build_tile(job):
    from drawing import Drawing
    from style import Style
    if job["settings"].get("web"):
        import webmap
        return webmap.build_tile(job, draw)
    from terrain import write_hgt
    s, tools, number, bbox, folder, out = (job[k] for k in ("settings", "tools", "number", "bbox", "folder", "out"))
    style, drawing = Style(s["style"]), draw(s, bbox, Drawing)
    osm, rules, heights = os.path.join(folder, "map.osm"), os.path.join(folder, "style"), []
    drawing.save(osm, bbox)
    style.write_rules(rules)
    print(" ".join(f"{k}:{v}" for k, v in sorted(drawing.count.items())), flush=True)
    if s["relief"]:
        hgt = os.path.join(folder, "hgt")
        write_hgt(s["dem"], bbox, hgt)
        heights = ["--dem=" + hgt, "--dem-dists=3312,6624,13248,19872,26512,53024"]
    mkgmap(tools, s, folder, f"--mapname={number}", "--style-file=" + rules, "--keep-going", "--reduce-point-density=1.2",
           "--reduce-point-density-polygon=2.5", "--polygon-size-limits=24:0, 23:2, 22:3, 21:6, 20:8, 18:10, 16:0", *heights, osm)
    shutil.move(os.path.join(folder, f"{number}.img"), out)


# ---------------------------------------------------------------- a whole map

def list_tiles(s):
    """Tiles that hold some land of the source, from south to north."""
    import shapely
    from shapely.geometry import box
    land = source_of(s).coverage(s).to_crs(4326).values
    parts = shapely.buffer(shapely.force_2d(land), 0)
    tree, (w, so, e, n) = shapely.STRtree(parts), shapely.total_bounds(parts)
    b = s["bbox"] or (w, so, e, n)
    w, so, e, n = max(w, b[0]), max(so, b[1]), min(e, b[2]), min(n, b[3])
    if w >= e or so >= n:
        return []
    dx, dy, out = WIDE * UNIT, HIGH * UNIT, []
    for j in range(int(so // dy), int(n // dy) + 1):
        for i in range(int(w // dx), int(e // dx) + 1):
            t = (i * dx, j * dy, (i + 1) * dx, (j + 1) * dy)
            seen = box(*t).intersection(box(w, so, e, n))
            if sum(parts[k].intersection(seen).area for k in tree.query(seen)) > 1e-6:
                out.append(t)
    return out


def default_jobs():
    """As many as memory allows, with two processors left free."""
    memory = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2 ** 30
    return max(1, min(int(memory * .75 / JOB_MEMORY), (os.cpu_count() or 2) - 2))


def run_tile(job, seconds, t0):
    """Builds one tile in a process of its own. Returns its number, the time taken and the error, if any."""
    number, out = job["number"], job["out"]
    if os.path.exists(out):
        return number, 0, None
    if seconds and time.time() - t0 > seconds:
        return number, 0, "not started"
    t = time.time()
    shutil.rmtree(job["folder"], ignore_errors=True)
    os.makedirs(job["folder"])
    path = os.path.join(job["folder"], "job.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump({**job, "out": out + ".part"}, f, indent=1)
    p = subprocess.run([sys.executable, "-B", os.path.abspath(__file__), "tile", path], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       text=True, env={**os.environ, "OMP_NUM_THREADS": "1"})
    if p.returncode:
        return number, time.time() - t, p.stdout.strip()[-400:] or f"stopped with code {p.returncode}"
    os.replace(out + ".part", out)
    shutil.rmtree(job["folder"], ignore_errors=True)
    return number, time.time() - t, None


def fetch(a):
    """Downloads the data that a map needs. The argument is the name of a map, or a file with its content."""
    import library
    conf = config()
    try:
        library.download(conf, read_json(a.map if a.map.endswith(".json") else os.path.join(HERE, "maps", a.map + ".json")))
    except library.Trouble as e:
        sys.exit(str(e))


def build(a):
    t0 = time.time()
    conf = config()
    if a.fetch:
        fetch(a)
    s = settings(conf, read_json(os.path.join(HERE, "maps", a.map + ".json")), a.map, a.bbox, a.style, a.hide, a.relief, a.bbox is not None)
    first = s["style"]
    if a.web:                                       # tiles for every style: the one of the map is only the first to be shown
        import webmap
        s.update(map=s["map"] + "_web", web=True, style=webmap.data_style(), relief=False)
    elif not os.path.exists(conf["mkgmap"]):
        sys.exit("mkgmap is missing: press Download in the interface, or add --fetch")
    tools = {k: conf[k] for k in ("mkgmap", "memory", "work")}
    tools["out"] = os.path.abspath(a.out) if a.out else os.path.join(conf["output"], s["map"] + ("" if a.web else ".img"))
    kind = "mbtiles" if a.web else "img"
    from style import Style
    style = Style(s["style"])
    style.hidden(s["hide"])                         # stops here on a wrong name
    source_of(s).prepare(s)
    work = os.path.join(tools["work"], s["map"])
    folder = os.path.join(work, signature(s))
    if not os.path.exists(folder) and glob.glob(os.path.join(work, "*", "tiles")):
        print("Settings, style, programs or data have changed since the last build: starting afresh")
    os.makedirs(os.path.join(folder, "tiles"), exist_ok=True)
    print("Working in " + folder, flush=True)

    # the list of tiles is made once, in a process of its own: the communes of France take 2 GB of memory
    listing = os.path.join(folder, "tiles.json")
    if not os.path.exists(listing):
        print("Listing the tiles", flush=True)
        with multiprocessing.get_context("spawn").Pool(1) as p:
            tiles = p.apply(list_tiles, (s,))
        with open(listing, "w") as f:
            json.dump(tiles, f)
    tiles = read_json(listing)
    if not 0 < len(tiles) < 1000:
        sys.exit(f"{len(tiles)} tiles: " + ("nothing to draw in this area" if not tiles else "too many for one map, use a smaller area"))
    jobs = [{"settings": s, "tools": tools, "number": s["family"] * 1000 + k, "bbox": b,
             "folder": os.path.join(folder, f"tile_{s['family'] * 1000 + k}"),
             "out": os.path.join(folder, "tiles", f"{s['family'] * 1000 + k}.{kind}")} for k, b in enumerate(tiles, 1)]
    at_once = a.jobs or default_jobs()
    done = sum(os.path.exists(j["out"]) for j in jobs)
    print(f"{len(jobs)} tiles, {at_once} at a time" + (f", {done} already done" if done else ""), flush=True)
    left = jobs
    for n in (at_once, 1):                          # a tile that failed, often for lack of memory, is tried again alone
        again = []
        with ThreadPoolExecutor(n) as pool:
            for f in as_completed([pool.submit(run_tile, j, a.limit, t0) for j in left]):
                number, t, error = f.result()
                if error:
                    again.append(next(j for j in jobs if j["number"] == number))
                    if error != "not started":
                        print(f"{number}: FAILED after {t:.0f} s: {error}", flush=True)
                elif t:
                    done += 1
                    size = os.path.getsize(os.path.join(folder, "tiles", f"{number}.{kind}")) / 1e6
                    print(f"{number}: {t:.0f} s, {size:.1f} MB ({done}/{len(jobs)})", flush=True)
        left = again
        if not left or a.limit and time.time() - t0 > a.limit:
            break
    if left:
        sys.exit(f"{len(left)} tiles left after {time.time() - t0:.0f} s: run the same command again")

    if a.web:
        webmap.finish(s, first, [j["out"] for j in jobs], tiles, tools["out"], s["credit"] or source_of(s).CREDIT)
        size = os.path.getsize(os.path.join(tools["out"], "map.pmtiles")) / 1e6
        return print(f"{tools['out']}: {len(jobs)} tiles, {size:.0f} MB, {time.time() - t0:.0f} s in this run")

    # a watch can mix up symbol files of the same name, so each map has its own
    typ, joined = os.path.join(folder, f"{s['family']:08d}.txt"), os.path.join(folder, "joined")
    style.write_typ(typ, s["family"])
    shutil.rmtree(joined, ignore_errors=True)
    os.makedirs(joined)
    mkgmap(tools, s, joined, "--gmapsupp", *(j["out"] for j in jobs), typ, stdout=subprocess.DEVNULL)
    os.makedirs(os.path.dirname(tools["out"]), exist_ok=True)
    shutil.copyfile(os.path.join(joined, "gmapsupp.img"), tools["out"])
    shutil.rmtree(joined, ignore_errors=True)
    print(f"{tools['out']}: {len(jobs)} tiles, {os.path.getsize(tools['out']) / 1e6:.0f} MB, {time.time() - t0:.0f} s in this run")


def show_list(_):
    from style import load_classes
    for folder, text in (("maps", "Maps"), ("styles", "Styles")):
        print(text)
        for f in sorted(glob.glob(os.path.join(HERE, folder, "*.json"))):
            print(f"  {os.path.basename(f)[:-5]:<18}{read_json(f)['title']}")
    groups = {}
    for k, c in load_classes().items():
        groups.setdefault(c["group"], []).append(k)
    print("Groups and classes, for --hide")
    for g, ks in groups.items():
        print(f"  {g:<18}{' '.join(ks)}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="maps, styles and groups of objects").set_defaults(do=show_list)
    b = sub.add_parser("build", help="builds a map")
    b.add_argument("map", help="name of a file of maps/, without .json")
    b.add_argument("--bbox", type=float, nargs=4, metavar=("W", "S", "E", "N"), help="only this area, in degrees; whole tiles are drawn")
    b.add_argument("--style", help="another style than the one of the map")
    b.add_argument("--hide", nargs="+", default=[], metavar="CLASS", help="groups or classes to leave out")
    b.add_argument("--jobs", type=int, help=f"tiles at once, about {JOB_MEMORY} GB of memory each")
    b.add_argument("--out", help="file to write")
    b.add_argument("--relief", action="store_true", help="store heights for relief shading (GPXSee; not used by the watch)")
    b.add_argument("--web", action="store_true", help="vector tiles for web pages and applications, instead of a file for the watch")
    b.add_argument("--fetch", action="store_true", help="first downloads the data that is missing")
    b.add_argument("--limit", type=float, default=0, help="stop starting new tiles after this many seconds")
    b.set_defaults(do=build)
    f = sub.add_parser("fetch", help="downloads the data that a map needs")
    f.add_argument("map", help="name of a file of maps/, without .json")
    f.set_defaults(do=fetch)
    t = sub.add_parser("tile")
    t.add_argument("job")
    t.set_defaults(do=lambda a: build_tile(read_json(a.job)))
    p = sub.add_parser("preview")
    p.add_argument("job")
    p.set_defaults(do=lambda a: preview(read_json(a.job)))
    u = sub.add_parser("ui", help="opens the user interface in the browser")
    u.add_argument("--port", type=int, default=8425)
    u.add_argument("--no-browser", action="store_true")
    u.set_defaults(do=lambda a: importlib.import_module("server").serve(a.port, not a.no_browser))
    a = ap.parse_args()
    a.do(a)


if __name__ == "__main__":
    main()
