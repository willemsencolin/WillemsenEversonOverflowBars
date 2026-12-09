"""
Step 3 - Bar area change polygons for chosen periods (low-flow and moderate-flow trace sets).

For each period (start ImageDate, end ImageDate) and each BarNumber that has a trace on
both dates:
    GAIN polygon = end trace minus start trace   (area added to the bar)
    LOSS polygon = start trace minus end trace   (area removed from the bar)
    NetChange_m2 = Shape_Area(end trace) - Shape_Area(start trace)

Only the two dates of a period are compared; traces from dates in between are ignored.
Each period is written to its own layer in the results geodatabase, named
    <change_prefix>_P<PeriodID>_<startYYYYMMDD>_<endYYYYMMDD>
e.g. LowFlowAreaChange_P1_20191106_20200409.

If the set's error-band layer exists (script 02) the half-width error of each trace
(ImageQualityError_m x BoundaryLen_m) is combined in quadrature into NetUncert_m2, and
NetExceedsErr says whether |net change| is larger than that uncertainty. Quadrature
assumes the errors of the two traces are independent.

Periods, paths and settings are in config.py (TRACE_SETS). To add a period, add a new
PeriodID there; with SKIP_EXISTING = True only the new period is built.

Usage (ArcGIS Pro python.exe, from this folder):
    python 03_bar_area_change.py              # every set in config.RUN_SETS
    python 03_bar_area_change.py moderateflow     # one set from config.TRACE_SETS
"""
import datetime
import math
import os
import sys

import arcpy

try:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
except NameError:               # running in a notebook cell: put this folder on sys.path yourself
    pass

import config
from gravelbar_utils import ensure_gdb, find_field, log, warn

FIELD_SPECS = [("PeriodID", "LONG"), ("BarNumber", "LONG"), ("StartDate", "DATE"), ("EndDate", "DATE"),
               ("DaysBetween", "LONG"), ("ChangeType", "TEXT"), ("ChangeArea_m2", "DOUBLE"),
               ("Gain_m2", "DOUBLE"), ("Loss_m2", "DOUBLE"), ("NetChange_m2", "DOUBLE"),
               ("StartArea_m2", "DOUBLE"), ("EndArea_m2", "DOUBLE"), ("NetUncert_m2", "DOUBLE"),
               ("NetExceedsErr", "TEXT"), ("StartQuality", "TEXT"), ("EndQuality", "TEXT")]


def to_date(v):
    """datetime / date / text -> datetime.date (None if unparseable)."""
    if v is None:
        return None
    if isinstance(v, datetime.datetime):
        return v.date()
    if isinstance(v, datetime.date):
        return v
    s = str(v).strip()
    for fmt in config.DATE_FORMATS:
        try:
            return datetime.datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    return None


def to_dt(d):
    return datetime.datetime.combine(d, datetime.time())


def bar_number(v):
    if v is None:
        return None
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return str(v).strip()


def read_traces(traces_fc):
    """{(bar, date): {'geom', 'area', 'quality'}}; same bar+date features are unioned."""
    bar_f = find_field(traces_fc, config.BAR_FIELD)
    date_f = find_field(traces_fc, config.DATE_FIELD)
    qual_f = find_field(traces_fc, config.QUALITY_FIELD, required=False)
    if qual_f is None:
        warn("No '{}' field in {}; quality columns will be empty.".format(config.QUALITY_FIELD, traces_fc))
    cols = ["SHAPE@", "SHAPE@AREA", bar_f, date_f] + ([qual_f] if qual_f else [])

    traces, skipped = {}, 0
    with arcpy.da.SearchCursor(traces_fc, cols) as cur:
        for row in cur:
            geom, area, bar, dt = row[:4]
            qual = row[4] if qual_f else None
            d, k = to_date(dt), bar_number(bar)
            if geom is None or d is None or k is None:
                skipped += 1
                continue
            rec = traces.get((k, d))
            if rec is None:
                traces[(k, d)] = {"geom": geom, "area": area, "quality": qual}
            else:
                rec["geom"] = rec["geom"].union(geom)
                rec["area"] += area
    if skipped:
        warn("{} traces skipped: null geometry, bar, or unreadable {} (check DATE_FORMATS).".format(
            skipped, config.DATE_FIELD))
    return traces


