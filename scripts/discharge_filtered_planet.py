"""
Search Planet's Data API for imagery matching filter_with_geom.json, export
the results to a CSV file, then optionally filter those images down to only
those acquired when a USGS gage's discharge (nearest 15-minute reading to the
acquisition time) fell within a target range.

This replicates, as a portable script, a search + discharge-filtering
workflow originally built and run via the Planet CLI and a Jupyter
notebook. It calls the Data API and USGS NWIS directly, so it only
requires `requests` and `pandas`.

Setup:
    pip install -r requirements.txt
    export PL_API_KEY=your_key_here   (get this from your Planet account)

Usage:
    # Planet search only
    python scripts/planet_search_to_csv.py

    # Planet search + discharge filtering at Everson (USGS 12211200)
    # (set --q-low / --q-high to your own discharge window, in cms)
    python scripts/planet_search_to_csv.py --usgs-site 12211200 --q-low 36 --q-high 50

    # Skip the Planet search and just re-filter an existing CSV by discharge
    python scripts/planet_search_to_csv.py --skip-search --usgs-site 12211200 --q-low 36 --q-high 50

Discharge is the USGS 15-minute reading nearest in time to each image's
acquisition time (not a daily mean). Images with no reading within
--max-offset-min minutes are dropped.

To adapt this for a different search: edit filter_with_geom.json directly
(date range, cloud cover, AOI geometry, asset requirements, etc.) rather
than changing this script. See the README for a walkthrough of that file's
structure.
"""

import os
import sys
import json
import argparse
from datetime import date, timedelta

import requests
import pandas as pd
import numpy as np

SEARCH_URL = "https://api.planet.com/data/v1/quick-search"
USGS_UV_URL = "https://nwis.waterdata.usgs.gov/usa/nwis/uv/"

# Anchor default paths to the repo layout, not the caller's working directory,
# so the script writes to the same place regardless of where it is run from.
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(SCRIPT_DIR)                 # scripts/ sits one level below the repo root
DEFAULT_FILTER = os.path.join(SCRIPT_DIR, "filter_with_geom.json")
DEFAULT_OUTPUT = os.path.join(REPO_ROOT, "data", "raw", "planet_search_results.csv")
DEFAULT_PROCESSED_DIR = os.path.join(REPO_ROOT, "data", "processed")

# Hours to add to a USGS local timestamp to get UTC, keyed by the tz_cd column
TZ_TO_UTC_HOURS = {"PST": 8, "PDT": 7, "UTC": 0}


# ---------------------------------------------------------------------------
# Planet search
# ---------------------------------------------------------------------------

def get_api_key():
    api_key = os.environ.get("PL_API_KEY")
    if not api_key:
        sys.exit(
            "Error: PL_API_KEY environment variable is not set.\n"
            "Set it with: export PL_API_KEY=your_key_here"
        )
    return api_key


def load_filter(filter_path):
    if not os.path.exists(filter_path):
        sys.exit(f"Error: filter file not found: {filter_path}")
    with open(filter_path, "r") as f:
        return json.load(f)


def run_search(item_types, filter_json, api_key):
    """Run the search and follow pagination until all results are collected."""
    search_request = {
        "item_types": item_types,
        "filter": filter_json,
    }

    features = []
    resp = requests.post(SEARCH_URL, auth=(api_key, ""), json=search_request)
    resp.raise_for_status()
    data = resp.json()

    page = 1
    while True:
        batch = data.get("features", [])
        features.extend(batch)
        print(f"  page {page}: {len(batch)} items (running total: {len(features)})")

        next_url = data.get("_links", {}).get("_next")
        if not next_url:
            break
        resp = requests.get(next_url, auth=(api_key, ""))
        resp.raise_for_status()
        data = resp.json()
        page += 1

    return features


def flatten(features):
    rows = []
    for f in features:
        props = f.get("properties", {}) or {}
        row = dict(props)
        row["id"] = f.get("id")
        row["item_type"] = props.get("item_type", f.get("item_type"))

        geom = f.get("geometry")
        row["geometry"] = json.dumps(geom) if geom else None

        if geom and geom.get("type") == "Polygon":
            coords = geom["coordinates"][0]
            lons = [c[0] for c in coords]
            lats = [c[1] for c in coords]
            row["centroid_lon"] = sum(lons) / len(lons)
            row["centroid_lat"] = sum(lats) / len(lats)

        rows.append(row)
    return rows


