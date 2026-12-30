"""Any country, from an OpenStreetMap extract (.osm.pbf, for instance from Geofabrik). See bdtopo.py for what a source offers.

The extract is sorted once into a GeoPackage kept beside it, NAME_sorted.gpkg, with the tags listed in KEPT.
Each tile then reads its part of it, and decides there which class each object belongs to.
"""
import json, os, shutil, tempfile
import geopandas as gpd, numpy as np, pandas as pd, pyogrio, shapely, shapely.ops
from shapely.geometry import Point
from shapely.ops import unary_union
from .common import REACH, built_up, in_towns, merged, overshadowed, parts, spread

CRS, AREA = None, "Europe"              # the metric system is given by the map file
USES = ("common",)
CREDIT = "OpenStreetMap contributors"

KEPT = {
    "areas": """name natural landuse leisure building amenity water waterway wetland man_made aeroway tourism historic place leaf_type religion
        boundary protect_class covered location layer intermittent ele shop office access parking shelter_type tower:type content sport""",
    "lines": """name ref highway railway aerialway waterway power barrier man_made natural aeroway tunnel bridge surface tracktype footway service
        junction sac_scale mtb:scale trail_visibility access foot bicycle motor_vehicle intermittent area cutting embankment width""",
    "points": """name natural place population ele tourism amenity man_made historic mountain_pass shelter_type religion tower:type content parking
        access summit:cross waterway hiking""",
}
KEPT = {k: v.split() for k, v in KEPT.items()}
# An object is kept when it has one of these keys
MAIN = {
    "areas": "natural landuse leisure building amenity waterway man_made aeroway tourism historic place".split(),
    "lines": "highway railway aerialway waterway power barrier man_made natural aeroway".split(),
    "points": "natural place tourism amenity man_made historic mountain_pass".split(),
}
ROUTES = {"iwn": "gr", "nwn": "gr", "rwn": "gr", "lwn": "loop"}         # walking networks: long-distance or local


# ---------------------------------------------------------------- once: sorting the extract

def sorted_file(pbf):
    return pbf.replace(".osm.pbf", "").replace(".pbf", "") + "_sorted.gpkg"


def signature(s):
    return [s["data"]["osm"]]


class Writer:
    """Writes layers of the GeoPackage by batches, to spare memory."""

    def __init__(self, path):
        self.path, self.rows, self.made = path, {}, set()

    def add(self, layer, wkb, values):
        rows = self.rows.setdefault(layer, [])
        rows.append((wkb, *values))
        if len(rows) >= 200000:
            self.flush(layer)

    def flush(self, layer):
        rows = self.rows.pop(layer, [])
        if not rows and layer in self.made:
            return
        columns = COLUMNS[layer]
        d = pd.DataFrame(rows, columns=["geometry", *columns]).astype({c: "object" for c in columns})
        g = gpd.GeoDataFrame(d[columns], geometry=shapely.from_wkb(np.array(d["geometry"].tolist(), dtype=object)), crs=4326)
        kind = {"areas": "MultiPolygon", "admin": "MultiPolygon", "points": "Point"}.get(layer, "LineString")
        pyogrio.write_dataframe(g, self.path, layer=layer, driver="GPKG", geometry_type=kind, append=layer in self.made)
        self.made.add(layer)


COLUMNS = {**KEPT, "admin": ["admin_level", "name", "iso"], "limits": ["admin_level"], "trails": ["kind", "ref"]}


def routes(pbf, osmium):
    """Walking routes: way -> set of (class, number). Stages take the number of the whole route when they have none."""
    rel = {}
    for r in osmium.FileProcessor(pbf, osmium.osm.RELATION).with_filter(osmium.filter.KeyFilter("route", "superroute")):
        t = r.tags
        if t.get("route") in ("hiking", "foot") or t.get("superroute") in ("hiking", "foot"):
            rel[r.id] = ({m.ref for m in r.members if m.type == "w"}, {m.ref for m in r.members if m.type == "r"},
                         ROUTES.get(t.get("network")), (t.get("ref") or "").split(";")[0].strip(), t.get("name") or "")
    child, want = {c for v in rel.values() for c in v[1]}, {}

    def walk(i, kind, ref, seen):
        if i in rel and i not in seen:
            ways, stages, k, r, _ = rel[i]
            kind, ref = k if k == "gr" or not kind else kind, r if k == "gr" and r else ref or r
            for w in ways:
                want.setdefault(w, set()).add((kind or "loop", ref))
            for c in stages:
                walk(c, kind, ref, seen | {i})
    for i, (_, _, k, r, name) in rel.items():
        if i not in child:
            walk(i, k, r or (name if len(name) <= 20 else ""), frozenset())
    return want


