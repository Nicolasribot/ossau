"""Heights: contours, cliffs, height of a point."""
import os
import contourpy, numpy as np, rasterio, rasterio.features, rasterio.vrt, rasterio.warp, shapely, shapely.geometry
from scipy.ndimage import gaussian_filter


def read_dem(paths, frame, cell, crs):
    """Heights around the frame, averaged to square cells; unknown heights are NaN. Sheets complete each other."""
    out = None
    for path in paths:
        a, x0, y1 = read_sheet(path, frame, cell, crs)
        out = a if out is None else np.where(np.isfinite(out), out, a)
    return out, x0, y1


def read_sheet(path, frame, cell, crs):
    x0, y0, x1, y1 = (v + d for v, d in zip(frame.bounds, (-200, -200, 200, 200)))
    w, h = int((x1 - x0) / cell), int((y1 - y0) / cell)
    with rasterio.open(path) as d:
        w0, s0, e0, n0 = rasterio.warp.transform_bounds(crs, d.crs, x0, y0, x1, y1)
        if w0 > d.bounds.right or e0 < d.bounds.left or s0 > d.bounds.top or n0 < d.bounds.bottom:
            return np.full((h, w), np.nan, "float32"), x0, y1
        if d.crs != rasterio.crs.CRS.from_user_input(crs):
            # another projection: averaged when the DEM is finer than our cells, interpolated when it is coarser
            size = abs(d.transform.e) * (111000 if d.crs.is_geographic else 1)
            how = rasterio.enums.Resampling.average if size < cell * .7 else rasterio.enums.Resampling.cubic
            with rasterio.vrt.WarpedVRT(d, crs=crs, transform=rasterio.transform.from_origin(x0, y1, cell, cell), width=w, height=h,
                                        resampling=how, nodata=d.nodata if d.nodata is not None else -99999) as v:
                a = v.read(1, masked=True)
            return known(a), x0, y1
        win = rasterio.windows.from_bounds(x0, y1 - h * cell, x0 + w * cell, y1, d.transform)
        a = d.read(1, window=win, out_shape=(h, w), resampling=rasterio.enums.Resampling.average, boundless=True,
                   fill_value=d.nodata, masked=True)
    return known(a), x0, y1


def known(a):
    """Unknown heights become NaN, also the "no data" values that slip through at the edge of the DEM."""
    a = a.astype("float32").filled(np.nan)
    a[(a < -500) | (a > 9000)] = np.nan
    return a


def smooth(a, sigma):
    """Gaussian smoothing that ignores unknown cells."""
    ok = np.isfinite(a)
    if ok.all():
        return gaussian_filter(a, sigma)
    weight = gaussian_filter(ok.astype("float32"), sigma)
    return np.where(ok, gaussian_filter(np.where(ok, a, 0), sigma) / np.maximum(weight, 1e-6), np.nan)


def contours(dem, cell, step, index, tidy=.4, least=120):
    """Contour lines, from a lightly smoothed DEM so that they look drawn and not jagged."""
    a, x0, y1 = dem
    a, out, size = smooth(a, 10 / cell), {}, 400
    # block by block, so that each block is scanned only for its own heights; ends meet exactly on block edges
    for r in range(0, a.shape[0] - 1, size):
        for c in range(0, a.shape[1] - 1, size):
            z = a[r:r + size + 1, c:c + size + 1]
            if not np.isfinite(z).any() or min(z.shape) < 2:
                continue
            x, y = x0 + cell * (c + np.arange(z.shape[1]) + .5), y1 - cell * (r + np.arange(z.shape[0]) + .5)
            gen = contourpy.contour_generator(x, y, np.ma.masked_invalid(z.astype("float64")))
            for h in range(int(np.ceil(np.nanmin(z) / step)) * step, int(np.nanmax(z)) + 1, step):
                out.setdefault(h, []).extend(np.round(q, 2) for q in gen.lines(h) if len(q) > 1)
    res = {"contour": [], "contour_index": []}
    for h, parts in out.items():
        if not parts:
            continue
        g = shapely.line_merge(shapely.multilinestrings(shapely.linestrings(
            np.concatenate(parts), indices=np.repeat(np.arange(len(parts)), [len(q) for q in parts]))))
        res["contour_index" if h % index == 0 else "contour"] += [
            (p.simplify(tidy), str(h)) for p in getattr(g, "geoms", [g]) if p.length >= least]
    return res


