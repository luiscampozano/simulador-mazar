"""Probabilidad de lluvia por día y ciudad con los escenarios de ECMWF (51) y GFS (31), 4 veces al día (Luis, 1 ene 2027: "un robot
de los gratis"). El robot privado que la calculaba estaba programado 4 veces y GitHub se saltaba 2. Este hace la misma cuenta,
fracción de escenarios que pasa cada umbral de medianoche a medianoche de Ecuador, con las ciudades y coordenadas que ya son
públicas en la página (/d/c/prob.json). Guarda <salida>/prob_dia.json y el historial; la página usa el más nuevo de los dos."""
import json, os, sys, time, urllib.request
from datetime import datetime, timedelta, timezone

EC = timezone(timedelta(hours=-5)); MODELOS = {"ecmwf_ifs025": 51, "gfs025": 31}; UMBRALES = (20, 50, 100); DIAS = 8
SAL = sys.argv[1] if len(sys.argv) > 1 else "_prob"


def lee(url, n=4, espera=120):
    for i in range(n):
        try:
            return json.loads(urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "DataLab Ec"}), timeout=espera).read())
        except Exception as e:
            print("reintento", i + 1, str(e)[:120]); time.sleep(20 * (i + 1))
    sys.exit("no llegó: " + url[:80])


def baja(mod, lugares):
    """{lugar: {día: [mm por escenario]}}. La hora T trae la lluvia de (T − 1 h, T]: la de las 00:00 es del día anterior."""
    ks, out = list(lugares), {}
    for a in range(0, len(ks), 45):
        g = ks[a:a + 45]
        j = lee("https://ensemble-api.open-meteo.com/v1/ensemble?latitude=" + ",".join(str(lugares[k][0]) for k in g) + "&longitude="
                + ",".join(str(lugares[k][1]) for k in g) + f"&hourly=precipitation&models={mod}&forecast_days={DIAS + 1}&timezone=America%2FGuayaquil")
        j = j if isinstance(j, list) else [j]
        if len(j) != len(g): sys.exit(f"{mod}: {len(j)} lugares de {len(g)}")
        for k, x in zip(g, j):
            h = x["hourly"]; de = [(datetime.fromisoformat(t) - timedelta(hours=1)).strftime("%Y-%m-%d") for t in h["time"]]
            dias = [d for d in sorted(set(de)) if de.count(d) == 24][:DIAS]; fil = sorted(n for n in h if n.startswith("precipitation"))
            if len(fil) != MODELOS[mod]: sys.exit(f"{mod}: {len(fil)} escenarios, se esperaban {MODELOS[mod]}")
            out[k] = {d: [None if None in v else sum(v) for v in ([y for t, y in zip(de, h[f]) if t == d] for f in fil)] for d in dias}
        time.sleep(3)
    return out


def resumen(v, completo=True):
    v = sorted(x for x in v if x is not None); n = len(v)
    if not n: return None
    r = {f"p{u}": round(sum(x >= u for x in v) / n, 3) for u in UMBRALES}
    r.update(n=n, med=round(v[n // 2], 1), p90=round(v[int(.9 * (n - 1))], 1))
    if completo: r["max"] = round(v[-1], 1)
    return r


def main():
    ahora = datetime.now(EC); arch = os.path.join(SAL, "prob_dia.json")
    if os.path.exists(arch) and os.environ.get("FORZAR") != "1":
        ult = datetime.fromisoformat(json.load(open(arch))["generado"])
        if ahora - ult < timedelta(hours=3): print("ya hay una de", ult); return
    B = lee("https://datalabecuador.com/d/c/prob.json")
    L = {("c", k): (x["la"], x["lo"]) for k, x in B["ciudades"].items()} | {("v", k): (x["la"], x["lo"]) for k, x in B.get("vulnerables", {}).items()}
    M = {m: baja(m, L) for m in MODELOS}
    dias = sorted(set.intersection(*(set(x) for m in M.values() for x in m.values())))
    if len(dias) < 6 or dias[0] != ahora.date().isoformat(): sys.exit(f"días incompletos: {dias}")
    d = lambda k: {t: r for t in dias if (r := resumen([y for m in M.values() for y in m[k][t]]))}
    cu = {}
    for n, x in B.get("cuencas", {}).items():   # el máximo entre las ciudades de la cuenca, escenario por escenario
        ks = [("c", c) for c in x["ciudades"] if ("c", c) in L]; cu[n] = {}
        for t in dias:
            mx = [max(y) for m in M.values() for f in zip(*(m[k][t] for k in ks)) if (y := [z for z in f if z is not None])]
            if mx: cu[n][t] = resumen(mx, False)
    R = {"generado": ahora.isoformat(timespec="minutes"), "dias": dias, "ciudades": {k: d(("c", k)) for t, k in L if t == "c"},
         "vulnerables": {k: d(("v", k)) for t, k in L if t == "v"}, "cuencas": cu}
    if min(x["n"] for c in ("Guayaquil", "Quito") for x in R["ciudades"][c].values()) < 70: sys.exit("faltan escenarios: no se guarda")
    os.makedirs(os.path.join(SAL, "registro"), exist_ok=True); s = json.dumps(R, ensure_ascii=False, separators=(",", ":"))
    for f in (arch, os.path.join(SAL, "registro", f"{ahora:%Y-%m-%d_%H}.json")): open(f, "w", encoding="utf-8").write(s)
    for f in sorted(os.listdir(os.path.join(SAL, "registro")))[:-400]: os.remove(os.path.join(SAL, "registro", f))
    print(len(R["ciudades"]), "ciudades,", len(R["vulnerables"]), "vulnerables,", len(s) // 1024, "KB · Guayaquil", {t[5:]: r["p20"] for t, r in R["ciudades"]["Guayaquil"].items()})


main()
