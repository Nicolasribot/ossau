"""What BD TOPO lacks, from OpenStreetMap."""
import os, shutil
import geopandas as gpd, shapely


def osm_extras(pbf, trails=("GR", "HRP"), crs=2154):
    """Trails, scree and bare rock, taken once from an OpenStreetMap extract and kept beside it. Returns the GeoPackage."""
    path = pbf.replace(".osm.pbf", "") + "_extras.gpkg"
    if os.path.exists(path) and os.path.getmtime(path) >= os.path.getmtime(pbf):
        return path
    import osmium
    rel, name = {}, {}

    class Rels(osmium.SimpleHandler):
        def relation(self, r):
            if r.tags.get("route") in ("hiking", "foot") or r.tags.get("type") == "superroute":
                rel[r.id] = ([m.ref for m in r.members if m.type == "w"], [m.ref for m in r.members if m.type == "r"])
                if (r.tags.get("ref") or "").startswith(tuple(trails)):
                    name[r.id] = r.tags["ref"]
    print("Reading trails, scree and rock from " + os.path.basename(pbf) + ", once only", flush=True)
    for r in osmium.FileProcessor(pbf, osmium.osm.RELATION):
        Rels.relation(None, r)
    want = {}

    def walk(i, ref, seen):
        if i in rel and i not in seen:
            seen.add(i)
            for w in rel[i][0]:
                want.setdefault(w, set()).add(ref)
            for c in rel[i][1]:
                walk(c, ref, seen)
    for i, ref in name.items():
        walk(i, ref, set())
    fab, lines, areas = osmium.geom.WKBFactory(), [], []
    kind = {"scree": "scree", "shingle": "scree", "bare_rock": "rock", "rock": "rock"}

    class Shapes(osmium.SimpleHandler):
        def way(self, w):
            if w.id in want and len(w.nodes) > 1:
                try:
                    g = shapely.from_wkb(fab.create_linestring(w))
                    lines.extend({"ref": r, "geometry": g} for r in want[w.id])
                except RuntimeError:
                    pass

        def area(self, a):
            k = kind.get(a.tags.get("natural"))
            if k:
                try:
                    areas.append({"kind": k, "geometry": shapely.from_wkb(fab.create_multipolygon(a))})
                except RuntimeError:
                    pass
    # first a small extract with only these objects and their points: a whole country does not fit in memory
    import tempfile
    small = os.path.join(tempfile.mkdtemp(), "small.osm.pbf")
    f = osmium.filter
    natural = f.TagFilter(*(("natural", k) for k in kind))
    ways = set(want) | {x.id for x in osmium.FileProcessor(pbf, osmium.osm.WAY).with_filter(natural)}
    with osmium.BackReferenceWriter(small, ref_src=pbf, overwrite=True) as out:         # ways first: the order matters
        for x in osmium.FileProcessor(pbf, osmium.osm.WAY).with_filter(f.IdFilter(ways)):
            out.add(x)
        for x in osmium.FileProcessor(pbf, osmium.osm.RELATION).with_filter(natural):
            out.add(x)
    Shapes().apply_file(small, locations=True)
    tmp = os.path.join(tempfile.mkdtemp(), "x.gpkg")        # GeoPackage needs a folder where files can be deleted
    for layer, rows in (("trails", lines), ("areas", areas)):
        gpd.GeoDataFrame(rows, crs=4326).to_crs(crs).to_file(tmp, layer=layer, driver="GPKG")
    shutil.copyfile(tmp, path)
    return path