def prepare(s):
    pbf = s["data"]["osm"]
    path = sorted_file(pbf)
    stamp = json.dumps([COLUMNS, MAIN, os.path.getsize(pbf), int(os.path.getmtime(pbf))])
    if os.path.exists(path):
        try:
            if pyogrio.read_dataframe(path, layer="stamp", read_geometry=False).stamp[0] == stamp:
                return
        except Exception:
            pass
    import osmium
    print(f"Sorting {os.path.basename(pbf)}, once only", flush=True)
    want, limits = routes(pbf, osmium), {}
    for r in osmium.FileProcessor(pbf, osmium.osm.RELATION).with_filter(osmium.filter.TagFilter(("boundary", "administrative"))):
        level = r.tags.get("admin_level", "")
        if level.isdigit():
            for m in r.members:
                if m.type == "w":
                    limits[m.ref] = min(int(level), limits.get(m.ref, 99))
    tmp = os.path.join(tempfile.mkdtemp(), "x.gpkg")        # GeoPackage needs a folder where files can be deleted
    out, fab = Writer(tmp), osmium.geom.WKBFactory()
    keys = sorted({k for v in MAIN.values() for k in v} | {"boundary"})
    linear = set(MAIN["lines"])

    def keep(layer, x, geometry):
        t = x.tags
        try:
            out.add(layer, bytes.fromhex(geometry(x)), [t.get(k) for k in KEPT[layer]])
        except RuntimeError:                                # broken geometry
            pass
    n = 0
    for x in osmium.FileProcessor(pbf).with_locations().with_areas(osmium.filter.KeyFilter(*keys)).with_filter(osmium.filter.EmptyTagFilter()):
        n += 1
        t = x.tags
        if x.is_node():
            if any(k in t for k in MAIN["points"]):
                keep("points", x, fab.create_point)
        elif x.is_way():
            if x.id in want:
                try:
                    line = bytes.fromhex(fab.create_linestring(x))
                    for kind, ref in want[x.id]:
                        out.add("trails", line, [kind, ref])
                except RuntimeError:
                    pass
            if x.id in limits:
                try:
                    out.add("limits", bytes.fromhex(fab.create_linestring(x)), [limits[x.id]])
                except RuntimeError:
                    pass
            # closed ways are lines too for roads, walls, coasts...
            if any(k in t for k in linear) and not (x.is_closed() and t.get("area") == "yes"):
                if not x.is_closed() or "highway" in t or "railway" in t or "barrier" in t or t.get("natural") in ("coastline", "cliff") or "aerialway" in t:
                    keep("lines", x, fab.create_linestring)
        elif x.is_area():
            if t.get("boundary") == "administrative" and t.get("admin_level", "").isdigit():
                try:
                    out.add("admin", bytes.fromhex(fab.create_multipolygon(x)), [int(t["admin_level"]), t.get("name"), t.get("ISO3166-1") or t.get("ISO3166-1:alpha2")])
                except RuntimeError:
                    pass
            elif any(k in t for k in MAIN["areas"]) or t.get("boundary") in ("protected_area", "national_park"):
                if not ("highway" in t and t.get("area") != "yes") and t.get("natural") not in ("coastline", "cliff"):
                    keep("areas", x, fab.create_multipolygon)
    for layer in COLUMNS:
        out.flush(layer)
    pyogrio.write_dataframe(pd.DataFrame({"stamp": [stamp]}), tmp, layer="stamp", driver="GPKG", append=True)
    shutil.copyfile(tmp, path + ".part")
    os.replace(path + ".part", path)
    shutil.rmtree(os.path.dirname(tmp), ignore_errors=True)
    print(f"{path}: {os.path.getsize(path) / 1e6:.0f} MB", flush=True)


