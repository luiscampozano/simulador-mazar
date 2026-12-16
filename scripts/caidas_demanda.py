"""Detector de caídas bruscas de demanda del SNI (15 dic 2026, tras la caída de −355 MW a las 13:30). Horas de Ecuador.
Lee serie_cenace.json (media hora, datos públicos del Cenace) y anota en registro/caidas_demanda.json cada vez que la
demanda baja ≥ UMBRAL MW de una media hora a la siguiente. Si en la media hora siguiente recupera ≥ 60 % de lo perdido,
la marca "breve" (típico de una desconexión de línea/subestación o de un corte automático de carga); si no, "sostenida".
Solo registra (no avisa, no cambia la página). Umbrales CONGELADOS el 15 dic 2026.
También marca "techos": noches en que la demanda atendida casi no varía (< 15 MW) en ≥ 4 lecturas seguidas de media hora (≥ 1,5 h) entre 18:00 y 21:30,
señal posible de cortes de carga (la demanda del Cenace es la atendida: no cuenta lo cortado). Congelado 16 dic 2026."""
import json, os
from datetime import datetime, timedelta

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERIE = os.path.join(RAIZ, "serie_cenace.json")
OUT = os.path.join(RAIZ, "registro", "caidas_demanda.json")
UMBRAL = 300.0       # MW en 30 min (congelado 15 dic 2026)
TECHO_MW = 15.0      # "techo plano": la demanda varía < 15 MW durante ≥ 4 medias horas seguidas entre 18:00 y 21:30 (congelado 16 dic 2026)
TECHO_PUNTOS = 4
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
    # Techo plano en hora pico (16 dic: cortes a hogares en la hora pico del 15 dic; la demanda atendida se queda pegada a un techo)
    log.setdefault("techos", [])
    log["techo_regla"] = {"mw": TECHO_MW, "puntos": TECHO_PUNTOS, "ventana": "18:00-21:30", "congelado": "2026-12-16", "estado": "sombra: solo registro, decidir con >= 14 noches"}
    dias = sorted({k[:10] for k in ks})
    vistos_t = {t["dia"] for t in log["techos"]}
    for dia in dias:
        if dia in vistos_t:
            continue
        hs = [f"{dia}T{h:02d}:{m:02d}" for h in range(18, 22) for m in (0, 30) if (h, m) <= (21, 30)]
        if not all(h in p and p[h].get("d") is not None for h in hs):
            continue   # aún no hay toda la noche
        mejor = None
        for i in range(len(hs) - TECHO_PUNTOS + 1):
            for j in range(len(hs), i + TECHO_PUNTOS - 1, -1):
                v = [p[h]["d"] for h in hs[i:j]]
                if max(v) - min(v) < TECHO_MW:
                    if mejor is None or j - i > mejor[1] - mejor[0]:
                        mejor = (i, j)
                    break
        if mejor:
            v = [p[h]["d"] for h in hs[mejor[0]:mejor[1]]]
            log["techos"].append({"dia": dia, "desde": hs[mejor[0]][11:], "hasta": hs[mejor[1] - 1][11:], "medias_horas": len(v),
                                  "nivel_mw": round(sum(v) / len(v), 1), "variacion_mw": round(max(v) - min(v), 1),
                                  "importacion_max_mw": round(max((p[h].get("i") or 0) for h in hs[mejor[0]:mejor[1]]), 1)})
        else:
            log["techos"].append({"dia": dia, "sin_techo": True})
    log["techos"].sort(key=lambda t: t["dia"])
    log["eventos"].sort(key=lambda e: e["hora"])
    log["actualizado"] = (datetime.utcnow() - timedelta(hours=5)).isoformat(timespec="minutes") + "-05:00"
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(log, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"caidas_demanda: {nuevos} nuevas, {len(log['eventos'])} en total")


if __name__ == "__main__":
    main()
