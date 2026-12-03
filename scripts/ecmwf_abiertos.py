"""DataLab Ec · ECMWF Open Data recortado al Ecuador (Luis, 3 dic 2026: "dale con todo").

Solo DATOS públicos (ECMWF Open Data, CC BY 4.0, sin clave): no hay método aquí. Baja de la corrida de las 00 UTC:
  - lluvia diaria de los 51 escenarios del ensamble con IA del ECMWF (AIFS-ENS) y de los 51 del IFS-ENS,
    para los días 0–6 (día = 01:00–01:00 de Ecuador, porque los pasos son de 6 h: 06 UTC a 06 UTC);
  - del IFS-ENS a las 18 UTC (13:00 de Ecuador) de los días 0–3: temperatura a 850 y 500 hPa y la divergencia
    del viento a 200 hPa (diferencias centradas en la malla de 0,25°), los 51 escenarios.
en 37 ciudades públicas (las mismas de la pestaña Probabilidades). Guarda ecmwf_od/<AAAA-MM-DD>_00.json y
ecmwf_od/ultimo.json en la rama `ecmwf-abiertos` (fuera de main, para no engordar el repo).
Atribución: "Contiene datos de ECMWF Open Data (CC BY 4.0)".
Uso: python3 scripts/ecmwf_abiertos.py [AAAA-MM-DD]   (por defecto la última corrida de las 00 UTC disponible)
"""
import json, math, os, sys, tempfile, time
from datetime import datetime, timedelta, timezone

import eccodes
from ecmwf.opendata import Client

CIUDADES = {"Quito": [-0.18, -78.47], "Guayaquil": [-2.19, -79.89], "Cuenca": [-2.9, -79.0], "Paute/Mazar": [-2.58, -78.62],
            "Gualaceo": [-2.89, -78.78], "Azogues": [-2.74, -78.85], "Ambato": [-1.24, -78.62], "Riobamba": [-1.67, -78.65],
            "Latacunga": [-0.93, -78.61], "Ibarra": [0.35, -78.12], "Tulcán": [0.81, -77.72], "Loja": [-3.99, -79.2],
            "Zamora": [-4.07, -78.95], "Macas": [-2.31, -78.12], "Puyo": [-1.49, -78.0], "Tena": [-0.99, -77.81],
            "El Coca": [-0.46, -76.99], "Nueva Loja": [0.08, -76.88], "Coca Codo/El Chaco": [-0.34, -77.81],
            "Esmeraldas": [0.96, -79.65], "Santo Domingo": [-0.25, -79.17], "Quevedo": [-1.03, -79.46], "Babahoyo": [-1.8, -79.53],
            "Portoviejo": [-1.05, -80.45], "Manta": [-0.95, -80.73], "Santa Elena": [-2.23, -80.86], "Machala": [-3.26, -79.96],
            "Milagro": [-2.13, -79.59], "Daule/Nobol": [-1.87, -79.98], "Guaranda": [-1.59, -79.0], "Durán": [-2.17, -79.83],
            "Samborondón": [-2.14, -79.87], "Bahía de Caráquez": [-0.598, -80.424], "Piñas": [-3.681, -79.681],
            "Puerto Ayora": [-0.74, -90.31], "Puerto Baquerizo Moreno": [-0.9, -89.61], "Puerto Villamil": [-0.96, -90.97]}
PASOS_LLUVIA = [6 + 24 * k for k in range(8)]          # 06 UTC de cada día: 7 días de lluvia
PASOS_ALTURA = [18 + 24 * k for k in range(4)]         # 18 UTC = 13:00 de Ecuador, días 0–3
EC = timezone(timedelta(hours=-5))
R_TIERRA = 6371000.0


def idx(lat, lon, la0, lo0, d, ni):
    """Fila y columna del punto de malla más cercano (malla regular que empieza en la0 norte y lo0)."""
    j = int(round((la0 - lat) / d))
    i = int(round(((lon - lo0) % 360) / d)) % ni
    return j, i


def leer_grib(ruta, quiero):
    """Recorre el GRIB mensaje a mensaje y devuelve {(param, nivel, paso, miembro): {ciudad: valores}}."""
    out = {}
    with open(ruta, "rb") as f:
        while True:
            h = eccodes.codes_grib_new_from_file(f)
            if h is None: break
            try:
                g = lambda k: eccodes.codes_get(h, k)
                ni, nj = g("Ni"), g("Nj"); d = g("iDirectionIncrementInDegrees")
                la0, lo0 = g("latitudeOfFirstGridPointInDegrees"), g("longitudeOfFirstGridPointInDegrees")
                par, paso = g("shortName"), int(str(g("stepRange")).split("-")[-1])
                nivel = g("level") if g("typeOfLevel") == "isobaricInhPa" else 0
                mie = g("number") if g("dataType") == "pf" else 0
                unidad = g("units")
                v = eccodes.codes_get_values(h).reshape(nj, ni)
                fac = 1000.0 if (par == "tp" and unidad == "m") else 1.0
                datos = {}
                for c, (la, lo) in CIUDADES.items():
                    j, i = idx(la, lo, la0, lo0, d, ni)
                    if quiero == "punto":
                        datos[c] = float(v[j, i]) * fac
                    else:   # vecinos para la divergencia: [norte, sur, oeste, este]
                        datos[c] = [float(v[j - 1, i]), float(v[j + 1, i]), float(v[j, (i - 1) % ni]), float(v[j, (i + 1) % ni]), d]
                out[(par, nivel, paso, mie)] = datos
            finally:
                eccodes.codes_release(h)
    return out