def by_ice(lines, ice):
    """Cuts contours at the edge of the glaciers: those on the ground, and those on the ice. lines: (shape, height)."""
    if ice is None or not lines:
        return lines, []
    ground, cold, shapes = [], [], np.array([g for g, _ in lines], dtype=object)
    shapely.prepare(ice)
    touch, inside = shapely.intersects(shapes, ice), shapely.covers(ice, shapes)
    flat = lambda g: [p for p in getattr(g, "geoms", [g]) if p.geom_type == "LineString" and p.length > 0]
    for (g, z), t, i in zip(lines, touch, inside):
        if i or not t:
            (cold if i else ground).append((g, z))
            continue
        for out, part in ((ground, g.difference(ice)), (cold, g.intersection(ice))):
            part = shapely.line_merge(part) if part.geom_type == "MultiLineString" else part
            out += [(p, z) for p in flat(part)]
    return ground, cold


def cliffs(dem, cell, degrees):
    """Areas steeper than the given angle, as rounded polygons."""
    a, x0, y1 = dem
    dy, dx = np.gradient(a, cell)
    steep = smooth(np.degrees(np.arctan(np.hypot(dx, dy))), 4 / cell) > degrees
    t = rasterio.transform.from_origin(x0, y1, cell, cell)
    out = []
    for g, _ in rasterio.features.shapes(steep.astype("uint8"), mask=steep, transform=t):
        g = shapely.geometry.shape(g).buffer(cell * .8).buffer(-cell * .8).simplify(cell * .7)
        if g.area > 500:
            out.append(g)
    return out


def slopes(dem, cell, patch=0):
    """Bands of steepness for ski touring: 30, 35, 40 and 45 degrees and more. Slightly smoothed, as on IGN's slope map.

    With patch, areas smaller than that many square metres take the band around them: a calmer drawing when zoomed out."""
    a, x0, y1 = dem
    dy, dx = np.gradient(smooth(a, 6 / cell), cell)
    s = np.nan_to_num(np.degrees(np.arctan(np.hypot(dx, dy))))
    band = np.digitize(gaussian_filter(s, 6 / cell), (30, 35, 40, 45)).astype("uint8")
    least, loose = 60 * cell * cell, cell * .9
    if patch:
        band, least, loose = rasterio.features.sieve(band, max(2, int(patch / cell ** 2)), connectivity=4), patch, cell * 1.6
    t, out = rasterio.transform.from_origin(x0, y1, cell, cell), {}
    for g, k in rasterio.features.shapes(band, mask=band > 0, transform=t):
        g = shapely.geometry.shape(g)
        if g.area >= least:
            out.setdefault(f"slope{25 + 5 * int(k)}", []).append(g.simplify(loose))
    return out


