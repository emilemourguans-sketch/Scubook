"""Daily check (GitHub Actions "Copernicus check"): the conditions function reads Copernicus Marine files at fixed
addresses that include a dataset version (for example _202411). If Copernicus publishes a new version or an address
stops answering, this job fails, and GitHub e-mails the repository owner, so the addresses can be updated in
backend/divesites/conditions/copernicus.ts before the old files disappear."""
import json
import sys
import urllib.request

import copernicusmarine as cm

S3 = "https://s3.waw3-1.cloudferro.com"
USED = [  # product, dataset, version and address used by conditions/copernicus.ts
    ("GLOBAL_ANALYSISFORECAST_WAV_001_027", "cmems_mod_glo_wav_anfc_0.083deg_PT3H-i", "202411", f"{S3}/mdl-arco-geo-015/arco/GLOBAL_ANALYSISFORECAST_WAV_001_027/cmems_mod_glo_wav_anfc_0.083deg_PT3H-i_202411/geoChunked.zarr"),
    ("GLOBAL_ANALYSISFORECAST_PHY_001_024", "cmems_mod_glo_phy_anfc_merged-uv_PT1H-i", "202211", f"{S3}/mdl-arco-geo-015/arco/GLOBAL_ANALYSISFORECAST_PHY_001_024/cmems_mod_glo_phy_anfc_merged-uv_PT1H-i_202211/geoChunked.zarr"),
    ("GLOBAL_ANALYSISFORECAST_PHY_001_024", "cmems_mod_glo_phy_anfc_merged-sl_PT1H-i", "202411", f"{S3}/mdl-arco-geo-015/arco/GLOBAL_ANALYSISFORECAST_PHY_001_024/cmems_mod_glo_phy_anfc_merged-sl_PT1H-i_202411/geoChunked.zarr"),
    ("GLOBAL_ANALYSISFORECAST_PHY_001_024", "cmems_mod_glo_phy_anfc_0.083deg_PT1H-m", "202406", f"{S3}/mdl-arco-geo-014/arco/GLOBAL_ANALYSISFORECAST_PHY_001_024/cmems_mod_glo_phy_anfc_0.083deg_PT1H-m_202406/geoChunked.zarr"),
]
problems = []
latest = {}
for product in sorted({u[0] for u in USED}):
    d = cm.describe(product_id=product, disable_progress_bar=True).model_dump()
    for p in d.get("products", []):
        for ds in p.get("datasets", []):
            vs = [v.get("label") for v in ds.get("versions", [])]
            latest[ds.get("dataset_id")] = vs[-1] if vs else None
for product, dataset, version, url in USED:
    now = latest.get(dataset)
    if now and now != version:
        problems.append(f"{dataset}: Copernicus now publishes version {now}, we read {version}")
    try:
        with urllib.request.urlopen(urllib.request.Request(url + "/.zmetadata", method="HEAD"), timeout=30) as r:
            if r.status != 200:
                problems.append(f"{dataset}: HTTP {r.status}")
    except Exception as e:  # noqa: BLE001
        problems.append(f"{dataset}: {type(e).__name__} {e}")
for line in problems:
    print("PROBLEM:", line)
print("checked", len(USED), "datasets,", len(problems), "problem(s)")
sys.exit(1 if problems else 0)
