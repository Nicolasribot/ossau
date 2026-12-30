"""The user interface: a small web server for this computer only, and the page in ui/.

GET  /api/state               maps, styles, classes, data, finished files, the build in progress
GET  /api/style/NAME          a style, complete
POST /api/preview             objects of a small area, as GeoJSON
POST /api/plan                the data an area needs: what is here, what to download
POST /api/save-map, save-style, build, fetch, stop, show
GET  /tiles/Z/X/Y             tiles of "scan25_cache" in config.json, if any, to compare
GET  /web/MAP/...             a finished web map
GET  /back/N/Z/X/Y            tiles of the N-th address of "backgrounds" in config.json, such as a MapProxy server
"""
import glob, json, mimetypes, os, re, secrets, signal, sqlite3, subprocess, sys, tempfile, threading, time, traceback, urllib.error, urllib.parse, urllib.request, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import library, ossau
from style import Style, load_classes

HERE, NAME = ossau.HERE, re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")
OURS = ("topo25", "topo25_classic", "plan", "plan_ski", "ski", "mtb", "light")             # styles that come with the program: never overwritten
TOKEN = secrets.token_hex(16)                   # the page sends it back, so that another web site cannot give orders
LOCK = threading.Lock()


class Problem(Exception):
    """An error to show to the user."""


def path_of(folder, name):
    if not NAME.match(name or ""):
        raise Problem("A name holds only small letters, digits, _ and -")
    return os.path.join(HERE, folder, name + ".json")


def names(folder):
    return sorted(os.path.basename(f)[:-5] for f in glob.glob(os.path.join(HERE, folder, "*.json")))


def load(folder, name):
    with open(path_of(folder, name), encoding="utf-8") as f:
        return json.load(f)


def checked(work, *args, **more):
    """Our programs stop with a message when a setting is wrong: pass it on."""
    try:
        return work(*args, **more)
    except SystemExit as e:
        raise Problem(str(e))


def differences(new, base):
    """What a style changes in the one it extends."""
    out = {}
    for k, v in new.items():
        if k not in base:
            out[k] = v
        elif isinstance(v, dict) and isinstance(base[k], dict):
            d = differences(v, base[k])
            if d:
                out[k] = d
        elif v != base[k]:
            out[k] = v
    return out


def write_json(path, d):
    """One line for each class, as in the files that come with the program."""
    def text(v, depth):
        if isinstance(v, dict) and v and depth < 2:
            pad = "  " * (depth + 1)
            return "{\n" + ",\n".join(f"{pad}{json.dumps(k)}: {text(x, depth + 1)}" for k, x in v.items()) + "\n" + "  " * depth + "}"
        return json.dumps(v, ensure_ascii=False)
    with open(path + ".part", "w", encoding="utf-8") as f:
        f.write(text(d, 0) + "\n")
    os.replace(path + ".part", path)


# ---------------------------------------------------------------- building

class Build:
    """The build or the download in progress, or the last one."""

    def __init__(self):
        self.process, self.info = None, None

    def start(self, kind, name, *more):
        with LOCK:
            if self.process and self.process.poll() is None:
                raise Problem("A build or a download is already running")
            cmd = [sys.executable, "-B", "-u", os.path.join(HERE, "ossau.py"), kind, name, *more]
            self.info = {"kind": kind, "map": "" if kind == "fetch" else name, "web": "--web" in more, "state": "running", "done": 0, "total": 0, "failed": 0, "start": time.time(), "log": []}
            self.process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
            threading.Thread(target=self.follow, args=(self.process, self.info), daemon=True).start()

    def follow(self, process, info):
        for line in process.stdout:
            line = line.rstrip()
            if not line or line.startswith(("Mkgmap version", "Time ", "Number of", "Total time", "WARNING (global)")):
                continue
            if line.startswith("PROGRESS "):
                _, done, of, step = line.split(" ", 3)
                now, done = time.time(), int(done)
                # speed of this file in the last 20 seconds: another server can be a hundred times slower
                seen = [x for x in info.get("seen", []) if x[0] > now - 20] if step == info.get("load", {}).get("step") else []
                info["seen"] = [*seen, (now, done)]
                info["load"] = {"done": done, "of": int(of), "step": step}
                continue
            if line.startswith("All the data is"):
                info.pop("load", None)
            info["log"] = [*info["log"][-199:], line]
            m = re.search(r"^(\d+) tiles, \d+ at a time(?:, (\d+) already done)?", line)
            if m:
                info["total"], info["done"], info["before"] = int(m[1]), int(m[2] or 0), int(m[2] or 0)
                info["first"] = time.time()
            m = re.search(r"\((\d+)/(\d+)\)$", line)
            if m:
                info["done"] = int(m[1])
            if ": FAILED after" in line:
                info["failed"] += 1
        process.wait()
        if info["state"] != "stopped":
            info["state"] = "done" if process.returncode == 0 else "failed"
        info["end"] = time.time()

    def stop(self):
        with LOCK:
            if self.process and self.process.poll() is None:
                self.info["state"] = "stopped"
                os.killpg(self.process.pid, signal.SIGTERM)

    def state(self):
        if not self.info:
            return None
        i = self.info
        seconds = (i.get("end") or time.time()) - i["start"]
        new = i["done"] - i.get("before", 0)
        left = (time.time() - i["first"]) / new * (i["total"] - i["done"]) if i["state"] == "running" and new else None
        load, seen = i.get("load"), i.get("seen")
        if load and i["state"] == "running" and seen[-1][1] > seen[0][1] and time.time() - seen[0][0] > 3:
            speed = (seen[-1][1] - seen[0][1]) / (time.time() - seen[0][0])
            load, left = {**load, "speed": round(speed)}, (load["of"] - load["done"]) / speed
        return {**{k: i[k] for k in ("kind", "map", "web", "state", "done", "total", "failed", "log")}, "load": load, "seconds": round(seconds), "left": left and round(left)}