def write_hgt(paths, bbox, folder):
    """Height files at half a second of arc, from which mkgmap makes the watch's relief shading."""
    from rasterio.warp import reproject, Resampling
    n = 7201
    step = 1 / (n - 1)
    w, s, e, nn = (v + d for v, d in zip(bbox, (-.01, -.01, .01, .01)))
    os.makedirs(folder, exist_ok=True)
    for lat in range(int(np.floor(s)), int(np.floor(nn)) + 1):
        for lon in range(int(np.floor(w)), int(np.floor(e)) + 1):
            c0, c1 = (int(np.clip(round((v - lon) / step), 0, n - 1)) for v in (w, e))
            r0, r1 = (int(np.clip(round((lat + 1 - v) / step), 0, n - 1)) for v in (nn, s))
            if c1 <= c0 or r1 <= r0:
                continue
            part = np.full((r1 - r0 + 1, c1 - c0 + 1), np.nan, "float32")
            tf = rasterio.transform.from_origin(lon + (c0 - .5) * step, lat + 1 - (r0 - .5) * step, step, step)
            for path in paths:
                with rasterio.open(path) as d:
                    reproject(rasterio.band(d, 1), part, dst_transform=tf, dst_crs=4326, dst_nodata=np.nan, init_dest_nodata=False,
                              resampling=Resampling.average, num_threads=4)
            out = np.full((n, n), -32768, ">i2")
            out[r0:r1 + 1, c0:c1 + 1] = np.where(np.isfinite(part), np.rint(np.nan_to_num(part)), -32768)
            name = f"{'N' if lat >= 0 else 'S'}{abs(lat):02d}{'E' if lon >= 0 else 'W'}{abs(lon):03d}.hgt"
            out.tofile(os.path.join(folder, name))


class Terrain:
    """The heights of one tile. Settings come from the "terrain" part of the style."""

    def __init__(self, paths, frame, cell, crs, settings):
        self.cell, self.settings = cell, settings
        self.grid, self.x0, self.y1 = read_dem(paths, frame, cell, crs)
        step, known = settings["interval"], self.grid[np.isfinite(self.grid)]
        relief = np.percentile(known, 98) - np.percentile(known, 2) if known.size else 0
        self.mountains = bool(relief > settings["mountain_relief"])
        if step == "auto":
            step = settings["mountains"] if self.mountains else settings["low_country"]
        self.step = step
        if not known.size:
            self.grid = np.zeros_like(self.grid)

    def height(self, p, reach):
        """Highest value around a point, as text; empty when unknown."""
        r, c, m = int((self.y1 - p.y) / self.cell), int((p.x - self.x0) / self.cell), max(1, int(reach / self.cell))
        z = self.grid[max(0, r - m):r + m + 1, max(0, c - m):c + m + 1]
        return f" {round(float(np.nanmax(z)))}" if z.size and np.isfinite(z).any() else ""

    def draw(self, out, sea=False):
        dem, heights = (self.grid, self.x0, self.y1), getattr(out, "heights", False)          # web tiles keep the height of every contour
        out.mountains = int(self.mountains)
        ice = [shapely.make_valid(shapely.force_2d(g)) for g in out.ice if g is not None and not g.is_empty]
        ice = shapely.union_all(ice) if ice else None
        if out.shows("cliff"):                          # drawn as rock, so not on ice: there the slope colours tell how steep it is
            found = cliffs(dem, self.cell, self.settings["cliff_angle"])
            if ice is not None:
                shapely.prepare(ice)
                found = [g.difference(ice) if ice.intersects(g) else g for g in found]
            out.add("cliff", found)
        if any(out.shows(k) for k in ("slope30", "slope35", "slope40", "slope45")):
            for k, v in slopes(dem, self.cell).items():
                out.add(k, v)
            if self.settings.get("slope_patch"):
                for k, v in slopes(dem, self.cell, self.settings["slope_patch"]).items():
                    out.add(k, v, far=True)
        if sea:
            self.grid[self.grid < .05] = np.nan           # no contours at sea
        def add(k, lines, named):
            for name, v in zip((k, k + "_ice"), by_ice(lines, ice)):
                out.add(name, [g for g, _ in v], [z for _, z in v] if named else None)

        if any(out.shows(k) for k in ("contour", "contour_index", "contour_ice", "contour_index_ice")):
            for k, v in contours(dem, self.cell, self.step, self.settings["index_every"] * self.step, .4 if self.cell <= 5 else 2).items():
                add(k, v, k == "contour_index" or heights)
        if out.shows("contour_out") or out.shows("contour_out_ice"):                    # fewer and simpler ones when zoomed out, with a spacing of their own
            far = self.settings["zoomed_out"][self.mountains]
            add("contour_out", contours(dem, self.cell, far, far, 3, 300)["contour_index"], heights)
