"""Demanda año por año y pico diario (Luis, 9–10 dic 2026).

Escribe registro/demanda_anual.json, que lee el panel "Año por año" de la pestaña Demanda real:
- anios: promedio de la demanda media diaria del balance del Cenace (historial/smec) y el día más alto, desde 2021
  (antes la serie guardada no cuadra: 2016–2017 por debajo de 2015, días negativos; queda en revisión).
- hasta: último día con balance; ytd: promedio del año en curso y del anterior hasta esa misma fecha (mes-día).
- picos: pico de media hora de cada día (MW y hora), calculado de serie_cenace.json (generación + importación −
  exportación), que se guarda desde el 12 nov 2026. Se acumula: serie_cenace guarda solo ~3 días.
Días con dato imposible (fuera de 0,5–1,35 × la mediana del año) no cuentan (p. ej. 17–18 jul 2025, "otros" ≈ 6.400 MW).
Uso: python3 scripts/demanda_anual.py  [--rellenar-git]  (lo segundo, una vez: picos desde el historial de git)."""
import datetime as dt, json, os, statistics as st, subprocess, sys

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SALIDA = os.path.join(RAIZ, "registro", "demanda_anual.json")
DESDE = 2021


def leer(ruta, defecto=None):
    try:
        with open(ruta, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return defecto


def dias_validos(anio):
    d = (leer(os.path.join(RAIZ, "historial", "smec", f"{anio}.json"), {}) or {}).get("dias") or {}
    v = {k: x["demanda"] for k, x in d.items() if isinstance(x, dict) and isinstance(x.get("demanda"), (int, float))}
    if not v:
        return {}
    med = st.median(v.values())
    return {k: a for k, a in v.items() if 0.5 * med <= a <= 1.35 * med}


def picos_de(puntos, picos):
    for k, p in (puntos or {}).items():
        d = p.get("d") if isinstance(p, dict) else None
        if not isinstance(d, (int, float)) or not (1500 <= d <= 9000):
            continue
        dia, hora = k[:10], k[11:16]
        if dia not in picos or d > picos[dia][0]:
            picos[dia] = [round(d, 1), hora]


def main():
    previo = leer(SALIDA, {}) or {}
    picos = dict(previo.get("picos") or {})
    if "--rellenar-git" in sys.argv:
        revs = subprocess.run(["git", "-C", RAIZ, "log", "--format=%H", "--", "serie_cenace.json"], capture_output=True, text=True).stdout.split()
        for r in revs:
            try:
                picos_de(json.loads(subprocess.run(["git", "-C", RAIZ, "show", f"{r}:serie_cenace.json"], capture_output=True, text=True).stdout).get("puntos"), picos)
            except Exception:
                pass
    picos_de((leer(os.path.join(RAIZ, "serie_cenace.json"), {}) or {}).get("puntos"), picos)

    anios, hasta, series = [], None, {}
    hoy_anio = None
    for f in sorted(os.listdir(os.path.join(RAIZ, "historial", "smec"))):
        if not f[:4].isdigit() or int(f[:4]) < DESDE:
            continue
        v = dias_validos(int(f[:4]))
        if not v:
            continue
        kmax = max(v, key=v.get)
        # serie del panel "2026 frente a años anteriores": promedio de 7 días por día del año (solo días válidos)
        ks = sorted(v)
        series[f[:4]] = [[int(dt.date.fromisoformat(k).strftime("%j")), round(st.mean(v[q] for q in ks[max(0, i - 6):i + 1]))] for i, k in enumerate(ks)]
        anios.append({"anio": int(f[:4]), "prom": round(st.mean(v.values())), "max": round(v[kmax]), "fecha": kmax, "dias": len(v)})
        hasta, hoy_anio = max(v), int(f[:4])
    ytd = {}
    if hasta:
        for a in (hoy_anio, hoy_anio - 1):
            v = [x for k, x in dias_validos(a).items() if k[5:] <= hasta[5:]]
            if v:
                ytd[str(a)] = round(st.mean(v))
    out = {"actualizado": hasta, "hasta": hasta, "anios": anios, "ytd": ytd, "picos": dict(sorted(picos.items())), "series": series,
           "nota": "Demanda media diaria del balance del Cenace (SMEC); picos de media hora desde el 12 nov 2026 (generación + importación − exportación)."}
    os.makedirs(os.path.dirname(SALIDA), exist_ok=True)
    with open(SALIDA, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print(f"demanda_anual: {len(anios)} años hasta {hasta}; {len(picos)} días con pico")


if __name__ == "__main__":
    main()