BUILD = Build()


# ---------------------------------------------------------------- answers

def state(_=None):
    conf = checked(ossau.config)
    out = []
    for f in sorted(glob.glob(os.path.join(conf["output"], "*.img")), key=os.path.getmtime, reverse=True):
        out.append({"file": os.path.basename(f), "size": os.path.getsize(f), "time": os.path.getmtime(f)})
    for f in glob.glob(os.path.join(glob.escape(conf["output"]), "*", "map.pmtiles")):
        out.append({"file": os.path.basename(os.path.dirname(f)), "web": True, "size": os.path.getsize(f), "time": os.path.getmtime(f)})
    out.sort(key=lambda f: -f["time"])
    kept = [os.path.basename(f)[:-8] for f in sorted(glob.glob(os.path.join(glob.escape(conf["library"]), "osm", "*.osm.pbf")))]
    return {"maps": {n: load("maps", n) for n in names("maps")}, "styles": {n: {k: load("styles", n).get(k, n) for k in ("title", "about")} for n in names("styles")},
            "ours": OURS, "classes": load_classes(), "extracts": kept, "data": {k: bool(library.own(conf, k)) for k in conf["data"]}, "files": out, "build": BUILD.state(), "jobs": ossau.default_jobs(),
            "scan25": os.path.isdir(conf.get("scan25_cache", "")), "backgrounds": list(conf.get("backgrounds", {})),
            "mac": sys.platform == "darwin", "output": conf["output"]}


