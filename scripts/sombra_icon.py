"""Sombra del modelo alemán ICON (Luis, 31 dic 2026: "¿Empiezo hoy la prueba de ICON en sombra?" → "Sí").

No cambia nada visible: solo registra. Cada tarde guarda, para MAÑANA (0–24 h de Ecuador), qué parte de las simulaciones
de cada modelo da 20 mm o más y 50 mm o más: ECMWF (51) y GFS (31), que son las que hoy usan nuestros porcentajes, e
ICON global (40). A la mañana siguiente anota lo que midieron las estaciones públicas.

CONGELADO 2026-12-31: ciudades, umbrales, hora de guardado (13–24 h, una sola vez por día) y regla de lluvia medida:
estaciones a ≤ 15 km, sin aeropuerto, con ≥ 3/4 de las horas de la más completa; promedio de estaciones. El día vale si
la mejor estación tiene ≥ 18 horas o si el promedio ya llegó a 20 mm.
La predicción nunca se recalcula. Datos: Open-Meteo (ensambles, CC BY 4.0) e Inamhi. La lectura se hace por DÍAS, no por filas.
Salida: registro/sombra_icon.json
"""
import json, os, sys, time, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone

CONGELADO = "2026-12-31"
RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SALIDA = os.path.join(RAIZ, "registro", "sombra_icon.json")
EC = timezone(timedelta(hours=-5))
MODELOS = {"ec": ("ecmwf_ifs025", 51), "gf": ("gfs025", 31), "ic": ("icon_global", 40)}
PRINCIPALES = ["Guayaquil", "Durán", "Samborondón", "Milagro", "Daule/Nobol", "Quevedo", "Machala", "Piñas", "Santa Elena", "Esmeraldas"]
OTRAS = ["Quito", "Ambato", "Loja", "Riobamba", "Latacunga", "Ibarra", "Tena", "Puyo", "Macas", "El Coca"]
WEB = "https://datalabecuador.com/d/c/"


def bajar(url, intentos=4):
    for i in range(intentos):
        try:
            r = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (DataLab Ec, sombra)"})
            return json.load(urllib.request.urlopen(r, timeout=60))
        except Exception as e:
            print("reintento", i + 1, str(e)[:100])
            if i < intentos - 1: time.sleep(20 * (i + 1))
    return None


def predecir(dia, puntos):
    """{ciudad: {modelo: [n, cuántas ≥ 20, cuántas ≥ 50]}}; None si falta un modelo completo."""
    C = list(puntos); out = {c: {} for c in C}; ini = datetime.fromisoformat(dia)
    horas = [(ini + timedelta(hours=k)).strftime("%Y-%m-%dT%H:%M") for k in range(1, 25)]   # la hora T trae la lluvia de T−1 a T
    q = "latitude=" + ",".join(str(puntos[c][0]) for c in C) + "&longitude=" + ",".join(str(puntos[c][1]) for c in C)
    fin = (ini + timedelta(days=1)).date().isoformat()
    for k, (mod, n_ok) in MODELOS.items():
        j = bajar(f"https://ensemble-api.open-meteo.com/v1/ensemble?{q}&hourly=precipitation&models={mod}"
                  f"&start_date={dia}&end_date={fin}&timezone=America%2FGuayaquil")
        if not isinstance(j, list) or len(j) != len(C): return None
        for c, x in zip(C, j):
            h = x["hourly"]; pos = {t: i for i, t in enumerate(h["time"])}
            if any(t not in pos for t in horas): return None
            sumas = []
            for s, v in h.items():
                if not s.startswith("precipitation"): continue
                w = [v[pos[t]] for t in horas]
                if all(z is not None for z in w): sumas.append(sum(w))
            if len(sumas) != n_ok: print("miembros", c, mod, len(sumas)); return None
            out[c][k] = [len(sumas), sum(s >= 20 for s in sumas), sum(s >= 50 for s in sumas)]
    return out


def medir(ciudad, dia):
    """{'mm': promedio, 'max': la estación que más, 'n': estaciones, 'h': horas de la mejor, 'vale': bool} o None."""
    o = bajar(WEB + "obs?c=" + urllib.parse.quote(ciudad) + f"&z={int(time.time())}", 2)
    if not o or "estaciones" not in o: return None
    E = []
    for x in (o["estaciones"].get(dia) or {}).values():
        h = [v[0] for v in x["h"].values() if v and v[0] is not None]
        if h and (x.get("km") or 0) <= 15 and "eropuerto" not in x["n"]: E.append((len(h), sum(h)))
    if not E: return None
    m = max(e[0] for e in E); U = [e[1] for e in E if e[0] >= 0.75 * m]; mm = sum(U) / len(U)
    return {"mm": round(mm, 1), "max": round(max(U), 1), "n": len(U), "h": m, "vale": m >= 18 or mm >= 20}


def main():
    ahora = datetime.now(EC); hoy = ahora.date()
    R = json.load(open(SALIDA, encoding="utf-8")) if os.path.exists(SALIDA) else {
        "nota": "Sombra de ICON (31 dic 2026). Solo registro; no cambia la página. Por modelo: [simulaciones, con ≥ 20 mm, con ≥ 50 mm] "
                "del día completo (0–24 h), guardado la tarde anterior. Regla en scripts/sombra_icon.py.",
        "congelado": CONGELADO, "principales": PRINCIPALES, "otras": OTRAS, "dias": {}}
    antes = json.dumps(R, sort_keys=True); fallo = False

    def guardar():
        if json.dumps(R, sort_keys=True) != antes:
            with open(SALIDA, "w", encoding="utf-8") as f: json.dump(R, f, ensure_ascii=False, indent=0, separators=(",", ":"))
    # 1) Lo medido AYER (la fuente solo guarda ayer y hoy); se repite en cada corrida del día por si llegan horas atrasadas
    ayer = (hoy - timedelta(days=1)).isoformat()
    if ayer in R["dias"]:
        M = R["dias"][ayer].setdefault("medido", {})
        for c in PRINCIPALES + OTRAS:
            x = medir(c, ayer)
            if x and x["h"] >= M.get(c, {}).get("h", 0): M[c] = x
    guardar()   # lo medido queda a salvo aunque falle lo que sigue
    # 2) La predicción para MAÑANA: una sola vez, entre las 13 y las 24 h
    manana = (hoy + timedelta(days=1)).isoformat()
    if ahora.hour >= 13 and manana not in R["dias"]:
        P = bajar(WEB + f"prob.json?z={int(time.time())}"); T = {**(P.get("vulnerables") or {}), **(P.get("ciudades") or {})} if isinstance(P, dict) else {}
        puntos = {c: (T[c]["la"], T[c]["lo"]) for c in PRINCIPALES + OTRAS if c in T}
        p = predecir(manana, puntos) if len(puntos) == len(PRINCIPALES + OTRAS) else None
        if p and datetime.now(EC).date() == hoy:
            R["dias"][manana] = {"guardado": datetime.now(EC).isoformat(timespec="minutes"), "pred": p}
        else: fallo = True; print("sin predicción completa: se reintenta en la próxima corrida")
    guardar()
    print("días", len(R["dias"]), "con medición", sum(1 for d in R["dias"].values() if d.get("medido")))
    sys.exit(1 if fallo else 0)


if __name__ == "__main__":
    main()
