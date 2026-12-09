"""
Shared settings for the ArcGIS Pro scripts.

The scripts import this file. Every path, field name and tunable value lives here, and all
paths are built from REPO_ROOT, so the repository can be cloned anywhere and nothing needs
editing to start. Change a value here to point at different data or rename a field.
"""
from pathlib import Path

# ----------------------------------------------------------------------------
# REPOSITORY LAYOUT
#   data/raw/        input layers downloaded from Zenodo (not committed)
#   data/processed/  results geodatabase, json and csv hand-off files
# ----------------------------------------------------------------------------
HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent
DATA_RAW = REPO_ROOT / "data" / "raw"
DATA_PROCESSED = REPO_ROOT / "data" / "processed"

# ----------------------------------------------------------------------------
# INPUT LAYERS (data/raw)
# If your layers are in a geodatabase instead, point at them like
#   DATA_RAW / "MyData.gdb" / "LowFlowBarShapefiles"
# ----------------------------------------------------------------------------
# Repeat traces of one bar at known image quality (used to measure tracing error)
UNCERTAINTY_TRACES_FC = DATA_RAW / "UncertaintyTraces.shp"
# Bar reference lines: bars 0-8 (the edge each trace shares with the bank) plus bar 10, the
# ORIGINAL unsplit bar that the uncertainty traces outline
REFERENCE_BARS_FC = DATA_RAW / "BarNumbers.shp"
UNCERTAINTY_REF_BAR = 10          # BarNumber of the original bar in REFERENCE_BARS_FC

# ----------------------------------------------------------------------------
# OUTPUTS (data/processed). Outputs go in a file geodatabase, which is created
# automatically, because the new field names are longer than a shapefile allows
# (10 characters).
# ----------------------------------------------------------------------------
RESULTS_GDB = DATA_PROCESSED / "gravelbar_results.gdb"
UNCERTAINTY_OUT_FC = RESULTS_GDB / "UncertaintyTraces_ErrorBuffer"
ERROR_JSON = DATA_PROCESSED / "image_quality_error.json"   # written by 01, read by 02

# ----------------------------------------------------------------------------
# TRACE SETS: one entry per group of bar traces.
#   traces        input layer of traced bar polygons (data/raw)
#   error_band    error-band layer written by 02 and read by 03
#   change_prefix name prefix of the change layers written by 03
#   periods       {PeriodID: (start ImageDate, end ImageDate)}. The ID is part of the output
#                 name and is stored in the PeriodID field, so keep an ID attached to its
#                 dates. To add a period, add a new ID; existing ones are left alone
#                 (SKIP_EXISTING).
# ----------------------------------------------------------------------------
TRACE_SETS = {
    "lowflow": {
        "traces": DATA_RAW / "LowFlowBarShapefiles.shp",
        "error_band": RESULTS_GDB / "LowFlow_ErrorBand",
        "change_prefix": "LowFlowAreaChange",
        "periods": {
            1: ("2019-11-06", "2020-04-09"),
            2: ("2021-09-25", "2022-02-25"),
            3: ("2025-10-13", "2026-03-02"),
        },
    },
    "moderateflow": {
        "traces": DATA_RAW / "ModerateFlowBarShapefiles.shp",
        "error_band": RESULTS_GDB / "ModerateFlow_ErrorBand",
        "change_prefix": "ModerateFlowAreaChange",
        "periods": {
            1: ("2019-10-26", "2020-05-07"),
            2: ("2021-11-08", "2022-06-26"),
            3: ("2025-11-08", "2026-01-17"),

        },
    },
}
RUN_SETS = ["lowflow", "moderateflow"]     # sets processed by default by scripts 02 and 03

# ----------------------------------------------------------------------------
# INPUT FIELD NAMES (as they appear in the traced-bar tables). Shapefiles cut field
# names to 10 characters; the scripts also accept the cut name ("ImageQuali").
# ----------------------------------------------------------------------------
QUALITY_FIELD = "ImageQuality"
BAR_FIELD = "BarNumber"
DATE_FIELD = "ImageDate"
QUALITIES = ["Good", "Medium", "Poor"]

