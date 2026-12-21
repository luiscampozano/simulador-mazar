"""Prueba 2 de WeatherNext 3: costo real de la consulta útil (solo lluvia) y si el robot puede leer Cloud Storage (Zarr).
Repo PÚBLICO: no imprime valores del pronóstico."""
import json, os
from google.cloud import bigquery, storage
from google.oauth2 import service_account

info = json.loads(os.environ["GCP_WEATHERNEXT_KEY"])
cred = service_account.Credentials.from_service_account_info(info)
PROY = info["project_id"]
T = f"`{PROY}.weathernext_3.weathernext_3_0_0_0p1deg`"
bq = bigquery.Client(project=PROY, credentials=cred)
seco = lambda s: bq.query(s, job_config=bigquery.QueryJobConfig(dry_run=True, use_query_cache=False)).total_bytes_processed
ini = "TIMESTAMP('2026-12-20 12:00:00+00')"
for nom, sql in [
  ("solo lluvia p50/p90/media, Ecuador, 7 días", f"SELECT t.geography, f.hours, f.total_precipitation_1hr_p50, f.total_precipitation_1hr_p90, f.total_precipitation_1hr_mean FROM {T} t, t.forecast f WHERE t.init_time={ini} AND ST_INTERSECTSBOX(t.geography,-81.2,-5.1,-75.1,1.6) AND f.hours<=168"),
  ("solo geografía (para ubicar celdas)", f"SELECT t.geography FROM {T} t WHERE t.init_time={ini}"),
  ("lluvia sin geografía", f"SELECT f.total_precipitation_1hr_p90 FROM {T} t, t.forecast f WHERE t.init_time={ini}"),
]:
    b = seco(sql); print(f"{nom}: {b/1e9:.1f} GB")
try:
    v = bq.get_table(f"{PROY}.weathernext_3.weathernext_3_0_0_0p1deg"); print("vista:", (v.view_query or "")[:300].replace("\n", " "))
except Exception as e: print("vista: sin acceso a la definición", type(e).__name__)
gs = storage.Client(project=PROY, credentials=cred)
for b in ["weathernext_3_0_0_statistics", "weathernext_3_0_0_ensembles"]:
    try:
        it = gs.list_blobs(b, max_results=3, prefix=""); n = [x.name for x in it]; print("GCS", b, "OK", len(n), "objetos (muestra de nombres):", n[:2])
    except Exception as e:
        print("GCS", b, "NO:", type(e).__name__, str(e)[:120])
