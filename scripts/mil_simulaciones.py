"""Mil simulaciones de Mazar (idea de Luis, 26 dic 2026) — EN SOMBRA: solo registro, la página no lo usa.
En cada simulación se sortea a la vez, y con errores MEDIDOS (scripts/mil_sim_param.json, CONGELADO 2026-12-26, no se reajusta solo):
  1. la lluvia del Paute: un escenario de los 82 (ECMWF 51 + GFS 31), sumado de 0 a 24 h de Ecuador y corregido por el sesgo del modelo;
  2. la respuesta del río: residuos diarios del modelo lluvia–caudal, que se van apagando con la memoria del río;
  3. el río Coca: un escenario de los 50 de GloFAS, relativo a su mediana, sobre la serie del simulador;
  4. la demanda y las otras hidroeléctricas: un caso de los errores medidos a 3 y 7 días, sin su error promedio.
Se guarda por corrida el p10, p50 y p90 a 1, 3, 7 y 14 días (la franja p10–p90 debería contener lo real 8 de cada 10 veces) y se
cuenta si la cota real cayó dentro.
REGLA (fijada antes de empezar; prueba desde la primera corrida del 27 dic): se lee UNA sola vez, el 31 ene 2027, con ≥ 28 días ya
verificados a 3 y a 7 días; a 14 días, el 14 feb. Se propone a Luis como región si contiene lo real entre 65 y 95 % de los DÍAS (promedio
por día, no por corrida); si pasa de 95 %, no se descarta: se informa como franja demasiado ancha. Lo que diga el json en otras fechas
no decide. El p50 se compara con el titular por error medio.
REPAROS: el sesgo de cada ensamble sale de 39 días de una sola temporada (el de GFS NO es el del modelo suelto: 0,80 contra 1,37); GFS llega
a ~9 días y después usa la lluvia normal; el ruido del río es algo corto (volumen de 14 días: 0,225 simulado contra 0,294 real, en
logaritmo); a los errores de otras hidroeléctricas y demanda se les quitó su promedio (+338 y +90 MW: unos 250 MW a favor de Mazar), y si
eso sigue lo real caerá más veces por encima; el Coca se escala sobre la serie del río (si serieCoca pasa a ser MW con tope, revisar);
y no incluye cómo decida operar Mazar el Cenace."""
import copy, json, math, os, random, statistics as st, sys, time, urllib.error, urllib.request
from datetime import datetime, timedelta, timezone

AQUI = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, AQUI)
EC = timezone(timedelta(hours=-5))
F_PAR, F_SAL, F_CACHE = os.path.join(AQUI, "mil_sim_param.json"), os.path.join("laboratorio", "mil_simulaciones.json"), os.path.join("laboratorio", "mil_sim_escenarios.json")
N, PLAZOS, HORAS_CACHE, DIAS_GUARDA, DESDE = 1000, (1, 3, 7, 14), 5.5, 60, "2026-12-27"


def leer(p, d=None):
    try:
        with open(p, encoding="utf-8") as f: return json.load(f)
    except Exception: return d


