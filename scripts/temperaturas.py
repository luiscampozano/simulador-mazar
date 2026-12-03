"""DataLab Ec · registro de temperatura pública del Inamhi cada 10 min (Luis, 15 nov). Temperatura "ahora"
(tiempo-real) de cada ciudad pública de scripts/puntos_satelite.json; no muestra nada en la página.
3 dic (Luis, en sombra): de la MISMA consulta se guardan también las señales que el Inamhi publica por estación cercana
(enfriamiento, subida de presión, subida de humedad, ráfaga y ráfaga habitual) y el estado de lluvia de cada ciudad,
en todas las ciudades públicas (antes solo 13 de la Costa), para estudiar el paso de las tormentas. Solo registro.
Ojo: el Inamhi solo trae señales cuando ya llueve en alguna estación a ≤ 15 km, y el estado de lluvia solo en ciudades con
estaciones cada 5 min (unas 10–13 de 34): "lluvia" y "senal" tienen huecos por diseño. Temperatura válida −5 a 45 °C.
Guarda salida/temperaturas_estado.json por día calendario de Ecuador (00:00–24:00):
  "serie": {ciudad: [["HH:MM", °C, edad, km, n], ...]}
  "lluvia": {ciudad: [["HH:MM", estado, mm/h, tormenta, cola, tendencia, estaciones con lluvia, frescas], ...]}
  "senal": {código: {"n": nombre, "c": ciudad, "s": [["HH:MM", enfr °C, presión hPa, humedad, ráfaga m/s,
            ráfaga habitual m/s, mm/h, señales, huella], ...]}}
  "ayer": {lo mismo del día anterior}."""
import json, os, time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import requests

AQUI = os.path.dirname(os.path.abspath(__file__))
ESTADO = "salida/temperaturas_estado.json"
COSTA = ["Guayaquil", "Samborondón", "Durán", "Daule/Nobol", "Milagro", "Babahoyo", "Quevedo", "Santo Domingo",
         "Santa Elena", "Machala", "Manta", "Portoviejo", "Esmeraldas"]   # histórico (hasta el 3 dic solo estas)


def punto(P, c):
    L = P.get(c) or []
    for n, la, lo in L:
        if n.startswith("Centro"): return la, lo
    return (L[0][1], L[0][2]) if L else None


def r2(x, n=2):
    return round(x, n) if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def consulta(la, lo):
    """Una sola consulta al Inamhi por ciudad: (temperatura, lluvia, señales por estación). Cada parte puede ser None."""
    try:
        j = requests.get(f"https://servicios.inamhi.gob.ec/wp-json/inamhi/v1/tiempo-real?lat={la}&lon={lo}", timeout=(5, 8)).json()
    except Exception:
        return None, None, []
    tv = None
    try:
        t = j.get("temp") or {}
        v, edad = t.get("now_c"), t.get("newest_age_minutes")
        if v is not None and -5 <= v <= 45 and (edad is None or edad <= 40):
            tv = [round(v, 1), None if edad is None else round(edad), t.get("km"), t.get("stations")]
    except Exception:
        tv = None
    lv = None
    try:
        r = j.get("rt5") or {}
        if r:
            lv = [r.get("state"), r2(r.get("rate_mm_h"), 1), r.get("tormenta"), r.get("cola"), r.get("tendencia"),
                  r.get("raining_stations"), r.get("fresh_stations")]
    except Exception:
        lv = None
    sv = []
    try:
        for e in j.get("tormenta_estaciones") or []:
            c, w = e.get("codigo"), e.get("valores") or {}
            if not c: continue
            sv.append((c, e.get("nombre"), [r2(w.get("enfriamiento_c")), r2(w.get("subida_presion_hpa")), r2(w.get("subida_humedad"), 1),
                                            r2(w.get("rafaga_ms"), 1), r2(w.get("rafaga_habitual_ms"), 1), r2(e.get("mm_h"), 1),
                                            e.get("senales") or None, bool(e.get("huella"))]))
    except Exception:
        pass
    return tv, lv, sv


def main():
    ahora = datetime.now(timezone.utc) - timedelta(hours=5)
    dia, hm = ahora.date().isoformat(), ahora.strftime("%H:%M")
    P = json.load(open(os.path.join(AQUI, "puntos_satelite.json")))
    pts = {c: punto(P, c) for c in P if punto(P, c)}   # 3 dic: todas las ciudades públicas (antes COSTA)
    with ThreadPoolExecutor(12) as ex:
        todo = dict(zip(pts, ex.map(lambda c: consulta(*pts[c]), pts)))
    res = {c: v[0] for c, v in todo.items()}
    if os.path.exists(ESTADO):
        E = json.load(open(ESTADO))
    else:   # bucle recién arrancado: se sigue con lo publicado
        for i in range(3):   # reintentos: si no se puede leer (salvo que no exista) no se empieza de cero
            try:
                r = requests.get("https://raw.githubusercontent.com/luiscampozano/simulador-mazar/satelite/temperaturas_estado.json", timeout=10)
                E = {} if r.status_code == 404 else (r.raise_for_status() or r.json()); break
            except Exception:
                if i == 2: raise
                time.sleep(3)
    if E.get("dia") != dia:
        E = {"dia": dia, "serie": {}, "lluvia": {}, "senal": {},
             "ayer": {"dia": E["dia"], "serie": E.get("serie", {}), "lluvia": E.get("lluvia", {}), "senal": E.get("senal", {})}
             if E.get("dia") else None}
    E.setdefault("lluvia", {}); E.setdefault("senal", {})
    for c, v in res.items():
        if v is None: continue
        s = E["serie"].setdefault(c, [])
        if not s or s[-1][0] != hm: s.append([hm] + v)   # [hora, °C, edad del dato (min), km a la estación, nº de estaciones]
    n_sen = 0
    for c, (_, lv, sv) in todo.items():
        if lv is not None:
            s = E["lluvia"].setdefault(c, [])
            if not s or s[-1][0] != hm: s.append([hm] + lv)
        for cod, nom, v in sv:   # una estación puede salir en dos ciudades: se guarda una vez por corrida (10 min)
            d = E["senal"].setdefault(cod, {"n": nom, "c": c, "s": []})
            if not d["s"] or d["s"][-1][0] != hm: d["s"].append([hm] + v); n_sen += 1
    json.dump(E, open(ESTADO + ".tmp", "w"), ensure_ascii=False, separators=(",", ":"))
    os.replace(ESTADO + ".tmp", ESTADO)   # escritura atómica
    print(f"temperaturas {hm}: {sum(v is not None for v in res.values())}/{len(pts)} ciudades; señales de {n_sen} estaciones")


if __name__ == "__main__":
    main()
