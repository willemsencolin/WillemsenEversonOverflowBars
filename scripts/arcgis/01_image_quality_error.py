"""
Step 1 - ImageQualityError: how far the traced bar-water boundary typically sits from
its true position, per ImageQuality class.

For each ImageQuality class (Good / Medium / Poor) in UncertaintyTraces:
    1. SD of Shape_Area across all traces in that class
    2. Mean boundary length = mean( Shape_Length(trace) - Shape_Length(reference bar) )
    3. ImageQualityError = SD of area / mean boundary length   (m^2 / m = m)

Outputs
    results/image_quality_error.json   the three ImageQualityError values (read by script 02)
    UncertaintyTraces_ErrorBuffer      copy of the uncertainty traces with the error fields
                                       (TraceArea_m2, ErrMag_m2, AreaLow_m2, AreaHigh_m2, ...)

Paths, field names and settings are in config.py.
Run in ArcGIS Pro (Python window, notebook or the ArcGIS Pro python.exe).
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
from gravelbar_utils import (bar_key, create_fc_leading_fields, find_field, log, norm_quality,
                             read_reference, save_json, warn)


def sd(values):
    if len(values) < 2 and config.SAMPLE_SD:
        return float("nan")
    return statistics.stdev(values) if config.SAMPLE_SD else statistics.pstdev(values)


def collect_by_quality():
    """{quality: {'areas': [...], 'lengths': [...]}} for all uncertainty traces."""
    traces_fc = str(config.UNCERTAINTY_TRACES_FC)
    quality_field = find_field(traces_fc, config.QUALITY_FIELD)
    data = {}
    with arcpy.da.SearchCursor(traces_fc, [quality_field, "SHAPE@AREA", "SHAPE@LENGTH"]) as cur:
        for quality, area, length in cur:
            if quality is None:
                continue
            d = data.setdefault(norm_quality(quality), {"areas": [], "lengths": []})
            d["areas"].append(area)
            d["lengths"].append(length)
    return data


def reference_length():
    lens, _ = read_reference(config.REFERENCE_BARS_FC, config.BAR_FIELD, want_geometry=False)
    key = bar_key(config.UNCERTAINTY_REF_BAR)
    if key not in lens:
        raise ValueError("No feature with {} = {} found in {}".format(
            config.BAR_FIELD, config.UNCERTAINTY_REF_BAR, config.REFERENCE_BARS_FC))
    return lens[key]


def calculate():
    """Return (reference length, {quality: stats dict}) and print every step."""
    ref_len = reference_length()
    log("Reference bar ({} {}) Shape_Length = {:.3f} m".format(
        config.BAR_FIELD, config.UNCERTAINTY_REF_BAR, ref_len))

    data = collect_by_quality()
    unexpected = set(data) - set(config.QUALITIES)
    if unexpected:
        warn("Unexpected {} values found (also reported): {}".format(
            config.QUALITY_FIELD, sorted(unexpected)))

    results = {}
    for q in config.QUALITIES + sorted(unexpected):
        if q not in data:
            warn("No traces found for {} = {}".format(config.QUALITY_FIELD, q))
            continue
        areas, lengths = data[q]["areas"], data[q]["lengths"]

        sd_area = sd(areas)                                      # step 1
        diffs = [L - ref_len for L in lengths]                   # step 2
        mean_len = statistics.mean(diffs)
        error = sd_area / mean_len if mean_len else float("nan")  # step 3
        results[q] = {"n": len(areas), "sd_area_m2": sd_area,
                      "mean_boundary_len_m": mean_len, "image_quality_error_m": error}

        log("")
        log("=" * 60)
        log("{} = {}   (n = {} traces)".format(config.QUALITY_FIELD, q, len(areas)))
        log("=" * 60)
        if config.VERBOSE_LOG:
            log("Shape_Area of each trace (m^2):")
            for i, a in enumerate(areas, 1):
                log("    trace {:>3}: {:,.3f}".format(i, a))
        log("Mean Shape_Area                  : {:,.3f} m^2".format(statistics.mean(areas)))
        log("SD of Shape_Area ({:<10})    : {:,.3f} m^2".format(
            "sample" if config.SAMPLE_SD else "population", sd_area))
        if config.VERBOSE_LOG:
            log("Trace Shape_Length minus reference ({:,.3f} m):".format(ref_len))
            for i, (L, d) in enumerate(zip(lengths, diffs), 1):
                log("    trace {:>3}: {:,.3f} - {:,.3f} = {:,.3f}".format(i, L, ref_len, d))
        log("Mean Shape_Length of traces     : {:,.3f} m".format(statistics.mean(lengths)))
        log("Mean bar-water boundary length  : {:,.3f} m".format(mean_len))
        log("ImageQualityError (SD area / mean boundary length): {:,.4f} m".format(error))

    log("")
    header = "{:<8} {:>4} {:>16} {:>18} {:>22}".format(
        "Quality", "n", "SD Area (m^2)", "Mean Length (m)", "ImageQualityError (m)")
    log(header)
    log("-" * len(header))
    for q, r in results.items():
        log("{:<8} {:>4} {:>16.3f} {:>18.3f} {:>22.4f}".format(
            q, r["n"], r["sd_area_m2"], r["mean_boundary_len_m"], r["image_quality_error_m"]))
    return ref_len, results


def build_error_fc(ref_len, results):
    """Copy of UncertaintyTraces with the error fields first in the attribute table."""
    traces_fc, out_fc = str(config.UNCERTAINTY_TRACES_FC), str(config.UNCERTAINTY_OUT_FC)
    sr = arcpy.Describe(traces_fc).spatialReference
    arcpy.env.overwriteOutput = True
    attr = create_fc_leading_fields(out_fc, traces_fc, "POLYGON", sr, config.ERROR_FIELDS)
    quality_idx = attr.index(find_field(traces_fc, config.QUALITY_FIELD)) + 3

    error_by_q = {q: r["image_quality_error_m"] for q, r in results.items()}
    leading = [name for name, _ in config.ERROR_FIELDS]
    written = unmatched = 0
    with arcpy.da.SearchCursor(traces_fc, ["SHAPE@", "SHAPE@LENGTH", "SHAPE@AREA"] + attr) as src, \
         arcpy.da.InsertCursor(out_fc, ["SHAPE@"] + leading + attr) as dst:
        for row in src:
            geom, trace_len, trace_area = row[0], row[1], row[2]
            err = error_by_q.get(norm_quality(row[quality_idx]))
            if err is None:
                vals = dict.fromkeys(leading)            # kept, but error fields stay empty
                vals[config.TRACE_AREA] = trace_area
                unmatched += 1
            else:
                boundary_len = trace_len - ref_len
                half = err * boundary_len
                vals = {config.TRACE_AREA: trace_area,
                        config.ERR_MAG: config.BUFFER_MULTIPLIER * half,
                        config.AREA_LOW: trace_area - half,
                        config.AREA_HIGH: trace_area + half,
                        config.IQ_ERROR: err,
                        config.BOUNDARY_LEN: boundary_len,
                        config.TRACE_LEN: trace_len,
                        config.REF_LEN: ref_len,
                        config.GEOM_LEN: None,           # only measured in script 02
                        config.AREA_DIFF: (trace_area + half) - (trace_area - half)}
            dst.insertRow([geom] + [vals[n] for n in leading] + list(row[3:]))
            written += 1
    log("")
    log("Wrote {}  ({} traces, {} without an ImageQualityError)".format(out_fc, written, unmatched))


def main():
    ref_len, results = calculate()
    if not results:
        warn("No results: no traces matched the {} values {}.".format(
            config.QUALITY_FIELD, config.QUALITIES))
        return
    save_json(config.ERROR_JSON, {
        "description": "ImageQualityError (m) = SD of trace area / mean bar-water boundary length",
        "reference_bar": config.UNCERTAINTY_REF_BAR,
        "reference_length_m": ref_len,
        "sample_sd": config.SAMPLE_SD,
        "image_quality_error_m": {q: r["image_quality_error_m"] for q, r in results.items()},
        "per_quality": results,
    })
    log("Saved {}".format(config.ERROR_JSON))
    build_error_fc(ref_len, results)


if __name__ == "__main__":
    main()
