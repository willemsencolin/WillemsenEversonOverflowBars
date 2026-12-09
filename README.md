# Gravel Bar Change on the Nooksack River

Code for Flood-Driven Changes in Gravel Bar Aerial Extent at Everson Overflow, Nooksack River by Colin Willemsen, which measures gravel bar area change on the Nooksack River near Everson, Washington, from Planet satellite imagery and relates it to river discharge.

**Note:** The bar shapefiles are too large for this repository and are available to download from Zenodo: [https://doi.org/10.5281/zenodo.24992651](https://doi.org/10.5281/zenodo.24992651).

## Datasets

- **Planet** PlanetScope imagery (3 m), used to select and map the bars. Imagery is not redistributed; the scenes used are listed in `data/raw/planet_filenames.txt`.
- **USGS** 15-minute discharge and stage at North Cedarville (12210700) and Everson (12211200), downloaded from the National Water Information System.
- **Bar shapefiles** (Zenodo): `LowFlowBarShapefiles`, `ModerateFlowBarShapefiles`, `UncertaintyTraces`, `BarNumbers`.

## Software

Image selection and analysis are in Python (`requirements.txt`). Bar mapping and area change are in ArcGIS Pro (`arcpy`). Set the Planet API key as an environment variable `export PL_API_KEY=your_key_here`.

## Code

### 1. Planet image selection (`scripts/discharge_filtered_planet.py`)

Searches Planet's Data API using `scripts/filter_with_geom.json` and keeps images acquired while Everson discharge was inside a chosen range, using the USGS 15-minute reading nearest each acquisition time.

```
python scripts/discharge_filtered_planet.py --usgs-site 12211200 --q-low 36 --q-high 50
```

The 36 and 50 m³/s values are min and max discharge values I used for low flow. Outputs are `data/raw/planet_search_results.csv` and `data/processed/planet_images_discharge_<site>_<low>-<high>.csv`. Choosing the final images is manual and the scenes used are saved to `data/raw/planet_filenames.txt`.

### 2. Bar mapping in ArcGIS Pro (`scripts/arcgis/`)

Bars were traced by hand on each chosen image, plus 10 repeat traces of one reference bar per quality class to measure tracing error. The traces are the Zenodo shapefiles. Before running the scripts, download the shapefile zips from Zenodo and unzip them directly into `data/raw/` so that files such as `data/raw/LowFlowBarShapefiles.shp` exist. The scripts below run in order in the ArcGIS Pro Python command prompt from `scripts/arcgis/`; all paths and field names are in `config.py`.

- `01_image_quality_error.py` turns the scatter of the repeat traces into a boundary error (m) for each image quality class, saved to `data/processed/image_quality_error.json`. 
- `02_error_band.py` applies that error to every trace (see below), giving its area error and area range, and builds an error-band polygon along the bar-water boundary.
- `03_bar_area_change.py` compares the earlier and later trace of each bar for every period in `config.py` and writes area gained, lost and net change, with the uncertainty of the net change.

The attribute tables the notebook needs (`bararea_error_20261116.csv` and `moderate_bararea_20261123.csv`) are exported to CSV by hand.

#### A note about the error buffer (step `02`)

A traced bar outline has two kinds of edge. The **bar-water boundary** is where the river edge was judged by eye on the image, so it is uncertain. The rest of the outline (for example, where the bar meets a bank or another bar) is fixed and is not counted as uncertain. The error band is the uncertainty in area that comes from the bar-water boundary only.

1. **Boundary error.** Step `01` per image quality class q:
    ImageQualityError_m(q) = SD of the repeat trace areas / mean bar-water boundary length
2. **Boundary length.** For each trace, `BoundaryLen_m` = the trace's full perimeter (`TraceLen_m`) minus the length of the fixed edge (`RefLen_m`, taken from `BarNumbers`). This differs for every trace.
3. **Area error.** If the whole boundary were shifted by `ImageQualityError_m`, the area would change by about `ImageQualityError_m` × `BoundaryLen_m`. So:
   - `AreaLow_m2` = `TraceArea_m2` - `ImageQualityError_m` × `BoundaryLen_m` (boundary drawn too far out)
   - `AreaHigh_m2` = `TraceArea_m2` + `ImageQualityError_m` × `BoundaryLen_m` (boundary drawn too far in)
   - `ErrMag_m2` = `AreaHigh_m2` - `AreaLow_m2` = 2 × `ImageQualityError_m` × `BoundaryLen_m`, the full width of the range.
4. **Error-buffer polygon.** The same boundary line is buffered by `ImageQualityError_m` on both sides, so the band can be drawn on a map and checked by eye.

**In the notebook**, the ± error on a bar's area is `ErrMag_m2 / 2` (the distance from the traced area to `AreaLow_m2` or `AreaHigh_m2`). The same quality-class errors are used for the moderate-flow traces, which assumes they were traced with the same precision as the low-flow ones.

### 3. Analysis (`scripts/WillemsenSeniorThesisDataAnalysis.ipynb`)

Where the thesis figures are made from the data and where the antecedent discharge and excess volume frameworks are developed. It reads the exported bar tables from `data/raw/`, adds USGS discharge and stage, and writes figures to `figures/`. Settings are in the first cell.

## Notes

- Steps that are manual (choosing images, assigning quality, tracing bars, exporting tables) cannot be re-run from this repository.
- The thesis calls higher-discharge images "moderate flow". The `HighFlowType` field in the exported tables keeps its original name.
