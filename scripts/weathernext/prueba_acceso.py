"""Prueba 4: ¿posición en el arreglo = hora del pronóstico? (una vez). No imprime valores del pronóstico."""
import json, os
from google.cloud import bigquery
from google.oauth2 import service_account
info = json.loads(os.environ["GCP_WEATHERNEXT_KEY"])
bq = bigquery.Client(project=info["project_id"], credentials=service_account.Credentials.from_service_account_info(info))
T = f"`{info['project_id']}.weathernext_3.weathernext_3_0_0_0p1deg`"
sql = f"""SELECT MIN(f.hours - k) mn, MAX(f.hours - k) mx, MAX(k) kmax, MIN(f.hours) hmin, MAX(f.hours) hmax
FROM {T} t, UNNEST(t.forecast) f WITH OFFSET k WHERE t.init_time = TIMESTAMP('2026-12-18 12:00:00+00')"""
b = bq.query(sql, job_config=bigquery.QueryJobConfig(dry_run=True, use_query_cache=False)).total_bytes_processed
print(f"revisaría {b/1e9:.1f} GB")
if b < 45e9:
    x = list(bq.query(sql, job_config=bigquery.QueryJobConfig(maximum_bytes_billed=45 * 10**9)).result())[0]
    print("hours - posición: mín", x.mn, "máx", x.mx, "| posiciones 0 a", x.kmax, "| horas", x.hmin, "a", x.hmax)
