"""Prueba 3: variantes de la consulta de sombra en seco (no cobra). No imprime valores."""
import json, os
from google.cloud import bigquery
from google.oauth2 import service_account
info = json.loads(os.environ["GCP_WEATHERNEXT_KEY"])
bq = bigquery.Client(project=info["project_id"], credentials=service_account.Credentials.from_service_account_info(info))
T = f"`{info['project_id']}.weathernext_3.weathernext_3_0_0_0p1deg`"
I = "TIMESTAMP('2026-12-18 12:00:00+00')"
P = "(SELECT 'G' c, ST_GEOGPOINT(-79.9,-2.17) p UNION ALL SELECT 'Q', ST_GEOGPOINT(-78.47,-0.18))"
V = {
 "A mean[k] sin unnest, join puntos": f"SELECT P.c, (SELECT SUM(f.total_precipitation_1hr_mean) FROM UNNEST(t.forecast) f WITH OFFSET k WHERE k BETWEEN 18 AND 41) mm FROM {T} t JOIN {P} P ON ST_DWITHIN(t.geography,P.p,7000) WHERE t.init_time={I}",
 "B unnest plano": f"SELECT P.c, SUM(f.total_precipitation_1hr_mean) mm FROM {T} t JOIN {P} P ON ST_DWITHIN(t.geography,P.p,7000), UNNEST(t.forecast) f WITH OFFSET k WHERE t.init_time={I} AND k BETWEEN 18 AND 41 GROUP BY 1",
 "C solo geografía": f"SELECT COUNT(*) FROM {T} t JOIN {P} P ON ST_DWITHIN(t.geography,P.p,7000) WHERE t.init_time={I}",
 "D solo mean sin geo": f"SELECT SUM(f.total_precipitation_1hr_mean) FROM {T} t, UNNEST(t.forecast) f WHERE t.init_time={I}",
 "E geography_polygon? no; init 6h": f"SELECT SUM(f.total_precipitation_1hr_mean) FROM {T} t, UNNEST(t.forecast) f WHERE t.init_time=TIMESTAMP('2026-12-18 06:00:00+00')",
}
for n, s in V.items():
    try: print(n, ":", round(bq.query(s, job_config=bigquery.QueryJobConfig(dry_run=True, use_query_cache=False)).total_bytes_processed/1e9,1), "GB")
    except Exception as e: print(n, ": error", str(e)[:150])
