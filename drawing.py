"""The list of objects to draw on one tile."""
import json
from xml.sax.saxutils import quoteattr
import numpy as np, shapely
from pyproj import Transformer


class Drawing:
    """Collects the objects of one tile and writes them as OSM XML for mkgmap.

    Each object carries k=<class of classes.json> and maybe a name. The rest of the program knows nothing of OSM tags or symbols."""

    def __init__(self, clip, crs, classes, hidden=(), smallest=None):
        self.classes, self.hidden, self.smallest = classes, set(hidden), smallest or {}
        self.clip, self.ids, self.nodes, self.ways, self.rels, self.n, self.count = clip, {}, [], [], [], 0, {}
        self.tr = Transformer.from_crs(crs, 4326, always_xy=True)

        self.ice = []                               # shapes of the glaciers, set by the source

    def new(self):
        self.n += 1
        return self.n

    def tags(self, k, name):
        self.count[k] = self.count.get(k, 0) + 1
        return f"<tag k='k' v='{k}'/>" + (f"<tag k='name' v={quoteattr(name)}/>" if name else "")

    def refs(self, coords, tags=None):
        lon, lat = self.tr.transform(coords[:, 0], coords[:, 1])
        out = []
        for a, b in zip(np.round(lon, 7), np.round(lat, 7)):
            i = self.ids.get((a, b)) if tags is None else None
            if i is None:
                i = self.new()
                if tags is None:
                    self.ids[a, b] = i
                self.nodes.append(f"<node id='{i}' version='1' lat='{b:.7f}' lon='{a:.7f}'>{tags}</node>" if tags
                                  else f"<node id='{i}' version='1' lat='{b:.7f}' lon='{a:.7f}'/>")
            if not out or out[-1] != i:
                out.append(i)
        return out

    def way(self, coords, tags):
        r = self.refs(np.asarray(coords)[:, :2])
        if len(r) < 2:
            return None
        i = self.new()
        self.ways.append(f"<way id='{i}' version='1'>" + "".join(f"<nd ref='{x}'/>" for x in r) + tags + "</way>")
        return i

    def shows(self, k):
        """False when the map leaves this class out: saves preparing it for nothing."""
        return k not in self.hidden

    def add(self, k, geoms, names=None, far=False):
        """Adds objects of class k: geometries in the metric system of the source, and their names.

        far: the simpler shapes drawn instead when zoomed out, for the classes whose style has a "far"."""
        if k not in self.classes:
            raise KeyError(f"{k} is not in classes.json")
        if not self.shows(k):
            return
        names, tag = names if names is not None else [None] * len(geoms), k + "_far" * far
        for g, name in zip(geoms, names):
            name = name if isinstance(name, str) and name else None
            if g is None or g.is_empty:
                continue
            if k in self.smallest and g.area < self.smallest[k]:
                continue
            g = shapely.force_2d(g)
            if g.geom_type in ("Point", "MultiPoint"):
                p = g.centroid
                if self.clip.contains(p):
                    self.refs(np.array([[p.x, p.y]]), self.tags(tag, name))
                continue
            if not self.clip.contains(g):
                g = g.buffer(0) if "Polygon" in g.geom_type else g
                g = g.intersection(self.clip)
            for part in getattr(g, "geoms", [g]):
                if part.geom_type == "LineString" and part.length > 0:
                    self.way(part.coords, self.tags(tag, name))
                elif part.geom_type == "Polygon" and part.area > 1:
                    if not part.interiors:
                        self.way(part.exterior.coords, self.tags(tag, name))
                        continue
                    m = [(self.way(part.exterior.coords, ""), "outer")] + [(self.way(r.coords, ""), "inner") for r in part.interiors]
                    self.rels.append(f"<relation id='{self.new()}' version='1'>" + "".join(
                        f"<member type='way' ref='{i}' role='{role}'/>" for i, role in m if i)
                        + "<tag k='type' v='multipolygon'/>" + self.tags(tag, name) + "</relation>")

    def save(self, path, bbox):
        with open(path, "w", encoding="utf-8") as f:
            w, s, e, n = bbox
            f.write("<?xml version='1.0' encoding='UTF-8'?>\n<osm version='0.6'>\n"
                    f"<bounds minlon='{w:.9f}' minlat='{s:.9f}' maxlon='{e:.9f}' maxlat='{n:.9f}'/>\n")
            for part in (self.nodes, self.ways, self.rels):
                f.write("\n".join(part) + "\n")
            f.write("</osm>\n")


class Sketch(Drawing):
    """The same objects as GeoJSON, for the preview of the user interface: k = class, n = name, a = area in square metres."""

    def __init__(self, *args):
        super().__init__(*args)
        self.features = []

    def add(self, k, geoms, names=None, far=False):
        if k not in self.classes:
            raise KeyError(f"{k} is not in classes.json")
        names = names if names is not None else [None] * len(geoms)
        found = [(shapely.force_2d(g), n) for g, n in zip(geoms, names) if g is not None and not g.is_empty]
        if not found or not self.shows(k):
            return
        shapes = np.array([g for g, _ in found], dtype=object)
        area = shapely.area(shapes)
        polygon = np.isin(shapely.get_type_id(shapes), (3, 6))
        cut = np.where(polygon, shapely.buffer(shapes, 0), shapes)
        cut = shapely.intersection(cut, self.clip)
        cut = shapely.transform(shapely.simplify(cut, .4), lambda c: np.round(np.column_stack(self.tr.transform(c[:, 0], c[:, 1])), 6))
        for g, a, (_, n) in zip(cut, area, found):
            if not g.is_empty:
                p = f'"k":"{k}{"_far" * far}"' + (f',"n":{json.dumps(n)}' if isinstance(n, str) and n else "") + (f',"a":{a:.0f}' if a else "")
                self.features.append(f'{{"type":"Feature","properties":{{{p}}},"geometry":{shapely.to_geojson(g)}}}')

    def write(self, path):
        with open(path, "w", encoding="utf-8") as f:
            f.write('{"type":"FeatureCollection","features":[' + ",\n".join(self.features) + "]}")
