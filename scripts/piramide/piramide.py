"""Pirámide (Luis, 22 nov y 24 dic 2026): "soldados" por ciudad → cuenca → región → país. Guiones simples, sin IA ni costo.
Solo registra (registro/piramide.json); no cambia la página ni ningún pronóstico.

1. SOLDADO (ciudad): lluvia del día cerrado (Inamhi si tiene ≥ 20 h; si no, PARDIG) contra lo que 7 modelos públicos decían
   la VÍSPERA (Open-Meteo previous-runs, "previous_day1": cada hora, lo pronosticado al menos 24 h antes) y contra 45 años de ese mes (CHIRPS).
2. CUENCA y REGIÓN: juntan a sus soldados: cuántos vieron algo raro y hacia dónde falló el pronóstico.
3. CRUCE obligatorio: ¿el fallo de ayer en la cuenca A anticipa el de hoy en la cuenca B? Se prueban TODOS los pares.
4. JUEZ (código): una pista nace solo si pasa la corrección por comparaciones múltiples (q ≤ 0,10) con ≥ 30 pares de días; desde
   ese día queda CONGELADA (par y signo) y se juzga SOLO con días posteriores: a los 20 días nuevos, "sostiene" si el signo
   se mantiene y p ≤ 0,10 (permutación por bloques de 3 días); si no, "descartada". Una pista descartada no vuelve a nacer.
   "Sostiene" solo significa "lista para que la revise una persona".
Reglas CONGELADAS el 2026-12-24 (no se ajustan mirando resultados)."""
import datetime as D, json, os, sys, time, urllib.parse, urllib.request
import numpy as np

RAIZ = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(RAIZ, "clima_datos"))
SAL = os.path.join(RAIZ, "registro", "piramide.json")
CONGELADO = "2026-12-24"
MODELOS = ["ecmwf_ifs025", "gfs_seamless", "icon_seamless", "gem_seamless", "jma_seamless", "meteofrance_seamless", "ukmo_seamless"]
CUENCAS = {
    "Guayas": ["Guayaquil", "Durán", "Samborondón", "Daule/Nobol", "Milagro", "Babahoyo", "Quevedo", "Guaranda"],
    "Esmeraldas": ["Esmeraldas", "Santo Domingo", "Quito"],
    "Manabí y Santa Elena": ["Manta", "Portoviejo", "Bahía de Caráquez", "Santa Elena"],
    "El Oro": ["Machala", "Piñas"],
    "Mira y Carchi": ["Ibarra", "Tulcán"],
    "Pastaza": ["Ambato", "Riobamba", "Latacunga", "Puyo"],
    "Santiago": ["Cuenca", "Gualaceo", "Azogues", "Paute/Mazar", "Loja", "Zamora", "Macas"],
    "Napo": ["Tena", "El Coca", "Coca Codo/El Chaco", "Nueva Loja"],
    "Galápagos": ["Puerto Ayora", "Puerto Baquerizo Moreno", "Puerto Villamil"]}
REGIONES = {
    "Costa": CUENCAS["Guayas"][:7] + ["Esmeraldas", "Santo Domingo"] + CUENCAS["Manabí y Santa Elena"] + CUENCAS["El Oro"],
    "Sierra": ["Quito", "Ibarra", "Tulcán", "Ambato", "Riobamba", "Latacunga", "Guaranda", "Cuenca", "Gualaceo", "Azogues", "Paute/Mazar", "Loja"],
    "Oriente": ["Puyo", "Macas", "Zamora"] + CUENCAS["Napo"], "Galápagos": CUENCAS["Galápagos"]}
ALIAS = {"Puerto Ayora": "Santa Cruz", "Puerto Baquerizo Moreno": "San Cristóbal", "Puerto Villamil": "Isabela"}   # nombre en sombra_pardig
SORPRESA_MM, FALSA_MED, FALSA_MM, EXTREMO_PCT, EXTREMO_MM, SOLO_MM, SOLO_VEC = 10, 10, 1, 98, 20, 20, 5
PARES_MIN, Q_MAX, DIAS_JUICIO, P_JUICIO, PERM = 30, 0.10, 20, 0.10, 4000