def bajar(cliente, destino, **req):
    for intento in range(3):
        try:
            return cliente.retrieve(target=destino, **req)
        except Exception as e:
            print(f"  reintento {intento + 1}: {str(e)[:160]}")
            time.sleep(20 * (intento + 1))
    raise SystemExit("ECMWF Open Data no respondió")


def main():
    fecha = sys.argv[1] if len(sys.argv) > 1 else None
    tmp = tempfile.mkdtemp()
    res = {"fuente": "ECMWF Open Data (CC BY 4.0): AIFS-ENS e IFS-ENS, corrida de las 00 UTC",
           "nota": "Día = 06 UTC a 06 UTC (01:00–01:00 de Ecuador). Lluvia en mm por escenario (AIFS-ENS: control + 50; IFS-ENS: 50 perturbados; el control del IFS-ENS no está en Open Data para estos pasos). "
                   "Altura: 18 UTC (13:00 de Ecuador); t850/t500 en °C; div200 en 1e-5 s⁻¹.",
           "ciudades": {c: {"la": v[0], "lo": v[1]} for c, v in CIUDADES.items()}}
    corrida = None
    for nombre, modelo in (("aifs_ens", "aifs-ens"), ("ifs_ens", "ifs")):
        cl = Client(source="ecmwf", model=modelo)
        kw = dict(type=(["cf", "pf"] if modelo == "aifs-ens" else ["pf"]), param="tp", step=PASOS_LLUVIA, time=0)
        if fecha: kw["date"] = fecha
        r = bajar(cl, f"{tmp}/{nombre}_tp.grib2", stream="enfo", **kw)
        corrida = corrida or r.datetime
        if r.datetime != corrida: raise SystemExit(f"corridas distintas: {corrida} vs {r.datetime}")
        G = leer_grib(f"{tmp}/{nombre}_tp.grib2", "punto")
        mies = sorted({k[3] for k in G})
        dias = {}
        for k in range(7):
            p0, p1 = PASOS_LLUVIA[k], PASOS_LLUVIA[k + 1]
            dia = (corrida + timedelta(hours=p0)).date().isoformat()   # 06 UTC del día = 01:00 de Ecuador de ese día
            for c in CIUDADES:
                xs = [round(max(0.0, G[("tp", 0, p1, m)][c] - G[("tp", 0, p0, m)][c]), 1)
                      for m in mies if ("tp", 0, p1, m) in G and ("tp", 0, p0, m) in G]
                res["ciudades"][c].setdefault(nombre, {})[dia] = xs
        print(f"{nombre}: {len(mies)} escenarios, {len(G)} campos")
    # altura (IFS-ENS)
    cl = Client(source="ecmwf", model="ifs")
    kw = dict(type=["pf"], step=PASOS_ALTURA, time=0, stream="enfo", levtype="pl")
    if fecha: kw["date"] = fecha
    bajar(cl, f"{tmp}/t.grib2", param="t", levelist=[850, 500], **kw)
    bajar(cl, f"{tmp}/uv.grib2", param=["u", "v"], levelist=[200], **kw)
    T = leer_grib(f"{tmp}/t.grib2", "punto")
    UV = leer_grib(f"{tmp}/uv.grib2", "vecinos")
    mies = sorted({k[3] for k in T})
    for p in PASOS_ALTURA:
        dia = (corrida + timedelta(hours=p)).date().isoformat()
        for c, (la, lo) in CIUDADES.items():
            fila = {"t850": [], "t500": [], "div200": []}
            for m in mies:
                if ("t", 850, p, m) in T and ("t", 500, p, m) in T:
                    fila["t850"].append(round(T[("t", 850, p, m)][c] - 273.15, 1))
                    fila["t500"].append(round(T[("t", 500, p, m)][c] - 273.15, 1))
                u, v = UV.get(("u", 200, p, m), {}).get(c), UV.get(("v", 200, p, m), {}).get(c)
                if u and v:
                    d = math.radians(u[4])
                    dx = 2 * d * R_TIERRA * math.cos(math.radians(la)); dy = 2 * d * R_TIERRA
                    div = (u[3] - u[2]) / dx + (v[0] - v[1]) / dy   # du/dx + dv/dy (v[0] es el vecino norte)
                    fila["div200"].append(round(div * 1e5, 2))
            res["ciudades"][c].setdefault("altura_13h", {})[dia] = fila
    res["corrida"] = corrida.strftime("%Y-%m-%dT%H:%MZ")
    res["generado"] = datetime.now(EC).isoformat(timespec="minutes")
    os.makedirs("ecmwf_od", exist_ok=True)
    nombre = f"ecmwf_od/{corrida.date().isoformat()}_00.json"
    for ruta in (nombre, "ecmwf_od/ultimo.json"):
        json.dump(res, open(ruta, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    g = res["ciudades"]["Guayaquil"]
    d1 = sorted(g["aifs_ens"])[1]
    pa = sum(x >= 20 for x in g["aifs_ens"][d1]) / max(1, len(g["aifs_ens"][d1]))
    pi = sum(x >= 20 for x in g["ifs_ens"][d1]) / max(1, len(g["ifs_ens"][d1]))
    print(f"{nombre}: Guayaquil {d1} P(≥20 mm) AIFS-ENS {pa:.0%} · IFS-ENS {pi:.0%}; "
          f"t850−t500 mediana {sorted(a - b for a, b in zip(g['altura_13h'][d1]['t850'], g['altura_13h'][d1]['t500']))[25]:.1f} °C")


if __name__ == "__main__":
    main()