def coverage(s):
    """The country if the map file names one ("country": "AD"), else the outline of the extract, else all municipalities, else
    everything."""
    path = sorted_file(s["data"]["osm"])
    admin = pyogrio.read_dataframe(path, layer="admin")
    if s.get("country"):
        land = admin[admin.iso == s["country"]]
        if not len(land):
            raise SystemExit(f"No country {s['country']} in {os.path.basename(path)}")
        return land.geometry
    outline = s["data"]["osm"].replace(".osm.pbf", ".outline.json")          # comes with an extract downloaded by library.py
    if outline.endswith(".outline.json") and os.path.exists(outline):
        with open(outline, encoding="utf-8") as f:
            return gpd.GeoSeries([shapely.make_valid(shapely.geometry.shape(json.load(f)))], crs=4326)
    land = admin[admin.admin_level.astype(int) == 8].geometry
    if len(land):
        return land
    return gpd.GeoSeries([shapely.box(*pyogrio.read_info(path, layer="lines", force_total_bounds=True)["total_bounds"])], crs=4326)


# ---------------------------------------------------------------- each tile: from tags to classes

def number(v):
    """First number of a text such as "2 408 m"."""
    try:
        return float(str(v).lower().replace("m", "").replace(",", ".").replace(" ", "").split(";")[0])
    except ValueError:
        return np.nan


def sea(coast, frame):
    """The pieces cut in the frame by the coastline that have the coast on their left: OpenStreetMap draws it with the sea on the right."""
    if not coast.intersects(frame).any():
        return None
    # cut with whole lines: once clipped, their ends miss the frame by a hair and nothing closes
    pieces = [p for p in shapely.ops.polygonize(unary_union([*coast.values, frame.exterior])) if p.representative_point().within(frame)]
    tree, votes = shapely.STRtree(pieces), np.zeros(len(pieces))
    for g in coast.values:
        c = shapely.get_coordinates(g)
        for a, b in zip(c[:-1], c[1:]):
            d, size = b - a, float(np.hypot(*(b - a)))
            if size > .5:
                mid, right = (a + b) / 2, np.array([d[1], -d[0]]) / size * .2
                for side, vote in ((right, size), (-right, -size)):
                    votes[tree.query(Point(mid + side), predicate="within")] += vote
    wet = [p for p, v in zip(pieces, votes) if v > 0]
    return unary_union(wet) if wet else None


