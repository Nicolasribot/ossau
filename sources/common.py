"""Tools shared by the sources."""
import numpy as np, rasterio.features, rasterio.transform, shapely, shapely.geometry
from scipy.ndimage import gaussian_filter
from shapely.ops import unary_union


def merged(geoms):
    """Joins short sections into long lines: smoother drawing, better labels."""
    return shapely.line_merge(unary_union(list(shapely.force_2d(geoms.values))))


def built_up(buildings, frame, cell=10):
    """Where buildings are dense, drawn instead of them when zoomed out: at least 3 ha."""
    if not len(buildings):
        return shapely.MultiPolygon()
    x0, y0, x1, y1 = frame.bounds
    size, t = (int((y1 - y0) / cell) + 1, int((x1 - x0) / cell) + 1), rasterio.transform.from_origin(x0, y1, cell, cell)
    # buildings are known in the frame only: weighing by the known part keeps the areas of two tiles joined
    known = rasterio.features.rasterize([frame], size, transform=t, dtype="float32")
    full = rasterio.features.rasterize(buildings, size, transform=t, dtype="float32") * known
    dense = gaussian_filter(full, 30 / cell) / np.maximum(gaussian_filter(known, 30 / cell), .05) > .07
    out = []
    for g, _ in rasterio.features.shapes(dense.astype("uint8"), mask=dense, transform=t):
        g = shapely.geometry.shape(g)
        g = shapely.Polygon(g.exterior, [r for r in g.interiors if shapely.Polygon(r).area > 15000]).buffer(cell).buffer(-cell).simplify(cell)
        if g.area > 30000:
            out.append(g)
    return unary_union(out) if out else shapely.MultiPolygon()


def in_towns(lines, urban):
    """Which lines have their middle in a built-up area or just beside it."""
    if not len(lines) or urban.is_empty:
        return np.zeros(len(lines), bool)
    urban = urban.buffer(120)
    shapely.prepare(urban)
    return shapely.contains(urban, shapely.line_interpolate_point(shapely.force_2d(lines.values), .5, normalized=True))


def parts(g):
    """The simple geometries of a collection."""
    return [p for p in getattr(g, "geoms", [g]) if not p.is_empty]


def capital(t):
    """First letter in capitals, first of two names."""
    return t[:1].upper() + t[1:].split(" ou ")[0] if isinstance(t, str) else None


def spread(points, gap):
    """Keeps points at least gap metres apart, in the order given."""
    seen, out = {}, []
    for p in points:
        c = (int(p[0] // gap), int(p[1] // gap))
        if all((p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2 >= gap * gap
               for i in (-1, 0, 1) for j in (-1, 0, 1) for q in seen.get((c[0] + i, c[1] + j), [])):
            seen.setdefault(c, []).append(p)
            out.append(p)
    return out


REACH = 5000        # metres


def overshadowed(points, sizes):
    """Which towns have a larger one nearby: their names would hide it when zoomed out, as a watch does not know which one matters."""
    x, y = np.array([p.x for p in points]), np.array([p.y for p in points])
    # the position settles equal sizes, so that two tiles always agree
    rank = np.empty(len(x), int)
    rank[np.lexsort((y, x, np.asarray(sizes, float)))] = np.arange(len(x))
    return np.array([((x - a) ** 2 + (y - b) ** 2 < REACH ** 2)[rank > r].any() for a, b, r in zip(x, y, rank)], bool)
