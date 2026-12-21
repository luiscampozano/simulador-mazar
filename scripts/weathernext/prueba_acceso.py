"""Prueba de acceso a WeatherNext 3 (BigQuery, dataset enlazado del proyecto de Luis). Repo PÚBLICO:
no imprime valores del pronóstico (términos de uso de los datos en tiempo real), solo estructura, fechas y bytes."""
import json, os
from google.cloud import bigquery
from google.oauth2 import service_account

info = json.loads(os.environ["GCP_WEATHERNEXT_KEY"])
cred = service_account.Credentials.from_service_account_info(info)
PROY = info["project_id"]
T = f"`{PROY}.weathernext_3.weathernext_3_0_0_0p1deg`"
bq = bigquery.Client(project=PROY, credentials=cred)
print("cuenta:", info.get("client_email", "?").split("@")[0], "proyecto:", PROY)

def seco(sql):
    j = bq.query(sql, job_config=bigquery.QueryJobConfig(dry_run=True, use_query_cache=False))
    return j.total_bytes_processed

t = bq.get_table(f"{PROY}.weathernext_3.weathernext_3_0_0_0p1deg")
def campos(s, p=""):
    for f in s:
        print(" ", p + f.name, f.field_type, f.mode)
        if f.field_type == "RECORD" and p.count(".") < 1:
            campos(f.fields, p + f.name + ".")
print("tipo:", t.table_type); campos(t.schema)

sql_max = f"SELECT MAX(init_time) AS ult, COUNT(DISTINCT init_time) AS n FROM {T} WHERE init_time > TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 2 DAY)"
print("bytes (último init, seco):", seco(sql_max))
r = list(bq.query(sql_max).result())[0]
print("último init:", r.ult, "inits en 48 h:", r.n)

sql_ec = f"""SELECT COUNT(*) AS celdas, COUNT(DISTINCT f.hours) AS horas
FROM {T} AS t, t.forecast AS f
WHERE t.init_time = TIMESTAMP('{r.ult.isoformat()}')
  AND ST_INTERSECTSBOX(t.geography, -81.2, -5.1, -75.1, 1.6) AND f.hours <= 168"""
b = seco(sql_ec); print("bytes (Ecuador continental, 7 días, seco):", b, f"= {b/1e9:.2f} GB")
if b < 60e9:
    q = list(bq.query(sql_ec).result())[0]; print("celdas×horas:", q.celdas, "horas distintas:", q.horas)
else:
    print("NO se corre: demasiado grande para la prueba")
