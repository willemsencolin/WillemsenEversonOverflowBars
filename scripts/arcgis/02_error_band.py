"""
Step 2 - Error-band polygons for traced bars (low-flow and moderate-flow sets).

For every traced bar polygon:
    ImageQualityError_m = value for that trace's ImageQuality (from script 01; NOT recalculated)
    BoundaryLen_m       = Shape_Length(trace) - Shape_Length(same BarNumber in the reference bars)
    ErrMag_m2           = 2 x ImageQualityError_m x BoundaryLen_m
    AreaLow_m2          = TraceArea_m2 - ImageQualityError_m x BoundaryLen_m
    AreaHigh_m2         = TraceArea_m2 + ImageQualityError_m x BoundaryLen_m

The output polygon is the bar-water boundary line of the trace buffered by
ImageQualityError_m on both sides. The boundary line is the trace outline with the part
that coincides with the reference bar line removed. All input attributes are kept; the
new fields come FIRST in the attribute table (TraceArea_m2, ErrMag_m2, AreaLow_m2,
AreaHigh_m2, then the supporting values). See config.py for the full field list.

Usage (ArcGIS Pro python.exe, from this folder):
    python 02_error_band.py              # every set in config.RUN_SETS
    python 02_error_band.py moderateflow     # one set from config.TRACE_SETS
"""
import os
import statistics
import sys

import arcpy

try:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
except NameError:               # running in a notebook cell: put this folder on sys.path yourself
    pass

import config
from gravelbar_utils import (bar_key, create_fc_leading_fields, find_field, load_json, log,
                             norm_quality, read_reference, warn)


def load_image_quality_error():
    """{quality: ImageQualityError_m}: script 01's json, else the config fallback."""
    if os.path.exists(str(config.ERROR_JSON)):
        values = load_json(config.ERROR_JSON)["image_quality_error_m"]
        log("ImageQualityError read from {}".format(config.ERROR_JSON))
    else:
        values = config.IMAGE_QUALITY_ERROR_FALLBACK
        warn("{} not found (run script 01 first); using IMAGE_QUALITY_ERROR_FALLBACK from config."
             .format(config.ERROR_JSON))
    values = {norm_quality(q): v for q, v in values.items()}
    log("ImageQualityError applied (m): {}".format(values))
    return values


