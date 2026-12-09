"""
Helpers shared by the ArcGIS Pro scripts: logging, bar-number handling, field lookup,
reference-bar lookup, results-geodatabase creation, and creating an output feature class
whose NEW fields come first in the attribute table.

Paths may be strings or pathlib.Path objects.
"""
import json
import os

import arcpy

SKIP_TYPES = ("OID", "Geometry", "Blob", "Raster", "GlobalID")
SKIP_NAMES = ("shape_length", "shape_area")

# arcpy Field.type  ->  AddField field_type
FIELD_TYPE_MAP = {
    "String": "TEXT", "Integer": "LONG", "SmallInteger": "SHORT", "BigInteger": "BIGINTEGER",
    "Double": "DOUBLE", "Single": "FLOAT", "Date": "DATE", "DateOnly": "DATEONLY",
    "TimeOnly": "TIMEONLY", "TimestampOffset": "TIMESTAMPOFFSET", "Guid": "GUID",
}


def log(msg):
    """Print (Python window / notebook) and send to the geoprocessing messages."""
    print(msg)
    arcpy.AddMessage(msg)


def warn(msg):
    print("WARNING: " + msg)
    arcpy.AddWarning(msg)


def bar_key(v):
    """Normalize BarNumber so 3, 3.0 and '3' all match."""
    if v is None:
        return None
    try:
        return str(int(float(v)))
    except (TypeError, ValueError):
        return str(v).strip()


def norm_quality(v):
    """'good ' / 'GOOD' -> 'Good'; None stays None."""
    return None if v is None else str(v).strip().title()


def find_field(fc, name, required=True):
    """
    Return the real field name in `fc` for `name`: an exact (case-insensitive) match, else
    the name cut to 10 characters (how shapefiles store long names, e.g. 'ImageQuali').
    Raises with the available fields if `required`, else returns None.
    """
    names = [f.name for f in arcpy.ListFields(str(fc))]
    wanted = [name.lower(), name[:10].lower()]
    for candidate in wanted:
        for n in names:
            if n.lower() == candidate:
                return n
    if required:
        raise ValueError("Field '{}' not found in {}. Available fields: {}".format(name, fc, names))
    return None


def ensure_gdb(gdb):
    """Create the file geodatabase (and its folder) if it does not exist."""
    gdb = str(gdb)
    if not arcpy.Exists(gdb):
        folder, name = os.path.split(gdb)
        os.makedirs(folder, exist_ok=True)
        arcpy.management.CreateFileGDB(folder, name)
        log("Created geodatabase {}".format(gdb))


def _ensure_parent_gdb(fc_path):
    parent = os.path.split(str(fc_path))[0]
    if parent.lower().endswith(".gdb"):
        ensure_gdb(parent)


def read_reference(ref_fc, bar_field, want_geometry=True):
    """
    Return ({bar: mean Shape_Length}, {bar: reference line geometry}) from a bar-number
    layer. Polygons are converted to their boundary line. Geometry is skipped (empty dict)
    when want_geometry is False.
    """
    ref_fc = str(ref_fc)
    field = find_field(ref_fc, bar_field)
    shape_type = arcpy.Describe(ref_fc).shapeType
    log("Reference layer {} geometry type: {}".format(os.path.basename(ref_fc), shape_type))

    lens, geoms = {}, {}
    with arcpy.da.SearchCursor(ref_fc, [field, "SHAPE@", "SHAPE@LENGTH"]) as cur:
        for bar, geom, length in cur:
            k = bar_key(bar)
            if k is None or geom is None:
                continue
            lens.setdefault(k, []).append(length)
            if want_geometry:
                line = geom.boundary() if shape_type == "Polygon" else geom
                geoms[k] = line if k not in geoms else geoms[k].union(line)

    out = {}
    for k, v in lens.items():
        if len(v) > 1:
            warn("{} reference features for {} {}; using mean length.".format(len(v), bar_field, k))
        out[k] = sum(v) / len(v)
    return out, geoms


def create_fc_leading_fields(out_fc, template_fc, geometry_type, spatial_reference, leading_fields):
    """
    Create an empty feature class whose attribute table starts with `leading_fields`
    (list of (name, alias), all DOUBLE) followed by every attribute of `template_fc`.
    The parent geodatabase is created if needed.

    Returns the list of carried-over field names, in table order, so callers can build
    matching cursors. Domains, defaults and subtypes of the template are not copied.
    Shape_Length / Shape_Area are created by the geodatabase itself and sit right after
    OBJECTID and Shape; they cannot be moved behind the new fields.
    """
    out_fc, template_fc = str(out_fc), str(template_fc)
    _ensure_parent_gdb(out_fc)
    out_path, out_name = os.path.split(out_fc)
    arcpy.management.CreateFeatureclass(out_path, out_name, geometry_type,
                                        spatial_reference=spatial_reference)
    for name, alias in leading_fields:
        arcpy.management.AddField(out_fc, name, "DOUBLE", field_alias=alias)

    taken = {name.lower() for name, _ in leading_fields}
    carried = []
    for f in arcpy.ListFields(template_fc):
        if f.type in SKIP_TYPES or f.name.lower() in SKIP_NAMES:
            continue
        if f.name.lower() in taken:
            warn("Source field '{}' has the same name as a new output field and was not copied."
                 .format(f.name))
            continue
        ftype = FIELD_TYPE_MAP.get(f.type)
        if ftype is None:
            warn("Source field '{}' has unsupported type {}; not copied.".format(f.name, f.type))
            continue
        kwargs = {"field_alias": f.aliasName}
        if ftype == "TEXT":
            kwargs["field_length"] = f.length
        arcpy.management.AddField(out_fc, f.name, ftype, **kwargs)
        carried.append(f.name)
    return carried


def save_json(path, payload):
    path = str(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2)


def load_json(path):
    with open(str(path), encoding="utf-8") as fh:
        return json.load(fh)
