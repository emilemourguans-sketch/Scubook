"""Sea forecasts for the Scubook Dive sites tab, from Copernicus Marine (free, commercial use allowed with the
credit "Generated using E.U. Copernicus Marine Service Information"). Run every 3 hours by GitHub Actions.

1. asks the marine-ingest function which places dive centers need (their location and their dive sites);
2. reads about 4 days of the Copernicus global forecasts (1/12 degree, about 9 km) around each place:
   waves and swell (3-hourly, interpolated to every hour), total surface current including tidal currents,
   total sea level including the tide, and water temperature;
3. sends one record per sea point of the model back to marine-ingest, which stores it in marine_sea.

The repository is public, so the log never shows any position: only counts.
Environment: INGEST_URL, MARINE_INGEST_KEY, COPERNICUSMARINE_SERVICE_USERNAME, COPERNICUSMARINE_SERVICE_PASSWORD.
"""
import datetime as dt
import json
import logging
import os
import sys
import urllib.request

import numpy as np
import copernicusmarine as cm
from timezonefinder import TimezoneFinder

logging.getLogger("copernicusmarine").setLevel(logging.ERROR)

URL = os.environ["INGEST_URL"]
KEY = os.environ["MARINE_INGEST_KEY"]
UA = "Scubook sea forecasts (https://scubook.app)"
WAV = "cmems_mod_glo_wav_anfc_0.083deg_PT3H-i"      # waves and swell
UV = "cmems_mod_glo_phy_anfc_merged-uv_PT1H-i"      # total surface current (ocean + tide + waves)
SL = "cmems_mod_glo_phy_anfc_merged-sl_PT1H-i"      # total sea level (tide included)
TH = "cmems_mod_glo_phy_anfc_0.083deg_PT1H-m"       # water temperature near the surface


def call(method, body=None):
    req = urllib.request.Request(URL, method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={"x-ingest-key": KEY, "Content-Type": "application/json", "User-Agent": UA})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r)


def boxes(points):
    """One box 0.25 degrees around each place; boxes that touch are merged (a dive center and its sites)."""
    bx = [[p["lat"] - 0.25, p["lat"] + 0.25, p["lon"] - 0.25, p["lon"] + 0.25] for p in points if abs(p["lat"]) <= 80]
    merged = True
    while merged:
        merged = False
        for i in range(len(bx)):
            for j in range(i + 1, len(bx)):
                a, c = bx[i], bx[j]
                if a[0] <= c[1] and c[0] <= a[1] and a[2] <= c[3] and c[2] <= a[3] and max(a[1], c[1]) - min(a[0], c[0]) <= 3 and max(a[3], c[3]) - min(a[2], c[2]) <= 3:
                    bx[i] = [min(a[0], c[0]), max(a[1], c[1]), min(a[2], c[2]), max(a[3], c[3])]
                    del bx[j]
                    merged = True
                    break
            if merged:
                break
    return bx


def grab(ds, variables, box, t0, t1, depth=False):
    kw = dict(dataset_id=ds, variables=variables,
              minimum_latitude=box[0], maximum_latitude=box[1],
              minimum_longitude=max(-180, box[2]), maximum_longitude=min(180, box[3]),
              start_datetime=t0.strftime("%Y-%m-%dT%H:%M:%S"), end_datetime=t1.strftime("%Y-%m-%dT%H:%M:%S"))
    if depth:
        kw.update(minimum_depth=0, maximum_depth=1)
    x = cm.open_dataset(**kw)
    if "depth" in x.dims:
        x = x.isel(depth=0)  # surface
    x = x.load()
    secs = x["time"].values.astype("datetime64[s]").astype(np.int64).astype(float)
    return {"lat": x["latitude"].values, "lon": x["longitude"].values, "t": secs,
            "v": {k: x[k].transpose("time", "latitude", "longitude").values.astype(float) for k in variables}}


