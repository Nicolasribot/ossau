<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/logo/logo-dark.svg">
  <img src="docs/logo/logo.svg" width="510" alt="Ossau: topographic maps for your watch and beyond">
</picture>

**Make your own topographic maps for Garmin watches and for the web, from open data, in the spirit of the French 1:25 000 maps.**

**Made with AI**

All the code and documentation of Ossau were written by Claude, Anthropic's AI model. 
The code has not been reviewed line by line by a human. Read it before relying on it, and please report what looks wrong.

The libraries and fonts included (MapLibre, PMTiles, Source Sans 3) are the work of their own authors.

**Usage**

Choose an area, choose a style, press *Build*: the tool downloads the data it needs and gives you one `.img` file to copy to your watch, or a [web map](#web-maps-and-their-viewer) with its viewer. No GIS knowledge needed, and everything runs on your own computer.

![The interface, with a preview of Bagnères-de-Luchon](docs/images/interface.jpg)

*The interface, with a preview around Bagnères-de-Luchon, in the Pyrenees.*

**On the watch**, a fēnix 9 Pro (click a photo to enlarge it):

| <img src="docs/images/watch_luchon.jpg" width="200" alt="Luchon in the Topo 25 style, on a Garmin fēnix 9 Pro"> | <img src="docs/images/watch_cham.jpeg" width="200" alt="Chamonix in the Ski touring style, on a Garmin fēnix 9 Pro"> | <img src="docs/images/watch_ax_3domaines.jpeg" width="200" alt="Ax 3 Domaines in the Ski touring style, on a Garmin fēnix 9 Pro"> | <img src="docs/images/watch_tlse.jpeg" width="200" alt="South of Toulouse in the Plan style, on a Garmin fēnix 9 Pro"> |
|:---:|:---:|:---:|:---:|
| **Luchon**<br>Topo 25, 2 km | **Chamonix**<br>Ski touring, 800 m | **Ax 3 Domaines**<br>Ski touring, 800 m | **South of Toulouse**<br>Plan, 200 m |

The watch in the logo shows the real contours of the [Pic du Midi d'Ossau](https://en.wikipedia.org/wiki/Pic_du_Midi_d%27Ossau), in the Pyrenees, drawn from the same open data as the maps.

## Thank you, IGN

These maps exist because of the people of [IGN](https://www.ign.fr), the French national mapping agency. Two things are theirs:

- **The model.** The 1:25 000 map is a masterpiece of clarity, refined by generations of surveyors and cartographers. Our main style only tries to follow its spirit on a screen 3 cm wide. The *Plan* styles owe their colours to the Plan IGN, whose style IGN publishes too.
- **The data.** The roads, paths, streams, woods, hamlets and ski lifts of the whole country are in **BD TOPO**, and the shape of the ground is in **RGE ALTI**. IGN gives both to everyone under an open licence.

This project is independent: it is neither made nor endorsed by IGN or Garmin. It contains no image of IGN's maps. 
Everything is redrawn from open data.

Thank you as well to the contributors of [OpenStreetMap](https://www.openstreetmap.org), who map the rest of the world, and to the authors of [mkgmap](https://www.mkgmap.org.uk), which writes the Garmin files.

## How it works

1. **Fetch and read the data**: BD TOPO or OpenStreetMap for the objects, an elevation model for the relief.
2. **Sort the objects** into about 90 kinds: path, track, spring, hut, scree... The same list for every source.
3. **Draw them with a style**: colours, widths, symbols, and the scales at which each one appears. Contours, cliffs and steep slopes are computed from the elevation model.
4. **Pack everything** into one file for the watch, tile by tile.

Data and style are separate, so **the same style works with any source**. Here is the same place drawn from both, with exactly the same style:

![Luchon drawn from BD TOPO on the left, from OpenStreetMap on the right](docs/images/bdtopo_vs_osm.jpg)

The two are very close. In the mountains, BD TOPO knows more streams, springs, place names and local walking routes. OpenStreetMap covers the whole world, and sometimes has newer paths. Top: close up. Bottom: zoomed out, where built-up areas replace the houses and most details step aside.

## The styles

![Three styles: topo25, mtb and ski](docs/images/styles.jpg)

| Style | Made for |
|---|---|
| **Topo 25** (`topo25`) | Everyday use, close to the current French 1:25 000 look |
| **Mountain bike** (`mtb`) | Paths and tracks stand out in colour, even zoomed out |
| **Ski touring** (`ski`) | Slopes over 30, 35, 40 and 45° in colour; lifts and huts in front |
| **Plan** (`plan`) | A pale, quiet map in the spirit of IGN's online *Plan*: easy to read at a glance |
| **Plan ski touring** (`plan_ski`) | The same with slopes, which stand out best on this one |
| **Topo 25 classic** (`topo25_classic`) | The colours of the older paper sheets |
| **Light** (`light`) | Fewer objects and a smaller file |

![Plan above, Plan ski touring below, close up and zoomed out](docs/images/plan.jpg)

*Plan, and Plan ski touring below; close up and zoomed out.*

> **Ski touring:** the slope colours are computed, and slightly smoothed. They do not show the flat ground that an avalanche can reach below a slope. When zoomed out, small steep spots are left out: choose your line close up. They never replace the avalanche bulletin and your own eyes.

*The styles are made for large scales (zoomed in). If you zoom out, they no longer follow IGN's.*

## Installing

Made and tested on a Mac. It should run on Linux too, but this has hardly been tested. On Windows, WSL may work (not tested).

1. Install **Python** (3.10 or newer) and **Java**: on a Mac, `brew install python` and `brew install --cask temurin`.
2. Download or clone **this folder**.
3. In a Terminal, from this folder: `./ossau ui`

That is all. The Python packages install themselves on the first start, in the folder `venv/`. The first download also brings [mkgmap](https://www.mkgmap.org.uk).

The data goes to the folder `data/`. To put it on another disk, copy `config.example.json` to `config.json` and change `library`.

## The data

**You do not have to look for it.** Once your area is drawn, the *Data* part of the interface lists what it needs, what is already on your computer, and the size of the rest. One button downloads it, checks it and prepares it. You can stop at any time: the next download carries on from there.

### In France

| What | From | By |
|---|---|---|
| **BD TOPO**: paths, roads, streams, woods, names... | [IGN](https://cartes.gouv.fr) | department |
| **RGE ALTI**, 5 m: the relief | [IGN](https://cartes.gouv.fr) | department |
| **OpenStreetMap**: GR trails, scree and bare rock, which BD TOPO lacks | [Geofabrik](https://download.geofabrik.de) | region |

Haute-Garonne, for example, is a download of about 1.2 GB, and takes about 4 GB once unpacked.

### Elsewhere in the world

| What | From |
|---|---|
| **OpenStreetMap**: all the objects | [Geofabrik](https://download.geofabrik.de), by country or region |
| **Heights** | [Mapterhorn](https://mapterhorn.com), which gathers open elevation models of the whole world |

![Andorra, from OpenStreetMap and downloaded heights](docs/images/andorra.jpg)

*Andorra, close up and zoomed out, with the same style as the French maps.*

The quality of the contours depends on the country: fine models in many of them, a 30 m model elsewhere. That one also sees the top of trees and buildings.

Please go easy on these servers: they are free, and Geofabrik slows down or blocks those who download too much. The tool keeps every file, asks for one at a time, and stops when a server refuses. If you make many maps in a country, choose its extract once instead of one for each region.

### Your own files

**One department of BD TOPO**, if IGN's server is slow or if you already have it: download the GPKG archive in Lambert-93 from [IGN](https://cartes.gouv.fr) or a mirror such as [data.cquest.org](https://data.cquest.org), unpack it, and put the folder as it is in `data/bdtopo/`. No need to rename anything: Ossau finds the file by the department code in its name, such as `D031`. If something in there cannot be used, the *Data* part of the interface says why.

**The whole of France, or data kept elsewhere**: give the paths in `config.json`. They are always used first, and nothing is downloaded in their place:

```json
{
  "library": "data",
  "data": {
    "bdtopo_france": "/Volumes/disk/BDTOPO_FXX",
    "osm_france": "/Volumes/disk/france.osm.pbf",
    "dem_france": "/Volumes/disk/rge_alti_5m.tif"
  }
}
```

You can also use a better elevation model than Mapterhorn's for a country: see the [technical notes](docs/technical.md#adding-a-country-with-your-own-files).

## Making a map

```bash
./ossau ui
```

The interface opens in your browser. Keep the Terminal window open while you use it.

1. **Start from *New map***, or choose an example such as `luchon_topo25` at the top left.
2. **Draw area**, then draw your own on the map. It is made of whole tiles of about 17 × 15 km; the panel gives a first idea of the size and time.
3. **Data**: press *Download* if something is missing. Outside France, the tool proposes the right OpenStreetMap extract.
4. **Choose a legend** (the style). You can switch any object on or off, or click its name to change its look.
5. **Preview**: 5 km close up, or 20 km when zoomed out. It uses the real data. *Watch view* shows the round screen.
6. **Save as**, with a name of your own. The maps and styles you started from stay as they are.
7. **Build for the watch**, and watch the tiles go by. You can stop and start again: finished tiles are kept.

The file is in `output/`; *Finished maps* shows it.

As an idea of the time: one tile takes about half a minute. The south-west quarter of France (626 tiles, 1.3 GB) took 30 minutes on a recent Mac.

## Web maps and their viewer

The same area can also become a web map, to explore on a big screen, publish, or use in your own application. Choose **For: the web, all styles**, then *Build for the web*. Then *Finished maps* and *Open* show it in your browser:

![The viewer, with the same place in Topo 25, Plan, Ski touring and Mountain bike](docs/images/web.jpg)

*One map, four of its seven styles: Topo 25, Plan, Ski touring, Mountain bike.*

**Change style from the list at the top left**: the map is redrawn at once, at the same place. The map holds all the objects, and each style picks what it shows, so there is nothing to build again.

The result is a folder, `output/NAME_web/`, with everything inside: the vector tiles in one [PMTiles](https://docs.protomaps.com/pmtiles/) file, the styles for [MapLibre](https://maplibre.org), the symbols, the fonts and the viewer. To publish it, copy the folder to a web server such as nginx or Apache: no other program is needed.

In a Terminal:

```bash
./ossau build luchon_plan --web
```

To use the tiles in your own page or application, see the [technical notes](docs/technical.md#vector-tiles).

## Copying it to the watch

On a Mac, the easiest way is [Terento](https://terento.app), a free and open-source app made for Garmin maps (Apple Silicon Macs): import your `.img` file, and it copies it to the watch.

You can also copy the file yourself into the watch's `Garmin` folder; on a Mac, this needs an app such as [OpenMTP](https://openmtp.ganeshrvel.com).

Then turn the map on in the map settings of the watch, and turn off the others that cover the same area.

**Please be careful.** Custom maps are not supported by Garmin, and you use them at your own risk. During the development, a watch went into a restart loop after five maps had been copied at once, and only a factory reset brought it back. The cause was never found: the same kinds of maps, copied one at a time, then worked well. So:

- **Make a backup** of the watch first, in Garmin Connect or Garmin Express.
- Copy **one new map at a time**, and wait until the copy is really finished.
- Close the copying app and wait 10 seconds before you unplug.
- **Restart the watch** after a new map, at home rather than on a mountain.
- Keep Garmin's own map on the watch, and do not rely on one device alone.

If the watch keeps restarting, it opens a recovery menu by itself after a few tries. *Connect to Computer* lets you delete the map.

## Limits

- **No routing**: the maps show paths and roads, but the watch cannot compute a route on them.
- **BD TOPO stops at the border**: beyond it, the map is nearly empty.
- **Tested on one watch**, a fēnix 9 Pro 47 mm. Other Garmin watches with maps should be able to read them.
- The preview is close to the watch, not identical: label places and colours differ a little.

## Going further

The [technical notes](docs/technical.md) explain the commands, how to make a style, use your own data or a background to compare with, and how the code is organised.

## Licences

The code is under the [MIT licence](LICENSE): use it, change it and share it freely. The data has its own licences:

| Data | Owner | Licence |
|---|---|---|
| BD TOPO, RGE ALTI | IGN | Licence Ouverte / Open Licence (Etalab) |
| OpenStreetMap | OpenStreetMap contributors | ODbL |
| Mapterhorn heights | many national agencies, and Copernicus | open licences, [listed there](https://mapterhorn.com/attribution) |

The credits are written into each map. If you share a map, keep them, and respect these licences.

IGN's scanned maps (SCAN 25) are **not** open data. The interface can show your own copy in the background, to compare; never publish it, nor screenshots of it.

The interface and the web maps use [MapLibre GL JS](https://maplibre.org) and [PMTiles](https://github.com/protomaps/PMTiles) (BSD licences), and the font Source Sans 3 (SIL Open Font Licence). Vector tiles are cut by [tippecanoe](https://github.com/felt/tippecanoe) (BSD licence). SCAN 25, BD TOPO and RGE ALTI are trademarks of IGN; Garmin and fēnix are trademarks of Garmin.