def leer(p, d=None):
    try:
        with open(p, encoding="utf-8") as f: return json.load(f)
    except (OSError, ValueError): return d


def pronosticos(puntos, dias):
    """Total 00–24 h (hora de Ecuador) que cada modelo daba el día anterior. {ciudad: {día: [mm de cada modelo]}}"""
    out, nom = {}, list(puntos)
    d0, d1 = min(dias), max(dias)
    fin = (D.date.fromisoformat(d1) + D.timedelta(days=1)).isoformat()   # la lluvia de 23 a 24 h viene en la hora 00:00 del día siguiente
    for i in range(0, len(nom), 10):
        g = nom[i:i + 10]
        q = {"latitude": ",".join(str(puntos[c][0]) for c in g), "longitude": ",".join(str(puntos[c][1]) for c in g),
             "hourly": "precipitation_previous_day1", "models": ",".join(MODELOS), "timezone": "America/Guayaquil",
             "start_date": d0, "end_date": fin}
        url = "https://previous-runs-api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(q)
        for intento in range(4):
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "DataLab Ec"}), timeout=120) as r: R = json.load(r)
                break
            except Exception as e:
                if intento == 3: raise
                print("reintento", str(e)[:100]); time.sleep(20 * (intento + 1))
        for c, x in zip(g, R if isinstance(R, list) else [R]):
            H = x["hourly"]; t = H["time"]; o = out.setdefault(c, {})
            for m in MODELOS:
                s = H.get("precipitation_previous_day1_" + m) or []
                por = {}
                for h, v in zip(t, s):          # Open-Meteo: la lluvia de "01:00" cayó de 00 a 01 → la de 00:00 es del día anterior
                    if v is not None:
                        k = (D.datetime.fromisoformat(h) - D.timedelta(hours=1)).date().isoformat(); por.setdefault(k, []).append(v)
                for k, v in por.items():
                    if len(v) >= 23 and d0 <= k <= d1: o.setdefault(k, []).append(round(sum(v), 1))
    return out


def percentil(hist, ciudad, dia, mm):
    """% de los días de ese mes, 1981 hasta el mes anterior, con menos lluvia que hoy."""
    h = hist.get(ciudad)
    if not h or mm is None: return None
    v = [x for k, x in h.items() if k[5:7] == dia[5:7] and k[:7] < dia[:7] and x is not None]
    return round(100 * sum(x < mm for x in v) / len(v), 1) if len(v) >= 600 else None


def soldado(c, dia, verdad, pron, hist):
    v = verdad.get(ALIAS.get(c, c)) or verdad.get(c) or {}
    if v.get("inamhi") is not None and (v.get("inamhi_horas") or 0) >= 20: mm, f = v["inamhi"], "Inamhi"
    elif v.get("pardig") is not None: mm, f = v["pardig"], "PARDIG"
    else: return None
    p = (pron.get(c) or {}).get(dia) or []
    med = round(float(np.median(p)), 1) if len(p) >= 4 else None
    r = {"mm": mm, "fuente": f, "previsto": med, "rango": [min(p), max(p)] if med is not None else None, "pct_mes": percentil(hist, c, dia, mm), "raro": []}
    if med is not None:
        if mm > max(p) + SORPRESA_MM: r["raro"].append("sorpresa")
        if med >= FALSA_MED and mm < FALSA_MM: r["raro"].append("falsa alarma")
    if r["pct_mes"] is not None and r["pct_mes"] >= EXTREMO_PCT and mm >= EXTREMO_MM: r["raro"].append("extremo para el mes")
    return r


