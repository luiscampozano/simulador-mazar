"""Detector de caídas bruscas de demanda del SNI (15 dic 2026, tras la caída de −355 MW a las 13:30). Horas de Ecuador.
Lee serie_cenace.json (media hora, datos públicos del Cenace) y anota en registro/caidas_demanda.json cada vez que la
demanda baja ≥ UMBRAL MW de una media hora a la siguiente. Si en la media hora siguiente recupera ≥ 60 % de lo perdido,
la marca "breve" (típico de una desconexión de línea/subestación o de un corte automático de carga); si no, "sostenida".
Solo registra (no avisa, no cambia la página). Umbrales CONGELADOS el 15 dic 2026."""
import json, os
from datetime import datetime, timedelta

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERIE = os.path.join(RAIZ, "serie_cenace.json")
OUT = os.path.join(RAIZ, "registro", "caidas_demanda.json")
UMBRAL = 300.0       # MW en 30 min (congelado 15 dic 2026)
RECUPERA = 0.60      # fracción recuperada en la media hora siguiente para llamarla "breve"


def main():
    p = (json.load(open(SERIE, encoding="utf-8")) or {}).get("puntos") or {}
    ks = sorted(p)
    try:
        log = json.load(open(OUT, encoding="utf-8"))
    except Exception:
        log = {"nota": __doc__.strip(), "umbral_mw": UMBRAL, "congelado": "2026-12-15", "eventos": []}
    vistos = {e["hora"] for e in log["eventos"]}
    nuevos = 0
    for a, b in zip(ks, ks[1:]):
        ta, tb = datetime.fromisoformat(a), datetime.fromisoformat(b)
        if tb - ta != timedelta(minutes=30) or b in vistos:
            continue
        da, db = p[a].get("d"), p[b].get("d")
        if da is None or db is None or da - db < UMBRAL:
            continue
        caida = da - db
        c = (tb + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M")
        dc = (p.get(c) or {}).get("d")
        tipo = "pendiente" if dc is None else ("breve" if dc - db >= RECUPERA * caida else "sostenida")
        cambio = {k: round((p[b].get(k) or 0) - (p[a].get(k) or 0), 1) for k in ("h", "t", "i", "r", "e")}
        log["eventos"].append({"hora": b, "antes_mw": round(da, 1), "despues_mw": round(db, 1), "caida_mw": round(caida, 1),
                               "siguiente_mw": None if dc is None else round(dc, 1), "tipo": tipo, "cambio_por_fuente": cambio,
                               "madrugada": "05:30" <= b[11:16] <= "06:30"})   # bajada normal al apagarse el alumbrado público
        nuevos += 1
    for e in log["eventos"]:   # completa los "pendiente" cuando llega la media hora siguiente
        if e["tipo"] == "pendiente":
            c = (datetime.fromisoformat(e["hora"]) + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M")
            dc = (p.get(c) or {}).get("d")
            if dc is not None:
                e["siguiente_mw"] = round(dc, 1)
                e["tipo"] = "breve" if dc - e["despues_mw"] >= RECUPERA * e["caida_mw"] else "sostenida"
    log["eventos"].sort(key=lambda e: e["hora"])
    log["actualizado"] = (datetime.utcnow() - timedelta(hours=5)).isoformat(timespec="minutes") + "-05:00"
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(log, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"caidas_demanda: {nuevos} nuevas, {len(log['eventos'])} en total")


if __name__ == "__main__":
    main()