def series(g, var, la, lo, T, angle=False):
    """Hourly values at the nearest sea point of this dataset (searching up to 2 model cells away)."""
    i0, j0 = int(np.abs(g["lat"] - la).argmin()), int(np.abs(g["lon"] - lo).argmin())
    a = g["v"][var]
    best = None
    for r in range(3):
        for i in range(max(0, i0 - r), min(len(g["lat"]), i0 + r + 1)):
            for j in range(max(0, j0 - r), min(len(g["lon"]), j0 + r + 1)):
                col = a[:, i, j]
                if np.isfinite(col).sum() >= 2:
                    d = (g["lat"][i] - la) ** 2 + (g["lon"][j] - lo) ** 2
                    if best is None or d < best[0]:
                        best = (d, col)
        if best:
            break
    if not best:
        return None
    col, t = best[1], g["t"]
    ok = np.isfinite(col)
    if angle:
        rad = np.radians(col[ok])
        s = np.interp(T, t[ok], np.sin(rad), left=np.nan, right=np.nan)
        c = np.interp(T, t[ok], np.cos(rad), left=np.nan, right=np.nan)
        return (np.degrees(np.arctan2(s, c)) + 360) % 360
    return np.interp(T, t[ok], col[ok], left=np.nan, right=np.nan)


def rnd(a, n):
    if a is None:
        return None
    return [None if not np.isfinite(v) else (int(round(v)) if n == 0 else round(float(v), n)) for v in a]


def main():
    points = call("GET").get("points", [])
    print(f"places: {len(points)}")
    if not points:
        return
    now = dt.datetime.now(dt.timezone.utc).replace(minute=0, second=0, microsecond=0, tzinfo=None)
    t0, t1 = now - dt.timedelta(hours=26), now + dt.timedelta(hours=76)
    T = np.arange(int(t0.replace(tzinfo=dt.timezone.utc).timestamp()), int(t1.replace(tzinfo=dt.timezone.utc).timestamp()) + 1, 3600).astype(float)
    tf = TimezoneFinder()
    recs, failed, tl = {}, 0, boxes(points)
    print(f"areas: {len(tl)}")
    for box in tl:
        try:
            # read a little wider in time so that the 3-hourly waves cover the first and last hours
            wv = grab(WAV, ["VHM0", "VMDR", "VTM10", "VHM0_SW1", "VMDR_SW1", "VTM01_SW1"], box, t0 - dt.timedelta(hours=3), t1 + dt.timedelta(hours=3))
            uv = grab(UV, ["utotal", "vtotal"], box, t0, t1)
            sl = grab(SL, ["total_sea_level"], box, t0, t1)
            th = grab(TH, ["thetao"], box, t0 - dt.timedelta(hours=1), t1 + dt.timedelta(hours=1), depth=True)
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"area failed: {type(e).__name__}")
            continue
        lvl = sl["v"]["total_sea_level"]
        for i, plat in enumerate(sl["lat"]):
            for j, plon in enumerate(sl["lon"]):
                if np.isfinite(lvl[:, i, j]).sum() < 2:
                    continue  # land
                key = f"{plat:.4f},{plon:.4f}"
                if key in recs:
                    continue
                sea = series(sl, "total_sea_level", plat, plon, T)
                u, v = series(uv, "utotal", plat, plon, T), series(uv, "vtotal", plat, plon, T)
                cur = None if u is None or v is None else np.hypot(u, v) * 3.6           # km/h
                cdir = None if u is None or v is None else (np.degrees(np.arctan2(u, v)) + 360) % 360  # towards
                recs[key] = {
                    "key": key, "lat": round(float(plat), 4), "lon": round(float(plon), 4), "src": "copernicus",
                    "tz": tf.timezone_at(lng=float(plon), lat=float(plat)) or "UTC", "t0": int(T[0]),
                    "wave": rnd(series(wv, "VHM0", plat, plon, T), 2), "waveDir": rnd(series(wv, "VMDR", plat, plon, T, True), 0),
                    "wavePer": rnd(series(wv, "VTM10", plat, plon, T), 1),
                    "swell": rnd(series(wv, "VHM0_SW1", plat, plon, T), 2), "swellDir": rnd(series(wv, "VMDR_SW1", plat, plon, T, True), 0),
                    "swellPer": rnd(series(wv, "VTM01_SW1", plat, plon, T), 1),
                    "cur": rnd(cur, 1), "curDir": rnd(cdir, 0), "sea": rnd(sea, 2),
                    "sst": rnd(series(th, "thetao", plat, plon, T), 1),
                }
    out = list(recs.values())
    for k in range(0, len(out), 80):
        call("POST", {"points": out[k:k + 80]})
    print(f"sea points stored: {len(out)}, areas failed: {failed}")
    if tl and failed == len(tl):
        sys.exit(1)


if __name__ == "__main__":
    main()