def read_half_errors(error_fc):
    """{(bar, date): half-width error area (m^2)} from the error-band layer, if present."""
    if not config.USE_ERROR_BAND:
        log("USE_ERROR_BAND is False: net-change uncertainty left empty.")
        return {}
    if not error_fc or not arcpy.Exists(error_fc):
        warn("Error-band layer {} not found (run script 02): net-change uncertainty left empty."
             .format(error_fc))
        return {}
    try:
        bar_f = find_field(error_fc, config.BAR_FIELD)
        date_f = find_field(error_fc, config.DATE_FIELD)
        err_f = find_field(error_fc, config.IQ_ERROR)
        len_f = find_field(error_fc, config.BOUNDARY_LEN)
    except ValueError as exc:
        warn("{} Net-change uncertainty left empty; re-run script 02 to rebuild the layer.".format(exc))
        return {}
    errs = {}
    with arcpy.da.SearchCursor(error_fc, [bar_f, date_f, err_f, len_f]) as cur:
        for bar, dt, err, blen in cur:
            d, k = to_date(dt), bar_number(bar)
            if d is None or k is None or err is None or blen is None:
                continue
            errs[(k, d)] = errs.get((k, d), 0.0) + err * blen
    return errs


def create_period_layer(path, sr):
    """Create an empty change layer for one period."""
    folder, name = os.path.split(path)
    arcpy.management.CreateFeatureclass(folder, name, "POLYGON", spatial_reference=sr)
    for fname, ftype in FIELD_SPECS:
        if ftype == "TEXT":
            arcpy.management.AddField(path, fname, "TEXT", field_length=20)
        else:
            arcpy.management.AddField(path, fname, ftype)


def style_and_add(path):
    """Add a new change layer to the open Pro map, coloured Gain = blue, Loss = red.
    Does nothing (with a warning) when no project/map is open, e.g. outside ArcGIS Pro."""
    try:
        aprx = arcpy.mp.ArcGISProject("CURRENT")
        m = aprx.activeMap or aprx.listMaps()[0]
        lyr = m.addDataFromPath(path)
        sym = lyr.symbology
        sym.updateRenderer("UniqueValueRenderer")
        sym.renderer.fields = ["ChangeType"]
        for item in sym.renderer.groups[0].items:
            label = item.label
            if label in config.CHANGE_COLORS:
                item.symbol.color = {"RGB": config.CHANGE_COLORS[label]}
                item.symbol.outlineColor = {"RGB": config.CHANGE_COLORS[label]}
        lyr.symbology = sym
    except Exception as exc:
        warn("Could not add/colour {} in the map ({}); symbolise by ChangeType manually."
             .format(os.path.basename(path), exc))


