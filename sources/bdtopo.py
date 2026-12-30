"""France, from IGN's BD TOPO, completed by OpenStreetMap for trails, scree and rock.

A source turns its own data into the classes of classes.json. It offers:
  CRS, CREDIT, AREA              metric system, copyright line, name of the area; a map file can give its own
                                 ("crs", "credit", "area_name")
  USES                           other files of this folder it needs
  signature(s)                   files whose change makes finished tiles out of date
  prepare(s)                     work done once, before the tiles
  coverage(s)                    polygons of the land covered, as a GeoSeries
  Source(s, frame)               one tile: .ground(out) then .objects(out, terrain); .sea tells if there is sea
"s" holds the settings of the map: see settings() in ossau.py.
"""
import glob, os
import geopandas as gpd, numpy as np, pandas as pd, pyogrio, shapely, shapely.ops
from shapely.geometry import Point
from shapely.ops import unary_union
from .common import REACH, built_up, capital, in_towns, merged, overshadowed, parts, spread
from .osm_extras import osm_extras

CRS, AREA = 2154, "France"
USES = "common", "osm_extras"
CREDIT = "IGN BD TOPO, RGE ALTI; trails, rock OpenStreetMap contributors"


def layer_files(db):
    """Layer name -> files. BD TOPO comes as one file for a department, but as a folder with one file per layer for France.
    db is a file, a folder, or a list of files: one for each department."""
    out = {}
    for d in [db] if isinstance(db, str) else db:
        for f in glob.glob(os.path.join(glob.escape(d), "**", "*.gpkg"), recursive=True) if os.path.isdir(d) else [d]:
            for x in pyogrio.list_layers(f):
                out.setdefault(x[0], []).append(f)
    return out


# What is read from the layers: a department can lack one, for instance the shoreline
FIELDS = """categorie cleabs commune cpx_nature_itineraire_autre cpx_numero etat_de_l_objet fictif importance nature nature_detaillee niveau
    nom_officiel persistance population position_par_rapport_au_sol toponyme urbain usage_1""".split()


def layer(files, name, columns=None, **more):
    """One layer, from all its files. Departments share the objects of their borders: each is kept once."""
    if len(files) == 1:
        return pyogrio.read_dataframe(files[0], layer=name, columns=columns, **more)
    got = [pyogrio.read_dataframe(f, layer=name, columns=columns if columns is None else ["cleabs", *columns], **more) for f in files]
    full = [g for g in got if len(g)] or got[:1]
    return pd.concat(full, ignore_index=True).drop_duplicates("cleabs", ignore_index=True) if len(full) > 1 else full[0]


# Coasts next to France, roughly drawn: BD TOPO knows nothing there, and that land must not be taken for sea
ABROAD = [
    [(-1.787, 43.360), (-1.787, 43.385), (-1.7915, 43.3955), (-1.81, 43.392), (-1.85, 43.377), (-1.90, 43.352), (-1.925, 43.333),
     (-1.975, 43.328), (-2.2, 43.32), (-2.2, 43.1), (-1.787, 43.1)],                                                    # Spain, Atlantic
    [(3.174, 42.435), (3.166, 42.427), (3.163, 42.42), (3.155, 42.405), (3.155, 42.385), (3.16, 42.37), (3.17, 42.36), (3.22, 42.345),
     (3.2627, 42.344), (3.32, 42.319), (3.32, 42.2), (2.9, 42.2), (2.9, 42.45), (3.13, 42.45), (3.155, 42.438)],                                       # Spain, Mediterranean
    [(7.4091, 43.7278), (7.4137, 43.7247), (7.4265, 43.7303), (7.4310, 43.7370), (7.4396, 43.7497), (7.4380, 43.7519), (7.4330, 43.7495),
     (7.4180, 43.7375)],                                                                                                # Monaco
    [(7.529, 43.784), (7.56, 43.786), (7.608, 43.789), (7.672, 43.778), (7.75, 43.80), (7.75, 44.0), (7.529, 44.0)],     # Italy
    [(2.546, 51.0895), (2.60, 51.103), (2.65, 51.125), (2.72, 51.15), (2.86, 51.19), (2.86, 51.0), (2.546, 51.0)],       # Belgium
]


