"""Sesgo de la lluvia pronosticada en el Paute por modelo (Luis 26 dic). Igual que calibrar.py 3b: suma de lluvia de referencia
(archivo de Open-Meteo) ÷ suma de lluvia pronosticada, meses ago–ene desde 2024, mismos días para los 4 modelos."""
import json, time, urllib.request
from datetime import date, timedelta
M = ["ecmwf_ifs025", "gfs_seamless", "gem_seamless", "icon_seamless"]
B = "latitude=-2.75,-2.55&longitude=-78.85,-78.60&daily=precipitation_sum&timezone=America%2FGuayaquil"
FIN = date.today() - timedelta(days=7)
def pide(u):
    import hashlib, os
    c = "/tmp/sesgo_mm_" + hashlib.md5(u.encode()).hexdigest() + ".json"   # lo ya bajado no se vuelve a pedir
    if os.path.exists(c): return json.load(open(c))
    for i in range(6):   # cortes de red
        try:
            j = json.loads(urllib.request.urlopen(u, timeout=120).read()); json.dump(j, open(c, "w")); time.sleep(8); return j
        except urllib.error.HTTPError as e:   # límite por minuto o de consultas a la vez: se espera; el diario o por hora, no se insiste
            err = e; msg = e.read().decode("utf-8", "replace")
            if e.code != 429 or ("inut" not in msg and "concurrent" not in msg): raise RuntimeError(f"{e.code} {msg[:200]}")
            time.sleep(65)
        except Exception as e: err = e; time.sleep(5 + 5 * i)
    raise err
def baja(u):
    """Mes a mes y solo ago–ene (los únicos que se usan), pegado en una sola tabla por punto."""
    out = None
    for y, m in [(y, m) for y in range(2024, FIN.year + 1) for m in (1, 8, 9, 10, 11, 12)]:
        a = date(y, m, 1); z = min(date(y + m // 12, m % 12 + 1, 1) - timedelta(days=1), FIN)
        if a > FIN: break
        j = pide(f"{u}&start_date={a}&end_date={z}")
        if out is None: out = [{"daily": {k: list(v) for k, v in l["daily"].items()}} for l in j]
        else:
            for o, l in zip(out, j):
                for k in o["daily"]: o["daily"][k] += l["daily"][k]
    return out
def tabla(j, k):
    pt = [dict(zip(l["daily"]["time"], l["daily"].get(k) or [])) for l in j]
    return {d: (pt[0][d] + pt[1][d]) / 2 for d in pt[0] if pt[0][d] is not None and pt[1].get(d) is not None}
if __name__ == "__main__":
    real = tabla(baja(f"https://archive-api.open-meteo.com/v1/archive?{B}"), "precipitation_sum")
    j = baja(f"https://historical-forecast-api.open-meteo.com/v1/forecast?{B}&models=" + ",".join(M))
    F = {m: tabla(j, "precipitation_sum_" + m) for m in M}
    com = [d for d in real if int(d[5:7]) in (8, 9, 10, 11, 12, 1) and all(d in F[m] for m in M)]
    for m in M:
        for et, ds in (("todo", com), ("2026", [d for d in com if d >= "2026-08"])):
            r, f = sum(real[d] for d in ds), sum(F[m][d] for d in ds)
            print(m, et, "días", len(ds), "sesgo", round(r / f, 3), "media real", round(r / len(ds), 2), "error medio corregido", round(sum(abs(F[m][d] * r / f - real[d]) for d in ds) / len(ds), 2))
