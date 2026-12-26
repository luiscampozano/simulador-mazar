"""Sesgo de la lluvia pronosticada en el Paute por modelo (Luis 26 dic). Igual que calibrar.py 3b: suma de lluvia de referencia
(archivo de Open-Meteo) ÷ suma de lluvia pronosticada, meses ago–ene desde 2024, mismos días para los 4 modelos."""
import json, urllib.request
from datetime import date, timedelta
M = ["ecmwf_ifs025", "gfs_seamless", "gem_seamless", "icon_seamless"]
B = "latitude=-2.75,-2.55&longitude=-78.85,-78.60&daily=precipitation_sum&timezone=America%2FGuayaquil"
FIN = date.today() - timedelta(days=7)
def baja(u): return json.loads(urllib.request.urlopen(u, timeout=180).read())
def tabla(j, k):
    pt = [dict(zip(l["daily"]["time"], l["daily"].get(k) or [])) for l in j]
    return {d: (pt[0][d] + pt[1][d]) / 2 for d in pt[0] if pt[0][d] is not None and pt[1].get(d) is not None}
if __name__ == "__main__":
    real = tabla(baja(f"https://archive-api.open-meteo.com/v1/archive?{B}&start_date=2024-01-01&end_date={FIN}"), "precipitation_sum")
    j = baja(f"https://historical-forecast-api.open-meteo.com/v1/forecast?{B}&start_date=2024-01-01&end_date={FIN}&models=" + ",".join(M))
    F = {m: tabla(j, "precipitation_sum_" + m) for m in M}
    com = [d for d in real if int(d[5:7]) in (8, 9, 10, 11, 12, 1) and all(d in F[m] for m in M)]
    for m in M:
        for et, ds in (("todo", com), ("2026", [d for d in com if d >= "2026-08"])):
            r, f = sum(real[d] for d in ds), sum(F[m][d] for d in ds)
            print(m, et, "días", len(ds), "sesgo", round(r / f, 3), "media real", round(r / len(ds), 2), "error medio corregido", round(sum(abs(F[m][d] * r / f - real[d]) for d in ds) / len(ds), 2))