def sea(shore, estran, communes, frame):
    """BD TOPO has shorelines but no sea: the pieces they cut in the frame that are neither in a commune nor beach."""
    if not len(shore):                  # inland, or a department without shoreline
        return None
    lines = shapely.force_2d(shore[shore.niveau.notna()].geometry.values)
    lines = unary_union(list(lines)).intersection(frame) if len(lines) else None
    if lines is None or lines.is_empty:
        return None
    land, dry = unary_union(list(communes.geometry.values)), unary_union(list(estran.geometry.values))
    abroad = gpd.GeoSeries([shapely.Polygon(p) for p in ABROAD], crs=4326).to_crs(CRS).union_all()
    parts, out = lambda g, least: [p for p in getattr(g, "geoms", [g]) if p.geom_type == "Polygon" and p.area > least], []
    for f in shapely.ops.polygonize(unary_union([lines, frame.exterior])):
        if f.distance(lines) > 1 or f.intersection(dry).area > .5 * f.area:
            continue
        # shorelines have gaps, so a piece may hold both sea and land: take out what lies in communes, except harbours
        inside = f.intersection(land)
        at_sea = f.difference(unary_union(parts(inside, 5e5)))
        out += parts(at_sea, 0 if inside.area < .5 * f.area else 5e5)
    return unary_union(out).difference(abroad) if out else None


def signature(s):
    data = s["data"]
    osm = [data["osm"]] if isinstance(data["osm"], str) else data["osm"]
    return [f for k, fs in layer_files(data["bdtopo"]).items() if k in ("commune", "troncon_de_route") for f in fs] + osm


def prepare(s):
    extras(s["data"]["osm"])


def extras(osm):
    """One file for the whole country, or one for each region."""
    return [osm_extras(f) for f in ([osm] if isinstance(osm, str) else osm)]


def coverage(s):
    near = tuple(gpd.GeoSeries([shapely.box(*s["bbox"]).segmentize(.05)], crs=4326).to_crs(CRS).total_bounds) if s["bbox"] else None
    return layer(layer_files(s["data"]["bdtopo"])["commune"], "commune", [], bbox=near).geometry


