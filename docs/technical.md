# Ossau: technical notes

For those who want to go further than the [README](../README.md): commands, new countries, new styles, organisation of the code. Paths are given from the main folder.

## The interface

```bash
./ossau ui
```

It opens in the browser and works only on this computer. Leave the Terminal window open; Ctrl-C closes it and stops a build in progress.

- **Area**: choose a map, or draw a new area. A map is made of whole tiles of about 17 x 15 km.
- **Legend**: switch objects on and off; click a name to change its colours, width, symbol, smallest size and the scales where it shows.
- **Preview here**: draws 5 x 5 km around the centre with the real data. Colours and switches then act at once; contour interval and
  cliff slope need "Update preview". "Watch view" shows the round screen at the scales of the watch.
- **Build for the watch**, or for the web as chosen above it: asks for names if something is not saved, then shows the progress. The file is in `output/`.

Styles that come with the program are never overwritten: changes are saved as a new style.
The preview is close to the watch, not identical: label places, line order and screen colours differ a little.

Close up, "Preview" draws 5 x 5 km with every detail; zoomed out, 20 x 20 km with only what shows there. Both stay on the page together.

### Backgrounds to compare with

In `config.json`:

- `"scan25_cache"`: a folder of `.mbtiles` files, one for each zoom level (`16.mbtiles`...). The server of the interface reads the tiles itself.
- `"backgrounds"`: names and addresses of tile servers, such as a local MapProxy. Our server passes their tiles on.

```json
"backgrounds": {
  "My SCAN 25": "http://localhost:8081/mapproxy/wmts/LAYER/GRID/{z}/{x}/{y}.png"
}
```

The grid must be Web Mercator (EPSG:3857). `{-y}` instead of `{y}` counts rows from the south, for MapProxy's `/tiles/` addresses.

## Commands

```bash
./ossau list                              # maps, styles, groups of objects
./ossau build luchon_topo25               # a map -> output/luchon_topo25.img
./ossau build osm25_andorra --bbox 1.48 42.5 1.56 42.55   # a part of it -> output/osm25_andorra_part.img
./ossau build luchon_topo25 --hide buildings --style topo25_classic --out light.img
```

If a build stops, run the same command again: finished tiles are kept. If the settings, the style, the programs or the
data have changed, the build starts afresh in a new folder by itself. Old folders in `work/` can be deleted.

Needs Java and Python 3. mkgmap (r4924) is downloaded to `tools/`; to use your own, give `"mkgmap": "/path/to/mkgmap.jar"` in `config.json`, and `"memory": "3000m"` to change its memory. Python packages are installed in `venv/` on the first run.

## How it is organised

| | |
|---|---|
| `config.json` | where the data and mkgmap are on this computer (model: `config.example.json`) |
| `maps/` | one file per map: source, data, area, style, family number |
| `styles/` | how objects look: colours, widths, patterns, icons, zoom levels |
| `classes.json` | which objects exist: the list shared by all sources and all styles |
| `sources/` | one module per kind of data, which sorts it into those classes; `departments.json`, simplified outlines from BD TOPO |
| `library.py` | finds, downloads and prepares the data |
| `terrain.py` | contours, cliffs and heights from an elevation model |
| `drawing.py`, `style.py`, `ossau.py` | list of objects of a tile, Garmin symbols, tiles and mkgmap |
| `webmap.py`, `tilejoin.py`, `web/` | vector tiles, MapLibre styles, the viewer |
| `server.py`, `ui/` | the interface: small local web server, and its page (with MapLibre GL, BSD licence) |

## The data library

`library.py` finds, downloads and prepares the data. In a terminal:

```bash
./ossau fetch luchon_topo25               # downloads what this map needs
./ossau build luchon_topo25 --fetch       # downloads, then builds
```

| Folder | Content | From |
|---|---|---|
| `bdtopo/D031_2026-09-15.gpkg` | BD TOPO of a department, with the date of the edition | `data.geopf.fr/telechargement`, IGN's official service |
| `rge_alti/D031_2021-05-12.tif` | RGE ALTI 5 m, its sheets joined into one file | the same |
| `osm/midi-pyrenees.osm.pbf` | an extract, and its outline | Geofabrik, found in its `index-v1.json` |
| `heights/10_516_378.tif` | a square of about 28 km, at zoom level 13 (about 7 m in the Alps) | `tiles.mapterhorn.com` |

- Sizes and checksums given by the servers are checked. A download that was cut goes on from where it stopped.
- Names in `bdtopo/` and `rge_alti/` are free, as long as the name of the file, or of a folder around it, holds the code of the department
  (`D031`, `D02A`). An archive of BD TOPO can be unpacked there as it is. Of several editions, the newest date wins. For RGE ALTI, only
  joined `.tif` files are read, not IGN's `.asc` sheets.
- To get a newer edition, delete the old file and press Download again.
- Tiles are always drawn whole, so an area can need a neighbouring department. One that holds less than 3 km² is left out.
- Objects shared by two departments are drawn once.
- The addresses of the servers can be changed with `OSSAU_IGN`, `OSSAU_GEOFABRIK` and `OSSAU_MAPTERHORN`.

