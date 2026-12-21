"""WeatherNext 3 EN SOMBRA (Luis, 20 dic 2026): lluvia media prevista por ciudad, para verificar contra lo medido.

Legal: solo se guarda el pronóstico de AYER (corrida de las 07:00 de Ecuador del día anterior, como "la víspera") cuando
todas sus horas ya pasaron hace más de 1 hora → datos históricos, licencia CC BY 4.0 (© Google DeepMind / Google Research).
Costo: BigQuery cobra por lo que revisa (toda la columna del planeta). Se lee UNA columna (lluvia media por hora) + la
ubicación; candado por consulta (maximum_bytes_billed) y tope mensual propio para quedar dentro de lo gratis (1 TiB/mes).
Uso: python sombra_diaria.py <salida.json> [AAAA-MM-DD día a verificar, por defecto ayer]
"""
import datetime as dt, json, os, sys, urllib.request
from google.cloud import bigquery
from google.oauth2 import service_account

CANDADO = 45 * 10**9          # bytes máximos por consulta
TOPE_MES = 900 * 10**9        # dentro de lo gratis (1 TiB ≈ 1.100 GB), con margen
EC = dt.timezone(dt.timedelta(hours=-5))

def main():
    sal = sys.argv[1]
    dia = dt.date.fromisoformat(sys.argv[2]) if len(sys.argv) > 2 else (dt.datetime.now(EC) - dt.timedelta(days=1)).date()
    try:
        R = json.load(open(sal, encoding="utf-8"))
    except Exception:
        R = {"nota": "WeatherNext 3 en sombra: lluvia media prevista (mm) del día local 00–24 h, corrida de las 07:00 del día anterior. "
                     "Datos históricos CC BY 4.0, © Google DeepMind/Google Research (WeatherNext 3, experimental).",
             "dias": {}, "bytes_mes": {}}
    if dia.isoformat() in R["dias"]:
        print("ya está", dia); return
    mes = dia.strftime("%Y-%m")
    ini = dt.datetime.combine(dia - dt.timedelta(days=1), dt.time(12, 0), tzinfo=dt.timezone.utc)   # 07:00 EC de la víspera
    v0 = dt.datetime.combine(dia, dt.time(5, 0), tzinfo=dt.timezone.utc)                            # 00:00 EC del día
    h0 = int((v0 - ini).total_seconds() // 3600)                                                     # 17
    if dt.datetime.now(dt.timezone.utc) < v0 + dt.timedelta(hours=25):
        sys.exit("el día aún no termina hace más de 1 h: serían datos en tiempo real")
    with urllib.request.urlopen(urllib.request.Request("https://datalabecuador.com/d/c/clima.json", headers={"user-agent": "DataLabEc"}), timeout=60) as r:
        ciu = [(c["n"], c["la"], c["lo"]) for c in json.loads(r.read().decode())["ciudades"] if -6 < c["la"] < 2 and -82 < c["lo"] < -74]
    info = json.loads(os.environ["GCP_WEATHERNEXT_KEY"])
    bq = bigquery.Client(project=info["project_id"], credentials=service_account.Credentials.from_service_account_info(info))
    T = f"`{info['project_id']}.weathernext_3.weathernext_3_0_0_0p1deg`"
    pts = " UNION ALL ".join(f"SELECT '{n.replace(chr(39), '')}' AS c, ST_GEOGPOINT({lo}, {la}) AS p" for n, la, lo in ciu)
    # La posición dentro del arreglo (OFFSET) = hora del pronóstico, sin leer la columna "hours" (ahorra ~30 GB).
    # Forma medida en seco: 33 GB. Verificado 20 dic: hours = posición + 1 (posición 0 = lluvia de la hora 0→1), así que el día
    # local (horas h0+1 … h0+24 acumuladas) son las posiciones h0 … h0+23. Unir por punto, sin recortar caja ni convertir a texto.
    sql = f"""WITH P AS ({pts})
    SELECT P.c, COUNT(*) AS celdas, AVG(x.mm) AS mm FROM (
      SELECT t.geography g, (SELECT SUM(f.total_precipitation_1hr_mean) FROM UNNEST(t.forecast) f WITH OFFSET k
                             WHERE k BETWEEN {h0} AND {h0 + 23}) * 1000 AS mm
      FROM {T} t WHERE t.init_time = TIMESTAMP('{ini.isoformat()}')) x
    JOIN P ON ST_DWITHIN(x.g, P.p, 7000)
    GROUP BY P.c"""
    seco = bq.query(sql, job_config=bigquery.QueryJobConfig(dry_run=True, use_query_cache=False)).total_bytes_processed
    usado = R["bytes_mes"].get(mes, 0)
    print(f"día {dia} · corrida {ini:%Y-%m-%d %H:%M} UTC · revisaría {seco/1e9:.1f} GB · usado en {mes}: {usado/1e9:.0f} GB")
    if os.environ.get("SOLO_SECO"):
        json.dump(R, open(sal, "w", encoding="utf-8"), ensure_ascii=False, indent=0); return
    if seco > CANDADO or usado + seco > TOPE_MES:
        sys.exit("NO se corre: pasaría el candado o el tope mensual (para seguir dentro de lo gratis)")
    job = bq.query(sql, job_config=bigquery.QueryJobConfig(maximum_bytes_billed=CANDADO, use_query_cache=False))
    filas = list(job.result())
    R["bytes_mes"][mes] = usado + (job.total_bytes_billed or seco)
    R["dias"][dia.isoformat()] = {"corrida_utc": ini.strftime("%Y-%m-%dT%H:%M"), "horas": [h0 + 1, h0 + 24],
                                  "ciudades": {f.c: {"mm": round(f.mm, 1), "celdas": f.celdas} for f in filas if f.mm is not None}}
    json.dump(R, open(sal, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    print(len(filas), "ciudades · facturado", (job.total_bytes_billed or 0) / 1e9, "GB")

if __name__ == "__main__":
    main()