def preview(d):
    """Objects around a point. d: map (content of a map file), style (complete), bbox, wide (only what shows when zoomed out)."""
    conf = checked(ossau.config)
    w, s, e, n = (float(v) for v in d["bbox"])
    if not (0 < e - w < .4 and 0 < n - s < .25):
        raise Problem("The preview area is too large")
    # what is switched off is sent too, so that switching it on is immediate
    spec = {**d["map"], "family": 63400, "hide": [], "show": list(load_classes())}
    if d.get("wide"):
        looks = {k: v for part in ("areas", "lines", "points") for k, v in d["style"][part].items()}
        spec.update(cell=10, show=d["map"].get("show", []), hide=sorted({*d["map"].get("hide", []), *(k for k, v in looks.items() if v.get("from", 24) > 22)} - {"bg", "contour", "contour_index", "contour_ice", "contour_index_ice"}))
    job = {"settings": checked(ossau.settings, conf, spec, "preview", [w, s, e, n], d["style"]), "bbox": [w, s, e, n]}
    with tempfile.TemporaryDirectory() as t:
        job["out"] = os.path.join(t, "preview.json")
        with open(os.path.join(t, "job.json"), "w", encoding="utf-8") as f:
            json.dump(job, f)
        p = subprocess.run([sys.executable, "-B", os.path.join(HERE, "ossau.py"), "preview", os.path.join(t, "job.json")],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        if p.returncode:
            raise Problem((p.stdout.strip().splitlines() or ["The preview failed"])[-1])
        with open(job["out"], "rb") as f:
            return f.read()


def save_map(d):
    name, spec, path = d["name"], dict(d["map"]), path_of("maps", d["name"])
    if len(spec.get("bbox") or []) != 4 or not (spec["bbox"][0] < spec["bbox"][2] and spec["bbox"][1] < spec["bbox"][3]):
        if spec.get("bbox") or not spec.get("country"):
            raise Problem("Draw the area of the map first")
    if spec["style"] not in names("styles"):
        raise Problem(f"No such style: {spec['style']}")
    others = {load("maps", n)["family"] for n in names("maps") if n != name}
    if os.path.exists(path) and not d.get("replace"):
        raise Problem(f"{name} already exists")
    if os.path.exists(path):
        spec["family"] = load("maps", name)["family"]
    else:                                                           # two maps must not share a number
        spec["family"] = next(f for f in range(63430, 63900) if f not in others)
    order = ("title", "source", "data", "country", "area_name", "credit", "dem", "crs", "bbox", "family", "style", "hide", "show", "cell")
    write_json(path, {k: spec[k] for k in order if spec.get(k) not in (None, [], "")})
    return {"family": spec["family"]}


def save_style(d):
    name, base, path = d["name"], d["base"], path_of("styles", d["name"])
    if name in OURS:
        raise Problem(f"{name} comes with the program: choose another name")
    if os.path.exists(path):
        if not d.get("replace"):
            raise Problem(f"{name} already exists")
        base = load("styles", name).get("extends") or base          # a style cannot extend itself
    new = {k: v for k, v in d["style"].items() if k not in ("title", "about", "extends")}
    checked(Style, d["style"])
    write_json(path, {"title": d.get("title") or name, "about": "Made with the user interface", "extends": base,
                      **differences(new, checked(Style, base).data)})
    return {}


def show(d):
    """Shows a finished map in the Finder or opens it in GPXSee."""
    if sys.platform != "darwin":
        raise Problem("Only on a Mac")
    path = os.path.join(checked(ossau.config)["output"], os.path.basename(d["file"]))
    if not os.path.exists(path):
        raise Problem("This file is no longer there")
    p = subprocess.run(["open", "-a", "GPXSee", path] if d.get("app") == "gpxsee" else ["open", "-R", path], capture_output=True, text=True)
    if p.returncode:
        raise Problem(p.stderr.strip() or "Could not open it")
    return {}


def build(d):
    if not os.path.exists(path_of("maps", d["map"])):
        raise Problem(f"Save the map first: {d['map']}")
    BUILD.start("build", d["map"], *(["--jobs", str(int(d["jobs"]))] if d.get("jobs") else []), *(["--fetch"] if d.get("fetch") else []), *(["--web"] if d.get("web") else []))
    return {}


def plan(d):
    """The data of a map, saved or not. suggest: also the OpenStreetMap extracts of the area."""
    conf, spec = checked(ossau.config), d["map"]
    out, bbox = library.plan(conf, spec), spec.get("bbox")
    out.pop("todo")
    if bbox:
        out["crs"], out["france"] = library.metric_system(bbox), bool(library.in_france(bbox))
        if d.get("suggest") or not out["france"]:
            try:
                out["suggested"], out["credit"] = library.suggested(conf, bbox), library.CREDIT
            except library.Trouble as e:
                out["wrong"].append(str(e))
    return out


WANTED = os.path.join(tempfile.gettempdir(), f"ossau_{os.getpid()}.json")


def fetch(d):
    with open(WANTED, "w", encoding="utf-8") as f:
        json.dump(d["map"], f)
    BUILD.start("fetch", WANTED)
    return {}


def stop(_):
    BUILD.stop()
    return {}


ORDERS = {"preview": preview, "save-map": save_map, "save-style": save_style, "build": build, "plan": plan, "fetch": fetch, "stop": stop, "show": show}


def tile(z, x, y):
    f = os.path.join(checked(ossau.config).get("scan25_cache", ""), f"{z}.mbtiles")
    if not os.path.exists(f):
        return None
    db = sqlite3.connect(f"file:{f}?mode=ro&immutable=1", uri=True)
    try:
        r = db.execute("select tile_data from tiles where zoom_level=? and tile_column=? and tile_row=?", (z, x, y)).fetchone()
        return r and r[0]
    finally:
        db.close()


OPEN = urllib.request.build_opener(urllib.request.ProxyHandler({}))      # local servers are asked directly


def background(i, z, x, y):
    """Passes on a tile from one of our "backgrounds": the page could not read another server by itself.
    {-y} counts rows from the south, as MapProxy does under /tiles/."""
    url = list(checked(ossau.config).get("backgrounds", {}).values())[i]
    for k, v in {"{z}": z, "{x}": x, "{y}": y, "{-y}": 2 ** z - 1 - y}.items():
        url = url.replace(k, str(v))
    with OPEN.open(url, timeout=30) as r:
        return r.read(), r.headers.get("Content-Type", "")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def answer(self, body, kind="application/json", code=200, keep=False):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "max-age=86400" if keep else "no-store")
        self.end_headers()
        self.wfile.write(body)

    def part(self, path, kind):
        """A file, or the part of it that is asked for: PMTiles are read piece by piece."""
        size, m = os.path.getsize(path), re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range") or "")
        a, b = (int(m[1]), min(int(m[2] or size - 1), size - 1)) if m else (0, size - 1)
        if a > b:
            return self.answer(b"", "text/plain", 416)
        self.send_response(206 if m else 200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(b - a + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("ETag", f'"{size}-{int(os.path.getmtime(path))}"')
        if m:
            self.send_header("Content-Range", f"bytes {a}-{b}/{size}")
        self.end_headers()
        with open(path, "rb") as f:
            f.seek(a)
            left = b - a + 1
            while left:
                d = f.read(min(left, 1 << 20))
                if not d:
                    break
                self.wfile.write(d)
                left -= len(d)

    def ours(self):
        """Only pages asked from this computer, under its own name."""
        return re.fullmatch(r"(127\.0\.0\.1|localhost)(:\d+)?", self.headers.get("Host", ""))

    def do_GET(self):
        if not self.ours():
            return self.answer({"error": "Not allowed"}, code=403)
        p = self.path.split("?")[0]
        try:
            if p == "/api/state":
                return self.answer(state())
            if p.startswith("/api/style/"):
                name = p[11:]
                path_of("styles", name)
                return self.answer(checked(Style, name).data)
            m = re.fullmatch(r"/tiles/(\d+)/(\d+)/(\d+)", p)
            if m:
                data = tile(*(int(v) for v in m.groups()))
                return self.answer(data, "image/jpeg", keep=True) if data else self.answer(b"", "text/plain", 404)
            m = re.fullmatch(r"/back/(\d+)/(\d+)/(\d+)/(\d+)", p)
            if m:
                try:
                    data, kind = background(*(int(v) for v in m.groups()))
                except (OSError, IndexError, ValueError):
                    data, kind = b"", ""
                return self.answer(data, kind, keep=True) if kind.startswith("image/") else self.answer(b"", "text/plain", 404 if kind else 502)
            if p.startswith("/web/"):
                top = os.path.realpath(checked(ossau.config)["output"])
                f = os.path.realpath(os.path.join(top, urllib.parse.unquote(p[5:])))
                if os.path.isdir(f) and p.endswith("/"):
                    f = os.path.join(f, "index.html")
                if not f.startswith(top + os.sep) or not os.path.isfile(f) or f.endswith(".img"):
                    return self.answer(b"Not found", "text/plain", 404)
                return self.part(f, "text/javascript" if f.endswith((".js", ".mjs")) else mimetypes.guess_type(f)[0] or "application/octet-stream")
            f = os.path.realpath(os.path.join(HERE, "ui", "index.html" if p == "/" else p.lstrip("/")))
            if not f.startswith(os.path.realpath(os.path.join(HERE, "ui")) + os.sep) or not os.path.isfile(f):
                return self.answer(b"Not found", "text/plain", 404)
            with open(f, "rb") as g:
                body = g.read()
            if p == "/":
                body = body.replace(b"%TOKEN%", TOKEN.encode())
            kind = "text/javascript" if f.endswith((".js", ".mjs")) else mimetypes.guess_type(f)[0] or "application/octet-stream"
            self.answer(body, kind)
        except Problem as e:
            self.answer({"error": str(e)}, code=400)

    def do_POST(self):
        size = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(size) if size < 5e6 else b""
        if not self.ours() or self.headers.get("X-Token") != TOKEN:
            return self.answer({"error": "This page is out of date: reload it"}, code=403)
        try:
            work = ORDERS.get(self.path[5:]) if self.path.startswith("/api/") else None
            if not work:
                return self.answer({"error": "Unknown order"}, code=404)
            self.answer(work(json.loads(body)))
        except Problem as e:
            self.answer({"error": str(e)}, code=400)
        except Exception as e:                      # a fault of ours: details in the Terminal, a sentence in the page
            traceback.print_exc()
            self.answer({"error": f"Something went wrong ({type(e).__name__}: {e}). The details are in the Terminal"}, code=500)


def serve(port, browser):
    try:
        server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    except OSError:
        sys.exit(f"Port {port} is in use: perhaps the interface is already open. Else choose another one with --port")
    server.daemon_threads = True
    url = f"http://127.0.0.1:{port}"
    print(f"Interface: {url}\nLeave this window open. Ctrl-C closes the interface and stops a build in progress.", flush=True)
    if browser:
        threading.Timer(.5, webbrowser.open, (url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print()
    finally:
        BUILD.stop()