def grupo(S, ciudades):
    x = {c: S[c] for c in ciudades if S.get(c)}
    if not x: return None
    e = [np.sign(d) * abs(d) ** .5 for d in (s["mm"] - s["previsto"] for s in x.values() if s["previsto"] is not None)]   # raíz: que un aguacero no mande solo
    return {"ciudades": len(x), "mm_mediana": round(float(np.median([s["mm"] for s in x.values()])), 1), "mm_max": max(s["mm"] for s in x.values()),
            "raros": sorted(c for c, s in x.items() if s["raro"]), "fallo": round(float(np.mean(e)), 2) if e else None}


def bloques(n, rng, b=3):
    k = [list(range(i, min(i + b, n))) for i in range(int(rng.integers(0, b)) - b + 1, n, b)]
    k = [[i for i in z if i >= 0] for z in k]; k = [z for z in k if z]
    return np.array([i for j in rng.permutation(len(k)) for i in k[j]])


def rangos(a):
    a = np.asarray(a, float); u, inv, n = np.unique(a, return_inverse=True, return_counts=True); c = np.cumsum(n); return ((c - n + c + 1) / 2)[inv]


def prueba(a, b, rng):
    a, b = rangos(a), rangos(b); a = a - a.mean(); b = b - b.mean(); den = (a @ a * (b @ b)) ** .5
    if not den: return 0.0, 1.0
    r = float(a @ b / den); k = sum(abs(a[bloques(len(a), rng)] @ b / den) >= abs(r) - 1e-12 for _ in range(PERM))
    return round(r, 3), (k + 1) / (PERM + 1)


def pares(dias, A, B, desde=None):
    """(fallo de A en d−1, fallo de B en d); con 'desde', solo días d posteriores."""
    out = []
    for d in sorted(dias):
        if desde and d <= desde: continue
        ay = (D.date.fromisoformat(d) - D.timedelta(days=1)).isoformat()
        x = ((dias.get(ay) or {}).get("cuencas", {}).get(A) or {}).get("fallo"); y = (dias[d]["cuencas"].get(B) or {}).get("fallo")
        if x is not None and y is not None: out.append((x, y))
    return out


def juez(dias, pistas, hoy):
    rng = np.random.default_rng(20261224); L = []
    for A in CUENCAS:
        for B in CUENCAS:
            p = pares(dias, A, B)
            if len(p) >= PARES_MIN: r, pv = prueba(*zip(*p), rng); L.append({"de": A, "a": B, "r": r, "p": pv, "n": len(p)})
    L.sort(key=lambda x: x["p"]); q = 1.0
    for i in range(len(L), 0, -1): q = min(q, L[i - 1]["p"] * len(L) / i); L[i - 1]["q"] = round(q, 3); L[i - 1]["p"] = round(L[i - 1]["p"], 4)
    for x in L:
        k = f"{x['de']} → {x['a']}"
        if x["q"] <= Q_MAX and k not in pistas:
            pistas[k] = {"congelada": hoy, "de": x["de"], "a": x["a"], "signo": 1 if x["r"] > 0 else -1, "al_nacer": x, "estado": "en prueba"}
    for k, v in pistas.items():
        if v["estado"] != "en prueba": continue
        p = pares(dias, v["de"], v["a"], v["congelada"]); v["dias_nuevos"] = len(p)
        if len(p) >= DIAS_JUICIO:
            r, pv = prueba(*zip(*p), rng); v["juicio"] = {"r": r, "p": round(pv, 4), "n": len(p), "dia": hoy}
            v["estado"] = "sostiene: lista para revisar" if r * v["signo"] > 0 and pv <= P_JUICIO else "descartada"
    return {"pares_probados": len(L), "mejores": L[:5]}