def search_planet(args):
    """Run the Planet search step and write the raw results CSV."""
    api_key = get_api_key()
    item_types = [t.strip() for t in args.item_types.split(",")]
    filter_json = load_filter(args.filter)

    print(f"Searching {', '.join(item_types)} with filter: {args.filter}")
    features = run_search(item_types, filter_json, api_key)
    print(f"Total items found: {len(features)}")

    rows = flatten(features)
    df = pd.DataFrame(rows)

    os.makedirs(os.path.dirname(args.output), exist_ok=True)
    df.to_csv(args.output, index=False)
    print(f"Wrote {len(df)} rows, {len(df.columns)} columns to {args.output}")

    return df


# ---------------------------------------------------------------------------
# USGS discharge filtering
# ---------------------------------------------------------------------------

def get_usgs_uv(site_no, begin_date="2016-10-01", end_date=None):
    """
    Pull unit-value (sub-daily) stage and discharge for a USGS gage and
    return a tidy dataframe with columns:
        date      - reading time, local gage wall-clock (naive)
        date_utc  - reading time in UTC (naive), from the RDB tz_cd column
        height_m, discharge_cms
    """
    if end_date is None:
        end_date = date.today().strftime("%Y-%m-%d")

    url = (
        f"{USGS_UV_URL}"
        "?cb_00060=on&cb_00065=on"
        "&format=rdb"
        f"&site_no={site_no}"
        "&legacy=1"
        "&period="
        f"&begin_date={begin_date}"
        f"&end_date={end_date}"
    )

    raw = pd.read_csv(url, sep="\t", comment="#", dtype=str)
    raw = raw.iloc[1:].reset_index(drop=True)  # drop RDB format row ("5s 15s 20d ...")

    def pick(code):
        # Value columns end in _<code>; qualifier columns end in _<code>_cd,
        # so they're excluded by this suffix match.
        cols = [c for c in raw.columns if c.endswith(f"_{code}")]
        if not cols:
            return pd.Series(np.nan, index=raw.index)
        vals = {c: pd.to_numeric(raw[c], errors="coerce") for c in cols}
        # If a site has multiple series for the same parameter, use whichever
        # has the most non-null data.
        best = max(vals, key=lambda c: vals[c].notna().sum())
        return vals[best]

    local = pd.to_datetime(raw["datetime"])

    # Convert to UTC using the tz_cd column (PST/PDT) so daylight saving is handled
    if "tz_cd" in raw.columns:
        hours = raw["tz_cd"].map(TZ_TO_UTC_HOURS)
        if hours.isna().any():
            print(f"  Warning: {int(hours.isna().sum())} readings have an unrecognized "
                  f"tz_cd ({sorted(raw.loc[hours.isna(), 'tz_cd'].dropna().unique())}); "
                  "they are excluded from matching.")
    else:
        print("  Warning: no tz_cd column; assuming America/Los_Angeles local time.")
        hours = None

    if hours is not None:
        utc = local + pd.to_timedelta(hours, unit="h")
    else:
        utc = (local.dt.tz_localize("America/Los_Angeles", ambiguous="NaT",
                                    nonexistent="NaT")
                    .dt.tz_convert("UTC").dt.tz_localize(None))

    out = pd.DataFrame({
        "date": local,
        "date_utc": utc,
        "height_m": pick("00065") * 0.3048,
        "discharge_cms": pick("00060") * 0.0283,
    })
    return out.dropna(subset=["date", "date_utc"])


