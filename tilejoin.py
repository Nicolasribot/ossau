"""Joins sets of vector tiles (MBTiles) into one PMTiles file. A web tile found in several sets gets the objects of all of them."""
import gzip, json, sqlite3
from collections import defaultdict


def number(b, i):
    """Variable-length integer of Protocol Buffers: value, next position."""
    n = s = 0
    while True:
        c = b[i]
        i += 1
        n |= (c & 127) << s
        if c < 128:
            return n, i
        s += 7


def packed(n):
    out = bytearray()
    while n > 127:
        out.append(n & 127 | 128)
        n >>= 7
    out.append(n)
    return bytes(out)


def fields(b):
    """Fields of a message: number, kind, value."""
    i, end = 0, len(b)
    while i < end:
        t, i = number(b, i)
        kind = t & 7
        if kind == 2:
            n, i = number(b, i)
            yield t >> 3, 2, b[i:i + n]
            i += n
        elif kind == 0:
            v, i = number(b, i)
            yield t >> 3, 0, v
        else:
            raise ValueError("unexpected field in a vector tile")


def text(n, b):
    return packed(n << 3 | 2) + packed(len(b)) + b


class Layer:
    """A layer of a vector tile that can receive the objects of another one."""

    def __init__(self):
        self.features, self.keys, self.values, self.rest = [], {}, {}, {}

    def add(self, b):
        keys, values, features = [], [], []
        for n, kind, v in fields(b):
            if n == 2:
                features.append(v)
            elif n == 3:
                keys.append(self.keys.setdefault(v, len(self.keys)))
            elif n == 4:
                values.append(self.values.setdefault(v, len(self.values)))
            else:
                self.rest.setdefault((n, kind), v)
        if keys == list(range(len(keys))) and values == list(range(len(values))):
            self.features += features
            return
        for f in features:                      # the numbers of the keys and values change
            out = b""
            for n, kind, v in fields(f):
                if n == 2:
                    i, tags = 0, bytearray()
                    while i < len(v):
                        a, i = number(v, i)
                        c, i = number(v, i)
                        tags += packed(keys[a]) + packed(values[c])
                    out += text(2, bytes(tags))
                else:
                    out += text(n, v) if kind == 2 else packed(n << 3 | kind) + packed(v)
            self.features.append(out)

    def bytes(self):
        out = [text(n, v) if kind == 2 else packed(n << 3 | kind) + packed(v) for (n, kind), v in sorted(self.rest.items())]
        out += [text(2, f) for f in self.features] + [text(3, k) for k in self.keys] + [text(4, v) for v in self.values]
        return b"".join(out)


def merge(tiles):
    """Several versions of one tile, compressed -> one."""
    layers = {}
    for t in tiles:
        for n, _, v in fields(gzip.decompress(t)):
            if n == 3:
                layers.setdefault(next(x for k, _, x in fields(v) if k == 1), Layer()).add(v)
    return gzip.compress(b"".join(text(3, x.bytes()) for x in layers.values()), 6)


def join(sets, path, info, box):
    """sets: MBTiles files. info: name, attribution... box: west, south, east, north."""
    from pmtiles.tile import Compression, TileType, zxy_to_tileid
    from pmtiles.writer import Writer
    where, layers = defaultdict(list), {}
    bases = [sqlite3.connect(f"file:{p}?mode=ro", uri=True) for p in sets]
    try:
        for i, db in enumerate(bases):
            for z, x, y in db.execute("select zoom_level, tile_column, tile_row from tiles"):
                where[zxy_to_tileid(z, x, 2 ** z - 1 - y)].append((i, z, x, y))

            for x in json.loads(dict(db.execute("select name, value from metadata"))["json"])["vector_layers"]:
                a = layers.setdefault(x["id"], {"id": x["id"], "fields": {}, "minzoom": x["minzoom"], "maxzoom": x["maxzoom"]})
                a["fields"].update(x["fields"])
                a["minzoom"], a["maxzoom"] = min(a["minzoom"], x["minzoom"]), max(a["maxzoom"], x["maxzoom"])
        levels = {v[0][1] for v in where.values()}
        with open(path, "wb") as f:
            w = Writer(f)
            for t in sorted(where):             # in this order, a map on a server is read with few requests
                got = [bases[i].execute("select tile_data from tiles where zoom_level=? and tile_column=? and tile_row=?", (z, x, y)).fetchone()[0]
                       for i, z, x, y in where[t]]
                w.write_tile(t, got[0] if len(got) == 1 else merge(got))
            e7 = [int(round(v * 1e7)) for v in box]
            w.finalize({"tile_type": TileType.MVT, "tile_compression": Compression.GZIP, "min_zoom": min(levels), "max_zoom": max(levels),
                        "min_lon_e7": e7[0], "min_lat_e7": e7[1], "max_lon_e7": e7[2], "max_lat_e7": e7[3], "center_zoom": min(12, max(levels)),
                        "center_lon_e7": (e7[0] + e7[2]) // 2, "center_lat_e7": (e7[1] + e7[3]) // 2},
                       {**info, "vector_layers": sorted(layers.values(), key=lambda a: a["id"])})
        return len(where), sum(len(v) > 1 for v in where.values())
    finally:
        for db in bases:
            db.close()