# ----------------------------------------------------------------------------
# OUTPUT FIELD NAMES of the error layers, in attribute-table order (first = leftmost).
# The area results come first; supporting lengths follow; the original trace
# attributes come after all of these.
# ----------------------------------------------------------------------------
TRACE_AREA = "TraceArea_m2"             # area of the traced bar polygon (Shape_Area of the trace)
ERR_MAG = "ErrMag_m2"                   # total error area: 2 x ImageQualityError x BoundaryLen
AREA_LOW = "AreaLow_m2"                 # TraceArea - ImageQualityError x BoundaryLen
AREA_HIGH = "AreaHigh_m2"               # TraceArea + ImageQualityError x BoundaryLen
IQ_ERROR = "ImageQualityError_m"        # boundary position error for the trace's ImageQuality (was Err_m)
BOUNDARY_LEN = "BoundaryLen_m"          # trace Shape_Length - reference bar length
TRACE_LEN = "TraceLen_m"                # Shape_Length (perimeter) of the trace
REF_LEN = "RefLen_m"                    # Shape_Length of that bar number in REFERENCE_BARS_FC
GEOM_LEN = "GeomLen_m"                  # length of the boundary line actually buffered (check value)
AREA_DIFF = "AreaDiff_m2"               # AreaHigh - AreaLow (always equals ErrMag_m2)

# (field name, alias shown in the attribute table)
ERROR_FIELDS = [
    (TRACE_AREA, "Trace area (m2)"),
    (ERR_MAG, "Error magnitude (m2)"),
    (AREA_LOW, "Area low (m2)"),
    (AREA_HIGH, "Area high (m2)"),
    (IQ_ERROR, "Image quality error (m)"),
    (BOUNDARY_LEN, "Bar-water boundary length (m)"),
    (TRACE_LEN, "Trace perimeter (m)"),
    (REF_LEN, "Reference bar length (m)"),
    (GEOM_LEN, "Buffered boundary length (m)"),
    (AREA_DIFF, "Area high minus low (m2)"),
]

# ----------------------------------------------------------------------------
# METHOD SETTINGS
# ----------------------------------------------------------------------------
SAMPLE_SD = True          # True = sample SD (n-1); False = population SD (n)
BUFFER_MULTIPLIER = 2     # ErrMag = 2 x ImageQualityError x BoundaryLen (error either side)
SNAP_TOL = 0.5            # map units: trace edge within this of the reference edge = shared edge
DEFAULT_QUALITY = None    # fallback ImageQuality for traces with none (None = skip those traces)
VERBOSE_LOG = True        # print every trace's area/length in 01_image_quality_error.py

# Used by 02_error_band.py only if ERROR_JSON (written by script 01) is missing.
# Values from the published run, rounded to 4 decimals.
IMAGE_QUALITY_ERROR_FALLBACK = {"Good": 0.4716, "Medium": 0.5787, "Poor": 0.5326}

# ----------------------------------------------------------------------------
# BAR AREA CHANGE SETTINGS (03_bar_area_change.py)
# ----------------------------------------------------------------------------
SKIP_EXISTING = True      # skip a period whose output layer already exists (False = rebuild all)
USE_ERROR_BAND = True     # add NetUncert_m2 / NetExceedsErr from the error-band layers
ADD_TO_MAP = True         # add each new change layer to the open ArcGIS Pro map and colour it by ChangeType
CHANGE_COLORS = {"Gain": [0, 112, 255, 255], "Loss": [230, 0, 0, 255]}   # RGBA: Gain blue, Loss red
MIN_AREA_M2 = 0.0         # drop change polygons smaller than this (slivers)
DATE_FORMATS = ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%Y%m%d", "%d-%b-%Y",
                "%Y-%m-%d %H:%M:%S", "%m/%d/%Y %H:%M:%S")