class Source:
    def __init__(self, s, frame):
        self.path, self.frame, self.crs, self.sea = sorted_file(s["data"]["osm"]), frame, s["crs"], False
        self.box = gpd.GeoSeries([frame], crs=self.crs).to_crs(4326).total_bounds
        self.areas, self.lines, self.points = (self.read(x) for x in ("areas", "lines", "points"))
        a = self.areas
        a["geometry"] = a.geometry.buffer(0)
        a["size"] = a.geometry.area
        for d in (a, self.lines):
            below = d.get("tunnel", d.get("location", pd.Series(index=d.index, dtype=object)))
            d["below"] = below.notna() & ~below.isin(["no", "building_passage", "overground", "surface", "roof", "outdoor", "covered"])
        ground = lambda *v: self.pick(a, landuse=v).geometry
        self.built = unary_union(list(ground("residential", "commercial", "retail", "industrial").values))

    def read(self, layer, box=None):
        d = pyogrio.read_dataframe(self.path, layer=layer, bbox=tuple(self.box if box is None else box))
        d = d[~(d.geometry.isna() | d.geometry.is_empty)].to_crs(self.crs)
        if "name" in d:
            d["name"] = d["name"].str.split(r"\s*;\s*|\s+/\s+", regex=True).str[0].str.replace(r"^\w", lambda m: m[0].upper(), regex=True)
        return d

    @staticmethod
    def pick(d, **tags):
        """Rows having one of the values for one of the keys; True means any value but "no"."""
        m = np.zeros(len(d), bool)
        for k, v in tags.items():
            c = d[k.replace("__", ":")]
            m |= ((c.notna() & (c != "no")) if v is True else c.isin([v] if isinstance(v, str) else v)).values
        return d[m]

    # ---------- under everything else

    def ground(self, o):
        a, l, pick = self.areas, self.lines, self.pick
        wood = pick(a, natural="wood", landuse="forest")
        leaf = wood.leaf_type
        o.add("conifer", wood[leaf == "needleleaved"].geometry)
        o.add("mixed", wood[leaf == "mixed"].geometry)
        o.add("wood", wood[~leaf.isin(["needleleaved", "mixed"])].geometry)
        o.add("heath", pick(a, natural=("scrub", "heath")).geometry)
        o.add("orchard", pick(a, landuse="orchard").geometry)
        o.add("vine", pick(a, landuse="vineyard").geometry)
        o.add("hedge", pick(l, barrier="hedge", natural="tree_row").geometry.buffer(3))
        graves, sport = pick(a, landuse="cemetery", amenity="grave_yard"), pick(a, leisure=("pitch", "track"))
        for k, d in (("cemetery", graves), ("sport", sport)):
            o.add(k, d.geometry)
            o.add("outline", d.boundary)
        o.add("pool", pick(a, leisure="swimming_pool").geometry)
        o.add("runway", pick(a, aeroway=("runway", "taxiway", "apron")).geometry)
        o.add("runway", pick(l, aeroway="runway").geometry.buffer(20))
        o.add("scree", pick(a, natural=("scree", "shingle")).geometry)
        o.add("rock", pick(a, natural="bare_rock").geometry)
        o.ice = pick(a, natural="glacier").geometry.values
        o.add("glacier", o.ice)
        # ---- water
        water = pick(a, natural="water", waterway=("riverbank", "dock"), landuse=("reservoir", "basin"))
        water = water[~water.below & (water.covered != "yes")]
        self.water = unary_union(list(water.geometry.values))
        o.add("water", water.geometry)
        o.add("shore", [self.water.boundary])
        o.add("marsh", pick(a, natural="wetland").geometry)
        wet = sea(pick(l, natural="coastline").geometry, self.frame)
        self.sea = bool(wet)
        o.add("sea", [wet] if wet else [])
        o.add("sand", pick(a, natural=("beach", "sand", "shoal")).geometry)
        o.add("sand", a[(a.natural == "wetland") & (a.wetland == "tidalflat")].geometry)
        o.add("reef", pick(a, natural="reef").geometry)
        run = pick(l, waterway=("river", "stream", "canal", "ditch", "drain", "tidal_channel"))
        run = run[~run.below]
        run = run.assign(geometry=run.geometry.difference(self.water))
        run = run[~run.geometry.is_empty]
        dry, big = run.intermittent == "yes", run.waterway.isin(["river", "canal"])
        o.add("stream_dry", run[dry].geometry)
        o.add("river", run[~dry & big].geometry)
        o.add("stream", run[~dry & ~big].geometry)

    def objects(self, o, terrain):
        self.constructions(o)
        roads = self.networks(o)
        self.symbols(o)
        self.limits_and_names(o, terrain)
        self.spot_heights(o, roads, terrain)

    def constructions(self, o):
        """Banks, cliffs, buildings, walls, power lines, ski lifts."""
        a, l, pick = self.areas, self.lines, self.pick
        o.add("bank", pick(l, man_made="embankment").geometry)          # as in BD TOPO, the high side is on the left
        o.add("levee", pick(l, man_made="dyke").geometry)
        o.add("cliff", pick(l, natural="cliff").geometry.buffer(-8, single_sided=True))
        # ---- buildings: industry and farms, services open to the public, homes
        b = pick(a, building=True)
        b = b[~b.below]
        kind, size, spot = b.building, b["size"], gpd.GeoDataFrame(geometry=b.geometry.representative_point(), crs=b.crs)
        within = lambda d: b.index.isin(gpd.sjoin(spot, d[["geometry"]], predicate="within").index)
        glass = kind == "greenhouse"
        public = kind.isin("""commercial retail supermarket school university college kindergarten hospital public civic government train_station
                           transportation sports_hall sports_centre stadium grandstand museum hotel office fire_station""".split())
        public |= b.amenity.isin("school university college hospital townhall theatre library community_centre".split())
        public |= (size > 80) & within(pick(a, amenity=("school", "university", "college", "hospital")))
        public |= (size > 300) & within(pick(a, landuse=("retail", "commercial"), tourism="museum"))
        grey = kind.isin("industrial warehouse manufacture barn farm_auxiliary cowshed stable sty hangar silo storage_tank digester".split())
        grey |= (size > 100) & within(pick(a, landuse=("industrial", "farmyard", "quarry", "port", "railway")))
        public &= ~glass
        grey &= ~public & ~glass
        home = ~grey & ~glass & ~public
        self.buildings, self.urban = spot, built_up(b[~glass].geometry, self.frame)
        o.add("urban", parts(self.urban))
        o.add("greenhouse", b[glass].geometry)
        o.add("bld_grey", b[grey].geometry)
        o.add("bld_public", b[public].geometry)
        if o.shows("bld"):                      # touching houses are merged: fewer outlines to draw on the watch
            o.add("bld", parts(unary_union(list(b[home].geometry.values))))
        o.add("bld_edge", b[~home & (size > 150)].boundary)
        o.add("deck", pick(a, man_made=("bridge", "pier")).geometry)
        o.add("wall", pick(l, barrier=("retaining_wall", "city_wall"), waterway="dam", man_made=("pier", "breakwater", "groyne")).geometry)
        o.add("lift", l[l.aerialway.notna() & ~l.aerialway.isin(["zip_line", "pylon", "station"])].geometry)
        o.add("lift", pick(l, railway="funicular").geometry)
        o.add("power", pick(l, power="line").geometry)

    def networks(self, o):
        """Railways, roads, paths, walking routes. Returns roads and paths."""
        l = self.lines[~self.lines.below]
        pick = self.pick
        rail = pick(l, railway=("rail", "narrow_gauge", "light_rail"))
        o.add("rail", rail[~rail.service.isin(["yard", "siding", "spur"])].geometry)
        o.add("tram", pick(l, railway="tram").geometry)
        # ---- roads and paths
        r = l[l.highway.notna() & (l.area != "yes")]
        r = r[~r.service.isin(["driveway", "parking_aisle", "drive-through"]) & ~r.footway.isin(["sidewalk", "crossing", "link", "traffic_island"])]
        h, base = r.highway, r.highway.str.replace("_link", "")
        hard = r.surface.isin(["asphalt", "paved", "concrete", "paving_stones", "sett", "chipseal", "concrete:plates"])
        kinds = {"motorway": h == "motorway", "ramp": h.isin(["motorway_link", "trunk_link", "primary_link"]),
                 "road1": base.isin(["trunk", "primary"]), "road2": base == "secondary", "road3": base == "tertiary",
                 "gravel": h.isin(["unclassified", "residential", "service", "road"]) & r.surface.isin(["gravel", "unpaved", "compacted", "fine_gravel", "ground", "dirt"]),
                 "road4": h.isin(["unclassified", "residential", "living_street", "service", "road", "pedestrian", "busway"]) | ((h == "track") & hard),
                 "gravel2": (h == "track") & r.tracktype.isin(["grade1", "grade2"]), "track": h == "track",
                 "path": h.isin(["path", "footway", "bridleway", "cycleway", "via_ferrata"]), "steps": h == "steps"}
        town = in_towns(r.geometry, self.urban) & kinds["road4"] & (h != "unclassified")
        kinds = {x: y for k, m in kinds.items() for x, y in (([("street", town)] if k == "road4" else []) + [(k, m)])}
        num = r.ref.fillna("").str.split(";").str[0].str.replace(" ", "")
        left = np.ones(len(r), bool)
        for k, m in kinds.items():
            m = m.values & left
            left &= ~m
            k, numbered = k.rstrip("2") if k == "gravel2" else k, k in ("motorway", "road1", "road2", "road3", "road4", "street")
            for n, g in r[m].groupby(num[m] if numbered else np.zeros(m.sum())):
                o.add(k, [merged(g.geometry)], [n if numbered else None])
        # ---- walking routes, in magenta
        t = self.read("trails")
        long = t[t.kind == "gr"]
        for ref, part in long.groupby(long.ref.fillna("").str.replace(r"^HRP.*", "HRP", regex=True)):
            g = merged(part.geometry)
            o.add("gr", [g], [ref])
            on = g.intersection(self.frame)
            for i in range(1, int(on.length // 5000) + 1 if ref else 0):
                o.add("trail_name", [on.interpolate(i * 5000 - 2500)], [ref])
        loop = t[t.kind != "gr"]
        if len(loop):
            o.add("loop", [merged(loop.geometry).difference(unary_union(list(long.geometry.values)))])
        return r[~left]

    def symbols(self, o):
        a, p, pick = self.areas, self.points, self.pick
        every = pd.concat([p, a.assign(geometry=a.geometry.representative_point())])         # points, and one point for each area
        every = every[every.geometry.within(self.frame)]
        pray = pick(every, amenity="place_of_worship")
        o.add("church", pray[pray.religion.fillna("christian") == "christian"].geometry)
        o.add("cross", pick(every, historic="wayside_cross", man_made="cross").geometry)
        tower = every[(every.man_made == "tower") & (every["tower:type"] == "communication")]
        o.add("mast", [*pick(every, man_made=("mast", "communications_tower")).geometry, *tower.geometry])
        tank = every[(every.man_made == "storage_tank") & (every.content == "water")]
        o.add("water_tower", [*pick(every, man_made=("water_tower", "reservoir_covered")).geometry, *tank.geometry])
        o.add("spring", pick(every, natural="spring").geometry)
        o.add("hospital", pick(every, amenity="hospital").geometry)
        # car parks away from towns: where walks start
        park = pick(every, amenity="parking")
        park = park[~park.access.isin(["private", "customers", "permit", "no"]) & ~park.geometry.within(self.built)]
        if len(park):
            tree = shapely.STRtree(self.buildings.geometry.values)
            near = np.array([len(tree.query(g.buffer(150), predicate="intersects")) for g in park.geometry], dtype=int)
            pts = spread([(g.x, g.y) for g in park[near < 6].geometry], 200)
            o.add("parking", [Point(x, y) for x, y in pts])
        at = lambda d: (d.geometry, d.name)
        o.add("castle", *at(self.once(pick(every, historic=("castle", "fort", "tower")))))
        o.add("hut", *at(self.once(pick(every, tourism="alpine_hut"))))
        free = pick(every, tourism="wilderness_hut", shelter_type=("basic_hut", "lean_to", "weather_shelter"))
        o.add("shelter", *at(self.once(free)))
        o.add("leisure", *at(self.once(pick(every, tourism="camp_site", leisure="golf_course"))))
        self.every = every

    @staticmethod
    def once(d):
        """One object for each name: places are often drawn both as a point and as an area."""
        d = pd.concat([d[d["name"].isna()], d[d["name"].notna()].drop_duplicates("name")])
        return Named(d)

    def limits_and_names(self, o, terrain):
        a, p, pick, every = self.areas, self.points, self.pick, self.every
        adm = self.read("limits")
        adm = adm[adm.admin_level.astype(int) <= 8]
        if len(adm):
            o.add("limit", [merged(adm.geometry)])
        o.add("reserve", a[(a.leisure == "nature_reserve") | (a.boundary == "national_park") | a.protect_class.isin(["1", "1a", "1b", "2"])].boundary)
        # ---- places
        t = p[p["place"].isin("city town village suburb borough hamlet quarter neighbourhood isolated_dwelling farm locality".split()) & p["name"].notna()]
        people = t.population.map(number)
        city, town = (t.place == "city") | (people > 40000), (t.place == "town") | (people > 3000)
        # the towns around this tile too, to know which one is the largest
        near = self.read("points", gpd.GeoSeries([self.frame.buffer(REACH + 100)], crs=self.crs).to_crs(4326).total_bounds)
        near = near[near["place"].isin(["city", "town", "village"]) & near["name"].notna()]
        size = near["place"].map({"city": 2e8, "town": 1e8, "village": 0}) + near.population.map(number).fillna(0)
        small = {(round(g.x), round(g.y)) for g in near.geometry[overshadowed(near.geometry, size)]}
        small = np.array([(round(g.x), round(g.y)) in small for g in t.geometry], bool)
        kinds = {"city": city, "satellite": (town | (t.place == "village")) & small, "town": town, "commune": t.place == "village", "village": t.place.isin(["suburb", "borough"]),
                 "place": t.place.isin(["hamlet", "quarter", "neighbourhood"]), "hamlet": t.place.isin(["isolated_dwelling", "farm", "locality"])}
        left = np.ones(len(t), bool)
        for k, m in kinds.items():
            m = m.values & left
            left &= ~m
            o.add(k, t[m].geometry, t[m]["name"])
        isle = pick(every, place=("island", "islet"))
        o.add("relief", isle.geometry, isle["name"])
        # ---- summits and passes, with their height: the one of OpenStreetMap, else read in the DEM
        def high(d, reach):
            return [n if n[-2:].isdigit() else n + (f" {round(e)}" if np.isfinite(e) else terrain.height(g, reach))
                    for n, e, g in zip(d["name"], d.ele.map(number), d.geometry)]
        top, col = pick(p, natural=("peak", "volcano")), pick(p, natural="saddle", mountain_pass="yes")
        for k, d, reach in (("peak", top, 40), ("pass", col, 2 * terrain.cell)):
            d = d[d["name"].notna()].drop_duplicates("name")
            o.add(k, d.geometry, high(d, reach))
        vale = pd.concat([pick(p, natural=("valley", "gorge", "cirque")), pick(self.lines, natural=("valley", "gorge"))])
        vale = vale[vale["name"].notna()].drop_duplicates("name")
        o.add("valley", [g if g.geom_type == "Point" else g.interpolate(.5, normalized=True) for g in vale.geometry], vale["name"])
        # ---- water
        run = pick(self.lines, waterway=("river", "stream", "canal"))
        run = run[run["name"].notna()]
        for (name, big), d in run.groupby([run["name"], run.waterway != "stream"]):
            g = merged(d.geometry).intersection(self.frame)
            n = max(1, int(g.length // 3000))
            for i in range(n if g.length > 300 else 0):
                o.add("water_name" if big else "stream_name", [g.interpolate((i + .5) / n, normalized=True)], [name])
        lake = pick(a, natural="water", landuse="reservoir", waterway="riverbank")
        lake = lake[lake["name"].notna() & ~lake.water.isin(["river", "fountain", "basin"]) & (lake["size"] > 1500)]
        o.add("water_name", lake.geometry.representative_point(), lake["name"])
        ice = a[(a.natural == "glacier") & a["name"].notna()]
        o.add("water_name", ice.geometry.representative_point(), ice["name"])

    def spot_heights(self, o, r, terrain):
        """Junctions of rural roads and paths, with the height read in the DEM."""
        c, w = shapely.get_coordinates(r.geometry.values, return_index=True)
        if not len(c):
            return
        inner = np.ones(len(c), int) * 2                        # a way that goes through counts for two branches, one that ends for one
        edge = np.r_[True, w[1:] != w[:-1]]
        inner[edge | np.r_[edge[1:], True]] = 1
        xy, at = np.unique(np.round(c, 1), axis=0, return_inverse=True)
        branches = np.bincount(at.ravel(), inner)
        many = branches >= 3
        pts = [(x, y) for n, x, y in sorted((-n, x, y) for n, (x, y) in zip(branches[many], xy[many]))]
        pts = [q for q in pts if self.frame.contains(Point(q))]
        shapely.prepare(self.built)
        pts = spread([q for q in pts if not self.built.contains(Point(q))], 650)
        heights = [terrain.height(Point(q), 0) for q in pts]
        o.add("height", [Point(q) for q, h in zip(pts, heights) if h], [h.strip() for h in heights if h])


class Named:
    """Geometry and names of a table: a column called "name" cannot be read as an attribute in pandas."""

    def __init__(self, d):
        self.geometry, self.name = d.geometry, d["name"]