## Adding a country with your own files

1. Download its extract (`.osm.pbf`) from Geofabrik, and an elevation model: 5 or 10 m if there is one. One file or many sheets.
2. In `config.json`, give both a name and a path. `*` stands for any text: `"dem_andorra": "data/mdt05/*.tif"`.
3. Copy `maps/osm25_andorra.json` and change the title, the names of the data, the family number and:
   - `country`: its two-letter code (AD, AT...). Without it, the whole extract is drawn.
   - `crs`: a metric system for the area, for instance 25831 to 25833 for UTM zones 31 to 33 in Europe. The DEM may be in another one.
   - `credit`: the credit asked for by the owner of the elevation model.
4. `./ossau build NAME`. The first time, the extract is sorted into `..._sorted.gpkg` beside it.

So: a new country is a file in `maps/`; a new look is a file in `styles/`; a new kind of data is a module in `sources/`.

## Changing the look

Copy `styles/topo25_classic.json`: a style only has to contain what differs from the one it `extends`. For example:

```json
{
  "title": "My style",
  "extends": "topo25",
  "colours": {"contour": "#B06A3C"},
  "lines": {"path": {"colour": "road_main"}, "power": {"show": false}},
  "terrain": {"low_country": 10}
}
```

`zoomed_out` in `terrain` is the spacing of contours at steps 22 and 21, in low country and in mountains.

`from` is the coarsest zoom step where an object is still drawn: 24 is the closest, 18 far away. `to` is the finest one, for what
replaces details when zoomed out. `far` gives a line another colour and width from the step `at` outwards. For slopes, it gives simpler shapes:
patches under `slope_patch` (5000 m², in `terrain`) take the band around them.

Styles that come with the program:

| Style | For |
|---|---|
| `topo25` | everyday map: 1:25 000 look up to the 500 m scale, 1:100 000 look beyond (built-up areas instead of buildings, no GR trails) |
| `plan` | pale colours of the Plan IGN, plain woods, 20 m contours in mountains, no local walking routes |
| `plan_ski` | the same with slopes, lifts and huts |
| `topo25_classic` | `topo25` with the colours of the older sheets |
| `ski` | slopes over 30, 35, 40 and 45 degrees, lifts and huts in front |
| `mtb` | paths and tracks in colour, visible from further away |
| `light` | no houses, fewer contours and names: smaller files, faster panning |

Contours are cut at the edge of the glaciers and drawn in blue on the ice (classes ending in `_ice`), as on IGN's maps. Slope colours lie over
the glaciers. The elevation model can be several years old, and the ice has moved since: heights and slopes are less certain there.

Slopes are computed from the elevation model in 5 m cells, slightly smoothed. They help to plan; they do not replace looking at the
terrain and the avalanche bulletin. In another style than `ski`, switch on the group "Slopes for ski touring".

## Vector tiles

`./ossau build MAP --web [--style first_one_shown] [--bbox W S E N]` writes the folder `output/MAP_web/`:

| File | What |
|---|---|
| `map.pmtiles` | the tiles, zooms up to 14; closer views are drawn from zoom 14 |
| `styles/*.json` | one MapLibre style for each style of `styles/`, made at the same moment |
| `sprites/`, `fonts/` | symbols, patterns, letters |
| `index.html`, `lib/` | the viewer |

`webmap.py` receives the same objects as the Garmin files, with everything switched on, and gives them to tippecanoe tile by tile;
`tilejoin.py` puts these together. The steps of a style become zooms at the latitude of the map, so a web map changes look at the same
scale as the watch.

Each object has its class in `k` (the names of `classes.json`), its name in `n`, and contours have their height in `h`. A new style
only needs these. After a change in `styles/`, build again: finished tiles are kept, only the styles are written anew.

To use a map elsewhere:

- **On a web server**: copy the folder. The server must answer to partial requests (`Range`): nginx and Apache do,
  `python3 -m http.server` does not. For another web site, it must also send CORS headers.
- **In your own page**: MapLibre GL JS with the `pmtiles` protocol, as in `index.html`, which also makes the addresses of the style complete.
- **In an application**: recent versions of MapLibre Native read PMTiles too. Give complete addresses for the tiles, the sprite and the fonts
  (`pmtiles://https://...`). Its offline packs do not work with PMTiles: put the file on the device instead. Not tried yet.
- **As ordinary `{z}/{x}/{y}` tiles**: a server such as `pmtiles serve` or Martin gives them from the same file.

Limits: a web map has no relief shading, and like the watch maps it is nearly empty beyond the area.

## Names and numbers

- `topo25_<zone>`: from IGN's BD TOPO. `osm25_<country>`: from OpenStreetMap.
- Each map needs its own `family` number between 60001 and 64999; two maps with the same one swap colours on the watch.
  The interface gives the next free one from 63430. Partial maps add 500.

## Town names when zoomed out

A watch does not know which town matters most. A municipality with a larger one within 5 km (`REACH` in `sources/common.py`) is a `satellite`: its name appears from step 22 (about 1 km), the others from step 20. Cities over 40,000 people always keep theirs.