def filter_by_discharge(planet_df, usgs_site, q_low, q_high, max_offset_min=30):
    """
    Couple each image's acquisition time to the nearest USGS reading at the
    gage and keep images whose discharge at that reading is within
    [q_low, q_high]. Adds columns: discharge_cms, height_m, reading_time_utc,
    offset_min (reading minus acquisition).
    """
    planet_df = planet_df.copy()
    # Planet 'acquired' is UTC; make it a naive UTC timestamp
    planet_df["acquired"] = (pd.to_datetime(planet_df["acquired"], utc=True)
                               .dt.tz_localize(None).astype("datetime64[ns]"))
    planet_df = planet_df.sort_values("acquired").reset_index(drop=True)

    # Fetch with a one-day margin on each side (USGS dates are local days)
    start = (planet_df["acquired"].min() - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    end = (planet_df["acquired"].max() + pd.Timedelta(days=1)).strftime("%Y-%m-%d")

    print(f"Fetching USGS site {usgs_site} readings from {start} to {end}")
    hydro_df = get_usgs_uv(usgs_site, begin_date=start, end_date=end)

    readings = (hydro_df.dropna(subset=["discharge_cms"])
                        .assign(date_utc=lambda d: d["date_utc"].astype("datetime64[ns]"))
                        .sort_values("date_utc")
                        [["date_utc", "discharge_cms", "height_m"]]
                        .rename(columns={"date_utc": "reading_time_utc"}))
    readings["reading_time_utc_key"] = readings["reading_time_utc"]

    matched = pd.merge_asof(
        planet_df, readings,
        left_on="acquired", right_on="reading_time_utc_key",
        direction="nearest", tolerance=pd.Timedelta(minutes=max_offset_min),
    ).drop(columns="reading_time_utc_key")
    matched["offset_min"] = (
        (matched["reading_time_utc"] - matched["acquired"]).dt.total_seconds() / 60
    )

    n_no_reading = matched["discharge_cms"].isna().sum()
    if n_no_reading:
        print(f"{n_no_reading} images have no reading within {max_offset_min} min "
              "and are dropped")

    filtered = matched[(matched["discharge_cms"] >= q_low) &
                       (matched["discharge_cms"] <= q_high)].reset_index(drop=True)
    print(f"Images with discharge {q_low}-{q_high} cms at acquisition: "
          f"{len(filtered)} out of {len(planet_df)} total")

    return filtered


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Search Planet Data API, export to CSV, and optionally "
                     "filter by USGS discharge at the image acquisition time."
    )
    parser.add_argument(
        "--filter", default=DEFAULT_FILTER,
        help="Path to a filter JSON file (default: filter_with_geom.json, next to this script)"
    )
    parser.add_argument(
        "--item-types", default="PSScene,SkySatCollect",
        help="Comma-separated item types (default: PSScene,SkySatCollect)"
    )
    parser.add_argument(
        "--output", default=DEFAULT_OUTPUT,
        help="Output CSV path for the raw search results "
             "(default: <repo>/data/raw/planet_search_results.csv)"
    )
    parser.add_argument(
        "--skip-search", action="store_true",
        help="Skip the Planet search step and read --output as existing input "
             "instead (useful for re-running the discharge filter on its own)."
    )
    parser.add_argument(
        "--usgs-site", default=None,
        help="USGS site number to filter by discharge (e.g. 12211200 for Everson). "
             "If omitted, the discharge-filtering step is skipped entirely."
    )
    parser.add_argument(
        "--q-low", type=float, default=None,
        help="Lower bound of the discharge range, in cms (required with --usgs-site)"
    )
    parser.add_argument(
        "--q-high", type=float, default=None,
        help="Upper bound of the discharge range, in cms (required with --usgs-site)"
    )
    parser.add_argument(
        "--max-offset-min", type=float, default=30,
        help="Maximum minutes between image acquisition and the nearest USGS "
             "reading (default: 30)"
    )
    parser.add_argument(
        "--discharge-output-dir", default=DEFAULT_PROCESSED_DIR,
        help="Directory to write the discharge-filtered CSV into "
             "(default: <repo>/data/processed)"
    )
    args = parser.parse_args()

    if args.skip_search:
        if not os.path.exists(args.output):
            sys.exit(f"Error: --skip-search was given but {args.output} does not exist.")
        print(f"Skipping search; loading existing results from {args.output}")
        planet_df = pd.read_csv(args.output)
    else:
        planet_df = search_planet(args)

    if args.usgs_site is None:
        return  # discharge filtering not requested

    if args.q_low is None or args.q_high is None:
        sys.exit("Error: --usgs-site requires both --q-low and --q-high.")

    filtered_df = filter_by_discharge(planet_df, args.usgs_site, args.q_low,
                                      args.q_high, args.max_offset_min)

    os.makedirs(args.discharge_output_dir, exist_ok=True)
    out_name = f"planet_images_discharge_{args.usgs_site}_{args.q_low}-{args.q_high}.csv"
    out_path = os.path.join(args.discharge_output_dir, out_name)
    filtered_df.to_csv(out_path, index=False)
    print(f"Wrote {len(filtered_df)} rows to {out_path}")


if __name__ == "__main__":
    main()