def resumen(dia, d, pistas, cruce):
    t = [f"Pirámide · {dia}"]
    for n, g in d["regiones"].items():
        if g: t.append(f"{n}: mediana {g['mm_mediana']} mm, máx {g['mm_max']}; raros {len(g['raros'])} de {g['ciudades']}" + (f"; fallo {'corto' if g['fallo'] > 0 else 'pasado'} {abs(g['fallo'])}" if g["fallo"] else ""))
    R = sorted(((c, s) for c, s in d["ciudades"].items() if s["raro"]), key=lambda x: -abs(x[1]["mm"] - (x[1]["previsto"] or 0)))[:8]
    t += [f"· {c}: {s['mm']} mm ({s['fuente']}), previsto {s['previsto']} {s['rango']}, supera al {s['pct_mes']} % del mes: {', '.join(s['raro'])}" for c, s in R]
    viv = [f"{k} ({v['estado']}, {v.get('dias_nuevos', 0)} días nuevos)" for k, v in pistas.items() if v["estado"] != "descartada"]
    t.append(f"Cruce entre cuencas: {cruce['pares_probados']} pares probados; pistas vivas: " + ("; ".join(viv) if viv else "ninguna"))
    return "\n".join(t)


def main():
    from vivo import PUNTOS
    verdad = leer(os.path.join(RAIZ, "registro", "sombra_pardig.json"))["dias"]
    hist = leer(os.path.join(RAIZ, "historial", "chirps_diario.json"))["ciudades"]
    R = leer(SAL) or {"congelado": CONGELADO, "dias": {}, "pistas": {}}
    hoy = (D.datetime.now(D.timezone.utc) - D.timedelta(hours=5)).date().isoformat()
    ult = sorted(verdad)[-3:]                       # los 3 últimos se rehacen: el Inamhi y PARDIG llegan con atraso
    faltan = [d for d in sorted(verdad) if d < hoy and (d not in R["dias"] or d in ult)]
    if not faltan: print("nada nuevo"); return
    pron = pronosticos({c: PUNTOS[c] for g in CUENCAS.values() for c in g}, [min(faltan), max(faltan)])
    for d in faltan:
        S = {c: s for g in CUENCAS.values() for c in g if (s := soldado(c, d, verdad[d], pron, hist))}
        if len(S) < 25: print(d, "pocas ciudades", len(S)); continue
        for n, g in CUENCAS.items():                # contraste con los vecinos de la misma cuenca
            for c in g:
                v = [S[o]["mm"] for o in g if o != c and S.get(o)]
                if S.get(c) and len(v) >= 2 and S[c]["mm"] >= SOLO_MM and np.median(v) < SOLO_VEC: S[c]["raro"].append("solo allí")
        R["dias"][d] = {"ciudades": S, "cuencas": {n: grupo(S, g) for n, g in CUENCAS.items()}, "regiones": {n: grupo(S, g) for n, g in REGIONES.items()}}
    R["dias"] = dict(sorted(R["dias"].items()))
    # el juez solo ve días cerrados: los 3 últimos aún se rehacen y su veredicto es definitivo
    u = max(R["dias"]); R["cruce"] = juez({d: x for d, x in R["dias"].items() if d not in ult}, R["pistas"], u)
    for d in list(R["dias"])[:-60]: R["dias"][d]["ciudades"] = {c: x for c, x in R["dias"][d]["ciudades"].items() if x["raro"]}   # lo viejo, compacto
    R["resumen"] = resumen(u, R["dias"][u], R["pistas"], R["cruce"]); R["actualizado"] = D.datetime.now(D.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    R["nota"] = "Registro en sombra. Lluvia: Inamhi y PARDIG-NRT © Google (CC BY 4.0); modelos: Open-Meteo (CC BY 4.0); historia: CHIRPS v3."
    with open(SAL + ".tmp", "w", encoding="utf-8") as f: json.dump(R, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(SAL + ".tmp", SAL); print(R["resumen"]); print(json.dumps(R["cruce"], ensure_ascii=False))


if __name__ == "__main__": main()