class Source:
    def __init__(self, s, frame):
        data = s["data"]
        self.frame, self.layers, self.extras, self.sea = frame, layer_files(data["bdtopo"]), extras(data["osm"]), False

    def read(self, name):
        d = (layer(self.layers[name], name, bbox=self.frame.bounds) if name in self.layers
             else gpd.GeoDataFrame({**{c: pd.Series(dtype=object) for c in FIELDS}, "geometry": []}, geometry="geometry", crs=CRS))
        return d[np.array([g is not None and not g.is_empty for g in d.geometry], dtype=bool)]

    def read_osm(self, name):
        got = [pyogrio.read_dataframe(f, layer=name, bbox=self.frame.bounds) for f in self.extras]
        return pd.concat([g for g in got if len(g)] or got[:1], ignore_index=True) if len(got) > 1 else got[0]

    def ground(self, o):
        """What lies under everything else: vegetation, water, sea, scree."""
        read = self.read
        # ---- ground cover
        veg = read("zone_de_vegetation")
        for nature, k in {"Bois": "wood", "Forêt fermée de feuillus": "wood", "Forêt fermée de conifères": "conifer",
                          "Forêt fermée mixte": "mixed", "Forêt ouverte": "open_wood", "Lande ligneuse": "heath", "Lande herbacée": "heath",
                          "Peupleraie": "poplar", "Verger": "orchard", "Vigne": "vine", "Haie": "hedge"}.items():
            o.add(k, veg[veg.nature == nature].geometry)
        cem, sport = read("cimetiere"), read("terrain_de_sport")
        o.add("cemetery", cem.geometry)
        o.add("outline", cem.boundary)
        pool = sport.nature == "Bassin de natation"
        o.add("pool", sport[pool].geometry)
        o.add("sport", sport[~pool].geometry)
        o.add("outline", sport.boundary)
        o.add("runway", read("piste_d_aerodrome").geometry)
        # ---- water
        hs, ht = read("surface_hydrographique"), read("troncon_hydrographique")
        hs = hs[hs.position_par_rapport_au_sol.astype(str) != "-1"]
        ice, bog = hs.nature == "Glacier, névé", hs.nature == "Marais"
        o.add("glacier", hs[ice].geometry)
        o.ice = hs[ice].geometry.values                # its contours are blue
        o.add("marsh", hs[bog].geometry)
        hs = hs[~ice & ~bog]
        o.add("water", hs.geometry)
        estran = read("zone_d_estran")
        wet = sea(read("limite_terre_mer"), estran, read("commune"), self.frame)
        self.sea = bool(wet)
        o.add("sea", [wet] if wet else [])
        o.add("sand", estran[estran.nature != "Rocher"].geometry if len(estran) else [])
        o.add("reef", estran[estran.nature == "Rocher"].geometry if len(estran) else [])
        o.add("shore", [unary_union(list(shapely.force_2d(hs.geometry.values))).boundary])
        ht = ht[~ht.fictif & (ht.position_par_rapport_au_sol.astype(str) == "0")]
        dry = ht.persistance == "Intermittent"
        main_river = ht.importance.isin(["1", "2", "3"]) if "importance" in ht else dry & False
        o.add("stream_dry", ht[dry].geometry)
        o.add("river", ht[~dry & main_river].geometry)
        o.add("stream", ht[~dry & ~main_river].geometry)
        # scree and rock, only where BD TOPO is loaded
        land = unary_union(list(read("commune").geometry.values)).buffer(5)
        found = self.read_osm("areas")
        for k in ("scree", "rock"):
            g = found[found.kind == k].geometry.buffer(0).intersection(land)
            o.add(k, g[~g.is_empty])

    def objects(self, o, terrain):
        self.constructions(o)
        roads = self.networks(o)
        self.limits_and_names(o, terrain)
        self.spot_heights(o, roads)

    def constructions(self, o):
        """Banks, buildings, walls, power lines, ski lifts and the symbols that go with buildings."""
        read = self.read
        # ---- banks
        oro = read("ligne_orographique")
        o.add("bank", oro[oro.nature == "Talus"].geometry)
        o.add("levee", oro[oro.nature == "Levée"].geometry)
        # ---- buildings: industry and farms, services open to the public, homes
        b = read("batiment")
        b = b[b.etat_de_l_objet.fillna("En service") != "En projet"]
        zai = read("zone_d_activite_ou_d_interet")
        size, spot = b.geometry.area, gpd.GeoDataFrame(geometry=b.geometry.representative_point(), crs=b.crs)
        site = zai[zai.categorie.isin(["Santé", "Science et enseignement", "Administratif ou militaire"]) & ~zai.fictif]
        on_site = b.index.isin(gpd.sjoin(spot, site[["geometry"]], predicate="within").index)
        glass = b.nature == "Serre"
        public = ((b.usage_1.isin(["Commercial et services", "Sportif"]) & (size > 300)) | (on_site & (size > 80)) | (b.nature == "Tribune")) & ~glass
        grey = ((b.nature == "Industriel, agricole ou commercial") | b.usage_1.isin(["Industriel", "Agricole"])) & ~public & ~glass
        home = ~grey & ~glass & ~public
        full = read("batiment")
        self.urban = built_up(b[~glass].geometry, self.frame)
        o.add("urban", parts(self.urban))
        o.add("greenhouse", b[glass].geometry)
        o.add("bld_grey", b[grey].geometry)
        o.add("bld_public", b[public].geometry)
        # touching houses are merged: fewer outlines to draw on the watch
        if o.shows("bld"):
            o.add("bld", list(getattr(unary_union(list(shapely.force_2d(b[home].geometry.values))), "geoms", [])))
        o.add("bld_edge", b[(~home) & (size > 150)].boundary)
        # ---- constructions
        cs, cl, cp = read("construction_surfacique"), read("construction_lineaire"), read("construction_ponctuelle")
        o.add("deck", cs[cs.nature.isin(["Pont", "Dalle"])].geometry)
        o.add("wall", cl[cl.nature.str.startswith("Mur") | cl.nature.isin(["Quai", "Barrage", "Ruines"])].geometry)
        o.add("lift", read("transport_par_cable").geometry)
        o.add("power", read("ligne_electrique").geometry)
        # ---- symbols
        o.add("church", full[full.nature.isin(["Eglise", "Chapelle"])].geometry.centroid)
        o.add("cross", cp[cp.nature.isin(["Croix", "Calvaire"])].geometry)
        o.add("mast", cp[cp.nature == "Antenne"].geometry)
        tank = read("reservoir")
        o.add("water_tower", tank[tank.nature.str.contains("eau")].geometry.centroid)
        o.add("spring", read("detail_hydrographique").geometry)
        m = zai.nature == "Hôpital"
        # the red cross goes on the largest building of the site
        for g in zai[m].geometry:
            on = full[full.geometry.intersects(g)]
            o.add("hospital", [on.geometry.loc[on.geometry.area.idxmax()].representative_point() if len(on) else g.representative_point()])
        eq = read("equipement_de_transport")
        m = (eq.nature == "Parking") & (eq.nature_detaillee == "Parking touristique isolé")
        o.add("parking", eq[m].geometry.representative_point())

    def networks(self, o):
        """Railways, roads, paths, walking routes. Returns the roads."""
        read = self.read
        # ---- railways
        f = read("troncon_de_voie_ferree")
        f = f[~f.nature.isin(["Métro"]) & ~f.position_par_rapport_au_sol.astype(str).str.startswith("-")]
        o.add("tram", f[f.nature == "Tramway"].geometry)
        o.add("rail", f[f.nature != "Tramway"].geometry)
        # ---- roads and paths
        r = read("troncon_de_route")
        # "fictif": an axis drawn only to link others, for instance across a toll plaza; needed on main roads
        r = r[(~r.fictif | r.importance.isin(["1", "2", "3", "4"])) & (r.etat_de_l_objet == "En service") & ~r.position_par_rapport_au_sol.astype(str).str.startswith("-")]
        num = r.cpx_numero.fillna("").str.split("/").str[0]
        paved = r.nature.isin(["Route à 1 chaussée", "Route à 2 chaussées", "Rond-point", "Type autoroutier"])
        kinds = {"motorway": r.nature == "Type autoroutier", "ramp": (r.nature == "Bretelle") & r.importance.isin(["1", "2", "3"]),
                 "road1": paved & r.importance.isin(["1", "2"]), "road2": paved & (r.importance == "3"),
                 "road3": (paved | (r.nature == "Bretelle")) & (r.importance == "4"), "road4": paved | (r.nature == "Bretelle"),
                 "gravel": r.nature == "Route empierrée", "track": r.nature == "Chemin", "path": r.nature == "Sentier",
                 "steps": r.nature == "Escalier"}
        kinds["street"], kinds["road4"] = kinds["road4"] & in_towns(r.geometry, self.urban), kinds["road4"]
        kinds = {k: kinds[k] for k in ("motorway", "ramp", "road1", "road2", "road3", "street", "road4", "gravel", "track", "path", "steps")}
        left = np.ones(len(r), bool)
        for k, m in kinds.items():
            m = m.values & left
            left &= ~m
            # join the short sections of one road number into long lines: smoother drawing, better labels
            for number, g in r[m].groupby(num[m]):
                o.add(k, [merged(g.geometry)], [number if k in ("motorway", "road1", "road2", "road3", "road4", "street") else None])
        # ---- walking routes, in magenta
        it = r.cpx_nature_itineraire_autre.fillna("").str.contains("pédestre")
        if it.any():
            o.add("loop", [merged(r[it].geometry)])
        found = self.read_osm("trails")
        for ref, part in found.groupby(found.ref.str.replace(r"^HRP.*", "HRP", regex=True)):
            g = merged(part.geometry)
            o.add("gr", [g], [ref])
            on = g.intersection(self.frame)
            for i in range(1, int(on.length // 5000) + 1):
                o.add("trail_name", [on.interpolate(i * 5000 - 2500)], [ref])
        return r

    def limits_and_names(self, o, terrain):
        """Limits, place names, summits."""
        read = self.read
        # ---- limits
        com = read("commune")
        o.add("limit", [merged(com.boundary)])
        park = read("parc_ou_reserve")
        o.add("reserve", park[park.nature == "Réserve naturelle"].boundary)
        # ---- names
        zai = read("zone_d_activite_ou_d_interet")
        at = zai.geometry.representative_point()
        # town halls of every commune seen here, even outside this tile, or the name would appear once in each tile;
        # and those around them, to know which town is the largest one
        if len(com):
            x0, y0, x1, y1 = com.total_bounds
            wide = layer(self.layers["commune"], "commune", ["nom_officiel", "population"],
                         bbox=(x0 - REACH, y0 - REACH, x1 + REACH, y1 + REACH))
            hall = layer(self.layers["zone_d_activite_ou_d_interet"], "zone_d_activite_ou_d_interet",
                         bbox=tuple(wide.total_bounds), where="nature = 'Mairie'")
            hall = hall[~hall.nature_detaillee.fillna("").str.contains("annexe", case=False)].geometry
            index, spots = hall.sindex, []
            for g in wide.geometry:
                inside = np.sort(index.query(g, predicate="contains"))
                spots.append((hall.iloc[inside[0]] if len(inside) else g).representative_point())
            people, seen = wide.population.fillna(0).values, wide.geometry.intersects(self.frame).values
            for spot, name, pop, small, here in zip(spots, wide.nom_officiel, people, overshadowed(spots, people), seen):
                if here:
                    o.add("city" if pop > 40000 else "satellite" if small else "town" if pop > 3000 else "commune", [spot], [name])
        zh = read("zone_d_habitation")
        zh = zh[zh.toponyme.notna()]
        p = zh.geometry.representative_point()
        towns = set(com.nom_officiel)
        keep = ~zh.toponyme.map(capital).isin(towns)
        fort = zh.nature == "Château"
        keep &= ~zh.toponyme.str.startswith("Commune de")
        estate = zh.toponyme.str.match(r"(?:R[ée]sidence|Lotissement|Cit[ée]|Clos|Domaine)\b")       # these hid real town names
        great, major = zh.importance.isin(["1", "2"]) & ~estate, zh.importance.isin(["3", "4"]) & ~estate
        o.add("castle", p[keep & fort], zh[keep & fort].toponyme.str.replace("Château", "Chât."))
        o.add("village", p[keep & ~fort & great], zh[keep & ~fort & great].toponyme)
        o.add("place", p[keep & ~fort & major], zh[keep & ~fort & major].toponyme)
        o.add("hamlet", p[keep & ~fort & ~major & ~great], zh[keep & ~fort & ~major & ~great].toponyme)
        ld = read("lieu_dit_non_habite")
        o.add("hamlet", ld.geometry, ld.toponyme)
        # summits and passes carry their height, read in the DEM
        do = read("detail_orographique")
        do = do[do.toponyme.notna()]
        top, col = do.nature.isin(["Sommet", "Pic"]), do.nature == "Col"
        o.add("peak", do[top].geometry, [capital(t) + terrain.height(p, 40) for t, p in zip(do[top].toponyme, do[top].geometry)])
        o.add("pass", do[col].geometry, [capital(t) + terrain.height(p, 2 * terrain.cell) for t, p in zip(do[col].toponyme, do[col].geometry)])
        o.add("valley", do[do.nature.isin(["Vallée", "Cirque", "Gorge"])].geometry, do[do.nature.isin(["Vallée", "Cirque", "Gorge"])].toponyme.map(capital))
        o.add("relief", do[do.nature == "Ile"].geometry, do[do.nature == "Ile"].toponyme)
        m = zai.nature == "Refuge"
        o.add("hut", at[m], zai[m].toponyme.map(capital))
        m = zai.nature == "Abri de montagne"
        o.add("shelter", at[m], zai[m].toponyme.map(capital))
        m = zai.nature.isin(["Aire de détente", "Hippodrome", "Golf", "Camping", "Sports en eaux vives"]) & zai.toponyme.notna()
        o.add("leisure", at[m], zai[m].toponyme.map(capital))
        ce = read("cours_d_eau")
        for g, name, rank in zip(ce.geometry, ce.toponyme, ce.importance):
            if isinstance(name, str) and "ancien" not in name.lower() and g.intersects(self.frame):
                g = g.intersection(self.frame)
                for i in range(max(1, int(g.length // 3000))):
                    o.add("water_name" if str(rank) in "1234" else "stream_name", [g.interpolate((i + .5) / max(1, int(g.length // 3000)), normalized=True)], [capital(name)])
        pe = read("plan_d_eau")
        pe = pe[pe.toponyme.notna() & ~pe.toponyme.fillna("").str.contains("ancien", case=False)]
        o.add("water_name", pe.geometry.representative_point(), pe.toponyme.map(capital))

    def spot_heights(self, o, r):
        """Junctions of rural roads and paths, with the height held by BD TOPO."""
        ends = {}
        for g in r[~r.urbain.fillna(False).astype(bool)].geometry:
            for c in (g.coords[0], g.coords[-1]):
                if len(c) > 2 and 0 < c[2] < 5000:
                    ends.setdefault((round(c[0], 1), round(c[1], 1)), []).append(c[2])
        j = sorted(((-len(z), -max(z), *c, z[0]) for c, z in ends.items() if len(z) >= 3))
        pts = spread([(x, y, z) for _, _, x, y, z in j], 650)
        o.add("height", [Point(x, y) for x, y, _ in pts], [str(round(z)) for _, _, z in pts])