def build(set_name, image_quality_error, ref_len, ref_geom):
    traces_fc = str(config.TRACE_SETS[set_name]["traces"])
    out_fc = str(config.TRACE_SETS[set_name]["error_band"])
    log("")
    log("#" * 70)
    log("Trace set '{}': {}  ->  {}".format(set_name, traces_fc, out_fc))
    log("#" * 70)

    sr = arcpy.Describe(traces_fc).spatialReference
    unit = (sr.linearUnitName or "").lower()
    if unit and "meter" not in unit and "metre" not in unit:
        warn("Linear unit is '{}', not meters; _m/_m2 field values are in that unit.".format(
            sr.linearUnitName))

    bar_field = find_field(traces_fc, config.BAR_FIELD)
    quality_field = find_field(traces_fc, config.QUALITY_FIELD, required=False)
    has_quality = quality_field is not None
    if not has_quality:
        if not config.DEFAULT_QUALITY:
            raise ValueError("Field '{}' not in {} and DEFAULT_QUALITY is not set in config.py."
                             .format(config.QUALITY_FIELD, traces_fc))
        warn("No '{}' field: using DEFAULT_QUALITY = {} for every trace.".format(
            config.QUALITY_FIELD, config.DEFAULT_QUALITY))

    arcpy.env.overwriteOutput = True
    attr = create_fc_leading_fields(out_fc, traces_fc, "POLYGON", sr, config.ERROR_FIELDS)
    leading = [name for name, _ in config.ERROR_FIELDS]
    bar_idx = attr.index(bar_field) + 3
    quality_idx = attr.index(quality_field) + 3 if has_quality else None

    written = skipped = 0
    summary = {}      # bar -> [(boundary_len, err, geom_len), ...]
    with arcpy.da.SearchCursor(traces_fc, ["SHAPE@", "SHAPE@LENGTH", "SHAPE@AREA"] + attr) as src, \
         arcpy.da.InsertCursor(out_fc, ["SHAPE@"] + leading + attr) as dst:
        for row in src:
            trace_geom, trace_len, trace_area = row[0], row[1], row[2]
            bar = bar_key(row[bar_idx])
            quality = norm_quality(row[quality_idx]) if has_quality else None
            if quality is None and config.DEFAULT_QUALITY:
                quality = norm_quality(config.DEFAULT_QUALITY)

            if trace_geom is None or bar not in ref_len or quality not in image_quality_error:
                warn("Skipping trace (bar={}, quality={}): missing geometry, reference bar or "
                     "ImageQualityError.".format(row[bar_idx], quality))
                skipped += 1
                continue

            err = image_quality_error[quality]
            ref_length = ref_len[bar]
            boundary_len = trace_len - ref_length
            half = err * boundary_len

            # boundary line = trace outline minus the part shared with the reference bar
            remaining = trace_geom.boundary().difference(ref_geom[bar].buffer(config.SNAP_TOL))
            if remaining is None or remaining.length == 0:
                warn("Skipping trace (bar={}, quality={}): no boundary left after removing the "
                     "reference edge. Try a larger SNAP_TOL.".format(row[bar_idx], quality))
                skipped += 1
                continue
            band = remaining.buffer(err)
            geom_len = remaining.length

            vals = {config.TRACE_AREA: trace_area,
                    config.ERR_MAG: config.BUFFER_MULTIPLIER * half,
                    config.AREA_LOW: trace_area - half,
                    config.AREA_HIGH: trace_area + half,
                    config.IQ_ERROR: err,
                    config.BOUNDARY_LEN: boundary_len,
                    config.TRACE_LEN: trace_len,
                    config.REF_LEN: ref_length,
                    config.GEOM_LEN: geom_len,
                    config.AREA_DIFF: (trace_area + half) - (trace_area - half)}
            dst.insertRow([band] + [vals[n] for n in leading] + list(row[3:]))
            written += 1
            summary.setdefault(bar, []).append((boundary_len, err, geom_len))

    log("")
    log("Wrote {} band polygons to {}  ({} skipped)".format(written, out_fc, skipped))
    log("")
    header = "{:<5} {:>4} {:>20} {:>14} {:>20}".format(
        config.BAR_FIELD[:5], "n", "Mean " + config.BOUNDARY_LEN, "Mean error (m)", "Mean " + config.GEOM_LEN)
    log(header)
    log("-" * len(header))
    for bar in sorted(summary):
        v = summary[bar]
        log("{:<5} {:>4} {:>20,.3f} {:>14.4f} {:>20,.3f}".format(
            bar, len(v), statistics.mean(x[0] for x in v),
            statistics.mean(x[1] for x in v), statistics.mean(x[2] for x in v)))
    log("")
    log("Check: {0} (line actually buffered) should be close to {1} (length by subtraction). "
        "A large gap means the trace edge does not coincide with the reference bar edge: "
        "adjust SNAP_TOL or inspect those traces.".format(config.GEOM_LEN, config.BOUNDARY_LEN))


def main(set_names=None):
    set_names = set_names or config.RUN_SETS
    unknown = [s for s in set_names if s not in config.TRACE_SETS]
    if unknown:
        raise ValueError("Unknown trace set(s) {}. Defined in config.TRACE_SETS: {}".format(
            unknown, list(config.TRACE_SETS)))

    image_quality_error = load_image_quality_error()
    ref_len, ref_geom = read_reference(config.REFERENCE_BARS_FC, config.BAR_FIELD)
    log("Reference Shape_Length per {}: {}".format(
        config.BAR_FIELD, {k: round(v, 3) for k, v in sorted(ref_len.items())}))
    for name in set_names:
        build(name, image_quality_error, ref_len, ref_geom)


if __name__ == "__main__":
    main(sys.argv[1:] or None)