def escribir(p, x):
    with open(p + ".tmp", "w", encoding="utf-8") as f: json.dump(x, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(p + ".tmp", p)


def pide(u):
    for i in range(2):
        try:
            with urllib.request.urlopen(u, timeout=40) as r: return json.loads(r.read())
        except urllib.error.HTTPError: raise          # límite de Open-Meteo: se deja para la corrida siguiente
        except Exception as e: err = e; time.sleep(5)
    raise err


def escenarios(ts, sesgo):
    """{lluvia: [{día: mm ya corregidos}], coca: [[caudal por día desde hoy]]}. Una bajada cada ~6 h y por día."""
    c = leer(F_CACHE, {}) or {}
    if c.get("ts") and c["ts"][:10] == ts[:10] and 0 <= (datetime.fromisoformat(ts) - datetime.fromisoformat(c["ts"])).total_seconds() / 3600 < HORAS_CACHE:
        return c
    hoy = ts[:10]; ll = []
    for mod in ("ecmwf_ifs025", "gfs025"):
        j = pide("https://ensemble-api.open-meteo.com/v1/ensemble?latitude=-2.75,-2.55&longitude=-78.85,-78.60&hourly=precipitation"
                 f"&models={mod}&forecast_days=16&timezone=America%2FGuayaquil")
        for k in [k for k in j[0]["hourly"] if k.startswith("precipitation")]:
            s, n = {}, {}
            for loc in j:
                for t, v in zip(loc["hourly"]["time"], loc["hourly"][k]):
                    if v is None: continue
                    d = (datetime.fromisoformat(t) - timedelta(hours=1)).date().isoformat()   # la hora T trae la lluvia de T−1 a T
                    s[d] = s.get(d, 0) + v / 2; n[d] = n.get(d, 0) + 1
            ll.append({d: round(s[d] * sesgo[mod], 2) for d in s if n[d] == 48 and d > hoy})
    g = pide("https://flood-api.open-meteo.com/v1/flood?latitude=-0.2&longitude=-77.7&daily=river_discharge&ensemble=true&forecast_days=16&timezone=America%2FGuayaquil")["daily"]
    i0 = g["time"].index(hoy)
    co = [g[k][i0:] for k in g if "member" in k and g[k][i0]]
    ll = [x for x in ll if len(x) >= 8]   # GFS llega a ~9 días completos; después, lluvia normal de la fecha
    if len(ll) < 70 or len(co) < 40: raise RuntimeError(f"escenarios incompletos: lluvia {len(ll)}, Coca {len(co)}")
    c = {"ts": ts, "que_es": "Escenarios de Open-Meteo para mil_simulaciones.py (sombra); se reemplaza cada ~6 h", "lluvia": ll, "coca": co}
    escribir(F_CACHE, c)
    return c


def simular_mil(D, par, R, L, n=N):
    """Devuelve la lista de trayectorias (cota por día, 0–14) y el modelo del titular."""
    h, m, Q = D["hoy"], D["modelo"], leer(F_PAR)
    ts = datetime.fromisoformat(D["fecha"]).isoformat(timespec="minutes"); hoy = datetime.fromisoformat(ts).date()
    if h.get("wPaute") != "auto" or not h.get("qMazar"): raise RuntimeError("caudal del Paute sin modo automático")
    P = dict(qMazar=h["qMazar"], qCoca=h["qCoca"], wPaute=h["wPaute"], wCoca=h["wCoca"], demanda=h["dBase"] + 50 * (h["tCosta"] - 32),
             cut=h["cut"], imp=h["imp"], therm=h["therm"], other=h["other"])
    if all(not x for x in m["cutDias"]) and not any(v for v in m.get("cutPlan") or []): P["cut"] = 0
    ctx = dict(m); ctx["cota"] = float(D["cota"]); q0 = float(P["qMazar"])
    E = escenarios(ts, Q["sesgo_lluvia"]); MM = (L._leer(L.F_LLUVIA_MM, {}) or {}).get("modelos") or {}
    pas = {d: v * Q["sesgo_lluvia"]["pasado_ecmwf"] for d, v in (MM.get("ecmwf_ifs025") or {}).items() if d <= hoy.isoformat()}
    if len(pas) < 25: raise RuntimeError("faltan los días pasados de lluvia (lluvia_multimodelo.json)")
    f = float((m.get("ajuste_paute") or {}).get("factor") or 1.0); inercia = par["caudal_coef"][1]
    med = [st.median(x[i] for x in E["coca"] if i < len(x) and x[i]) for i in range(min(len(x) for x in E["coca"]))]
    series = [L._serie_paute_lluvia(par, q0, hoy, {**pas, **x}, dias=17) for x in E["lluvia"]]
    rnd = random.Random(ts); out = []                     # misma corrida, mismo sorteo
    for _ in range(n):
        c, p = copy.deepcopy(ctx), dict(P); a = 0.0; s = [1.0]
        for x in rnd.choice(series)[1:]:
            a = a * inercia + rnd.choice(Q["residuo_rio"]); y = x * math.exp(a)
            s.append(1 + (y - 1) * f if y > 1 else y)
        c["serieMazar"] = s + [s[-1]] * 45
        k = rnd.choice(E["coca"])
        c["serieCoca"] = [v * min(2.5, max(0.4, (k[i] / k[0]) / (med[i] / med[0]))) if i < len(med) and k[i] else v for i, v in enumerate(ctx["serieCoca"])]
        e = rnd.choice(Q["error_otras_demanda"]); p["other"] += e[0]; p["demanda"] += e[1]
        out.append([z["cota"] for z in R.simular_py(p, c, par, horizonte=max(PLAZOS))[0]])
    tit = [z["cota"] for z in R.simular_py(dict(P), copy.deepcopy(ctx), par, horizonte=max(PLAZOS))[0]]
    return ts, out, tit


def verificar(reg):
    H = leer(os.path.join("registro", "mazar_cota_horas.json"), {}) or {}; res = {}
    for h in PLAZOS:
        por = {}
        for ts, c in reg["corridas"].items():
            if ts[:10] < DESDE: continue
            real = c.get("real", {}).get(str(h), H.get((datetime.fromisoformat(ts) + timedelta(days=h)).strftime("%Y-%m-%dT%H")))
            if real is not None: c.setdefault("real", {})[str(h)] = real   # la cota horaria solo se guarda 30 días: se copia aquí
            if real is None or str(h) not in c: continue
            a, b, z = c[str(h)]
            por.setdefault(ts[:10], []).append((a <= real <= z, abs(b - real), abs(c["titular"][str(h)] - real), z - a, real > z))
        if not por: continue
        m = lambda i: round(st.mean(st.mean(x[i] for x in v) for v in por.values()), 3)   # promedio por día: las corridas de un día se parecen
        res[str(h)] = {"dias": len(por), "corridas": sum(len(v) for v in por.values()), "dentro": m(0), "por_encima": m(4),
                       "error_medio_p50_m": m(1), "error_medio_titular_m": m(2), "ancho_medio_m": m(3)}
    return res


def main():
    import robot as R, laboratorio as L
    reg = leer(F_SAL, None) or {"que_es": "Sombra de Luis (26 dic): 1.000 simulaciones por corrida. Por plazo en días: [p10, p50, p90] de la cota. "
                                          "Regla y reparos en scripts/mil_simulaciones.py. La página no lo muestra.", "congelado": "2026-12-26", "desde": DESDE, "corridas": {}}
    D = leer("datos.json"); t0 = time.time()
    try:
        ts, X, tit = simular_mil(D, leer("parametros_modelo.json"), R, L)
        q = lambda h, p: round(sorted(x[h] for x in X)[int(p * (len(X) - 1))], 2)
        reg["corridas"][ts] = {"cota": D["cota"], **{str(h): [q(h, .1), q(h, .5), q(h, .9)] for h in PLAZOS}, "titular": {str(h): round(tit[h], 2) for h in PLAZOS}}
        lim = (datetime.fromisoformat(ts) - timedelta(days=DIAS_GUARDA)).isoformat()
        reg["corridas"] = {k: v for k, v in sorted(reg["corridas"].items()) if k >= lim}
        print("Mil simulaciones:", ts, reg["corridas"][ts], round(time.time() - t0), "s")
    except Exception as e:
        print("Mil simulaciones: esta corrida no se calculó:", repr(e)[:200])
    reg["verificacion"] = verificar(reg)
    escribir(F_SAL, reg)


if __name__ == "__main__":
    main()
