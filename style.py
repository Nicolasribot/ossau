"""Reads a style (styles/NAME.json) and writes what mkgmap needs: its rules, and the TYP file with the symbols.

classes.json  every kind of object a map can hold: its Garmin number, its group, its label. Shared by all sources and styles.
styles/*.json how each class looks. "extends" names a style from which everything not repeated is taken.
  "from": coarsest Garmin zoom step where the object is still drawn (24 = closest, 18 = far away)
  "to": finest zoom step where it is drawn, for what replaces details when zoomed out
  "far": {"at": 22, ...}: another colour and width of a line, from this zoom step outwards; "label": false leaves its names out.
         For slopes: simpler shapes from this step outwards; "slope_patch" of the "terrain" part is the smallest one, in square metres
  "show": false leaves the class out of the map
  "min_area": areas smaller than this many square metres are left out
Colours are "#RRGGBB" or a name of the "colours" part.
"""
import json, os

HERE = os.path.dirname(os.path.abspath(__file__))


OLD = {"scan25": "topo25", "scan25_classic": "topo25_classic"}          # former names, still accepted


def load_classes():
    with open(os.path.join(HERE, "classes.json"), encoding="utf-8") as f:
        return json.load(f)


def mix(base, new):
    """Lays new over base, down to single settings."""
    out = dict(base)
    for k, v in new.items():
        out[k] = mix(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


class Style:
    def __init__(self, name):
        self.classes, self.data = load_classes(), name if isinstance(name, dict) else self.read(name)       # a dict: a style being edited
        for part, kind in (("areas", "area"), ("lines", "line"), ("points", "point")):
            for k in self.data[part]:
                if self.classes.get(k, {}).get("kind") != kind:
                    raise SystemExit(f"Style {name}: {k} is not a class of kind {kind}")

    def read(self, name, seen=()):
        name = OLD.get(name, name)
        path = name if name.endswith(".json") else os.path.join(HERE, "styles", name + ".json")
        if path in seen:
            raise SystemExit(f"Style {name} extends itself")
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
        except FileNotFoundError:
            raise SystemExit(f"No such style: {path}")
        return mix(self.read(d["extends"], (*seen, path)), d) if d.get("extends") else d

    def hidden(self, extra=(), shown=()):
        """Classes left out: by the style, by name, or by group ("buildings"). "shown" brings back some that the style leaves out."""
        known = set(self.classes) | {c["group"] for c in self.classes.values()}
        for x in extra:
            if x not in known:
                raise SystemExit(f"Cannot hide {x}: not a class nor a group. Known: {', '.join(sorted(known))}")
        out = {k for k, c in self.classes.items() if k in extra or c["group"] in extra}
        for part in ("areas", "lines", "points"):
            out |= {k for k, v in self.data[part].items() if v.get("show") is False and k not in shown}
        styled = {k for part in ("areas", "lines", "points") for k in self.data[part]}
        return out | (set(self.classes) - styled)

    def smallest(self):
        return {k: v["min_area"] for k, v in self.data["areas"].items() if v.get("min_area")}

    def colour(self, c):
        return self.data["colours"].get(c, c) if c else None

    def number(self, k, key="type"):
        return int(self.classes[k][key], 16)

    # ---------- mkgmap rules ----------

    def write_rules(self, folder):
        d = self.data
        os.makedirs(folder, exist_ok=True)

        def put(n, t):
            with open(os.path.join(folder, n), "w", encoding="utf-8") as f:
                f.write(t)

        def rule(k, v):
            head, t = f"k={k} ", self.number(k)
            if "far_fill" in v:             # full colour close up, lighter one step further out, so that streets stand out in towns
                return f"{head}[0x{t:02x} level 0 continue]\n{head}[0x{self.number(k, 'far_type'):02x} level 1-1]\n"
            if "at" in v.get("far", {}) and self.classes[k]["kind"] == "area":       # simpler shapes when zoomed out, same symbol
                at = v["far"]["at"]
                return f"{head}[0x{t:02x} resolution {v.get('to', 24)}-{at + 1}]\nk={k}_far [0x{t:02x} resolution {at}-{v['from']}]\n"
            name, least, most = "{ name '${name}' } ", v.get("from", 24), v.get("to", 24)
            if "far" in v:                  # another look when zoomed out
                at = v["far"]["at"]
                keep, far_name = ("continue with_actions", name) if v["far"].get("label", True) else ("continue", "")
                return (f"{head}{name}[0x{t:02x} resolution {most}-{max(at + 1, least)} {keep}]\n"
                        f"{head}{far_name}[0x{self.number(k, 'far_type'):02x} resolution {at}-{least}]\n")
            return f"{head}{name}[0x{t:02x} resolution {most}-{least}]\n"
        near, far = d["levels"], d["overview_levels"]
        put("version", "1\n")
        put("info", f"summary: {d['title']}\nversion: 1\ndescription {{\nMade by Ossau\n}}\n")
        put("options", "levels = " + ", ".join(f"{i}:{v}" for i, v in enumerate(near)) + "\noverview-levels = "
            + ", ".join(f"{i}:{v}" for i, v in enumerate(far, len(near))) + "\nextra-used-tags = \n")
        for file, part in (("polygons", "areas"), ("lines", "lines"), ("points", "points")):
            put(file, "".join(rule(k, v) for k, v in d[part].items() if k != "bg"))

    # ---------- TYP ----------

    def write_typ(self, path, family):
        d, colour = self.data, self.colour
        areas = [(k, self.number(k), v["order"], v.get("fill"), v.get("ink"), v.get("pattern")) for k, v in d["areas"].items()]
        areas += [(k + "_far", self.number(k, "far_type"), v["order"], v["far_fill"], None, None) for k, v in d["areas"].items() if "far_fill" in v]
        o = ["; -*- coding: cp1252 -*-", "[_id]", "ProductCode=1", f"FID={family}", "CodePage=1252", "[End]", "", "[_drawOrder]"]
        o += [f"Type=0x{t:02x},{order}" for _, t, order, *_ in sorted(areas, key=lambda a: a[2])] + ["[End]", ""]
        for k, t, _, fill, ink, pattern in areas:
            o += ["[_polygon]", f"Type=0x{t:02x}", f"String=0x04,{k}"]
            if pattern:
                o += ['Xpm="32 32 2 1"', f'"a c {colour(ink)}"', f'"b c {colour(fill) or "none"}"']
                o += [f'"{r.replace("#", "a").replace(".", "b")}"' for r in d["patterns"][pattern]]
            else:
                o += ['Xpm="0 0 1 0"', f'"1 c {colour(fill)}"']
            o += ["[End]", ""]
        lines = [(k, self.number(k), v) for k, v in d["lines"].items()]
        lines += [(k + "_far", self.number(k, "far_type"), v["far"]) for k, v in d["lines"].items() if "far" in v]
        for k, t, v in lines:
            c = colour(v["colour"])
            o += ["[_line]", f"Type=0x{t:02x}", f"String=0x04,{k}"]
            if "drawing" in v:
                art = v["drawing"]
                o += ["UseOrientation=Y", f'Xpm="32 {len(art)} 2 1"', f'"a c {c}"', '"b c none"']
                o += [f'"{r.replace("#", "a").replace(" ", "b")}"' for r in art]
            else:
                o += [f"LineWidth={v['width']}"]
                o += ([f"BorderWidth={v['edge']}", 'Xpm="0 0 2 0"', f'"1 c {c}"', f'"2 c {colour(v["edge_colour"])}"'] if v.get("edge")
                      else ['Xpm="0 0 1 0"', f'"1 c {c}"'])
                if k.startswith("contour"):
                    o += ["FontStyle=SmallFont", "CustomColor=Day", f"DaycustomColor:{c}"]
            o += ["[End]", ""]
        for k, v in d["points"].items():
            inks, art = {}, ["b"]
            if v.get("icon"):
                icon = d["icons"][v["icon"]]
                inks = {q: colour(c) for q, c in icon["colours"].items()}
                # drawn twice as large: a watch pixel is less than 0.1 mm
                art = ["".join(c * 2 for c in r).replace(".", "b") for r in icon["rows"] for _ in (0, 1)]
            o += ["[_point]", f"Type=0x{self.number(k):05x}", f"String=0x04,{k}", f"FontStyle={v['font'].capitalize()}Font", "CustomColor=Day",
                  f"DaycustomColor:{colour(v['colour'])}", f'DayXpm="{len(art[0])} {len(art)} {len(inks) + 1} 1"', '"b c none"']
            o += [f'"{q} c {c}"' for q, c in inks.items()] + [f'"{r}"' for r in art] + ["[End]", ""]
        with open(path, "w", encoding="cp1252") as f:
            f.write("\n".join(o))