def run_set(set_name):
    cfg = config.TRACE_SETS[set_name]
    traces_fc = str(cfg["traces"])
    error_fc = str(cfg["error_band"]) if cfg.get("error_band") else None
    prefix = cfg["change_prefix"]
    periods = cfg["periods"]

    log("")
    log("#" * 70)
    log("Trace set '{}': {}".format(set_name, traces_fc))
    log("#" * 70)

    traces = read_traces(traces_fc)
    half_err = read_half_errors(error_fc)

    log("")
    log("{} values available per bar:".format(config.DATE_FIELD))
    by_bar = {}
    for (bar, d) in traces:
        by_bar.setdefault(bar, []).append(d)
    for bar in sorted(by_bar):
        log("  Bar {}: {}".format(bar, ", ".join(d.isoformat() for d in sorted(by_bar[bar]))))

    sr = arcpy.Describe(traces_fc).spatialReference
    unit = (sr.linearUnitName or "").lower()
    if unit and "meter" not in unit and "metre" not in unit:
        warn("Linear unit is '{}', not meters; _m2 values are in that unit squared.".format(sr.linearUnitName))

    ensure_gdb(config.RESULTS_GDB)
    arcpy.env.overwriteOutput = True
    names = [n for n, _ in FIELD_SPECS]
    outputs, summary = [], []

    for pid in sorted(periods):
        s0, s1 = periods[pid]
        d0, d1 = to_date(s0), to_date(s1)
        if d0 is None or d1 is None:
            warn("Period {}: could not read dates {} / {}; skipped.".format(pid, s0, s1))
            continue
        if d0 > d1:
            warn("Period {}: start is after end; swapping so the later trace is subtracted from the earlier."
                 .format(pid))
            d0, d1 = d1, d0

        path = str(config.RESULTS_GDB / "{}_P{}_{}_{}".format(
            prefix, pid, d0.strftime("%Y%m%d"), d1.strftime("%Y%m%d")))
        if config.SKIP_EXISTING and arcpy.Exists(path):
            log("Period {} ({} to {}): {} already exists; skipped.".format(
                pid, d0, d1, os.path.basename(path)))
            continue

        rows, found_any = [], False
        for bar in sorted({b for (b, d) in traces if d in (d0, d1)}):
            early, late = traces.get((bar, d0)), traces.get((bar, d1))
            if early is None or late is None:
                warn("Period {} bar {}: missing trace for {}; skipped.".format(
                    pid, bar, d0 if early is None else d1))
                continue
            found_any = True
            gain = late["geom"].difference(early["geom"])
            loss = early["geom"].difference(late["geom"])
            gain_a = gain.area if gain is not None else 0.0
            loss_a = loss.area if loss is not None else 0.0
            net = late["area"] - early["area"]
            if abs((gain_a - loss_a) - net) > 0.01 * max(abs(net), 1.0):
                warn("Period {} bar {}: gain - loss ({:,.2f}) differs from area difference ({:,.2f}); "
                     "check for overlapping/invalid geometry.".format(pid, bar, gain_a - loss_a, net))

            e0, e1 = half_err.get((bar, d0)), half_err.get((bar, d1))
            unc = math.sqrt(e0 ** 2 + e1 ** 2) if (e0 is not None and e1 is not None) else None
            exceeds = None if unc is None else ("Yes" if abs(net) > unc else "No")

            common = [pid, bar, to_dt(d0), to_dt(d1), (d1 - d0).days]
            tail = [gain_a, loss_a, net, early["area"], late["area"], unc, exceeds,
                    early["quality"], late["quality"]]
            for ctype, geom, area in (("Gain", gain, gain_a), ("Loss", loss, loss_a)):
                if geom is None or area <= config.MIN_AREA_M2:
                    continue
                rows.append([geom] + common + [ctype, area] + tail)
            summary.append((pid, bar, d0, d1, early["area"], late["area"], gain_a, loss_a, net, unc))

        if not found_any:
            warn("Period {}: no bar has traces on both {} and {}; no layer made.".format(pid, d0, d1))
            continue
        if not rows:
            warn("Period {}: no change polygons above MIN_AREA_M2; no layer made.".format(pid))
            continue

        create_period_layer(path, sr)
        with arcpy.da.InsertCursor(path, ["SHAPE@"] + names) as dst:
            for r in rows:
                dst.insertRow(r)
        outputs.append((pid, path, len(rows)))
        if config.ADD_TO_MAP:
            style_and_add(path)

    log("")
    for pid, path, n in outputs:
        log("Period {}: wrote {} change polygons to {}".format(pid, n, path))
    log("")
    header = "{:>3} {:>3} {:>10} {:>10} {:>13} {:>13} {:>12} {:>12} {:>12} {:>12}".format(
        "Per", "Bar", "Start", "End", "Start m^2", "End m^2", "Gain m^2", "Loss m^2", "Net m^2", "+/- m^2")
    log(header)
    log("-" * len(header))
    for pid, bar, d0, d1, a0, a1, g, l, n, u in summary:
        log("{:>3} {:>3} {:>10} {:>10} {:>13,.1f} {:>13,.1f} {:>12,.1f} {:>12,.1f} {:>12,.1f} {:>12}".format(
            pid, bar, d0.isoformat(), d1.isoformat(), a0, a1, g, l, n,
            "n/a" if u is None else "{:,.1f}".format(u)))


def main(set_names=None):
    set_names = set_names or config.RUN_SETS
    unknown = [s for s in set_names if s not in config.TRACE_SETS]
    if unknown:
        raise ValueError("Unknown trace set(s) {}. Defined in config.TRACE_SETS: {}".format(
            unknown, list(config.TRACE_SETS)))
    for name in set_names:
        run_set(name)


if __name__ == "__main__":
    main(sys.argv[1:] or None)
