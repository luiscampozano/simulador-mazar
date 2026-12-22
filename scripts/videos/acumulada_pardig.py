"""DataLab Ec · video "Lluvia del día 3D" con los totales de PARDIG (Luis, 19 dic 2026).

La sombra PARDIG pasó su criterio congelado (19 dic: error típico diario 6,6 mm vs 12,1 de la estimación satelital,
gana 13 de 20 días fuera de muestra). Solo para el VIDEO: la página /3d/acumulada/ sigue igual.

Qué hace: toma la lluvia del día 3D publicada (24 horas, GOES-19 corregido con estaciones del Inamhi) y cambia el TOTAL
de cada celda por el de PARDIG-NRT (Google, CC BY 4.0), conservando el reparto por hora del satélite para la animación.
Cerca de las ciudades donde la lluvia 3D ya se corrigió con estaciones (peso e^-(d/15 km)²) se respeta ese valor.
Si PARDIG no tiene el día completo (≥ 90 de 96 cuartos de hora) o la lluvia 3D publicada es de otro día, no hace nada
y el video sale como antes.

Uso: python acumulada_pardig.py <AAAA-MM-DD> <carpeta>   → escribe <carpeta>/acumulada.json y <carpeta>/pagina.html
     (el paso del video exporta DATOS_LOCAL y PAGINA_LOCAL si ambos archivos existen).
"""
import base64, json, math, os, re, sys, urllib.request

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import sombra_pardig as SP   # noqa: E402  (misma lectura de PARDIG que la sombra)

URL_D = "https://datalabecuador.com/3d/d/acumulada.json"
URL_P = "https://datalabecuador.com/3d/acumulada/"
FIRMA_VIEJA = "@DataLabEc · satélite GOES-19"
FIRMA_NUEVA = "@DataLabEc · lluvia: PARDIG-NRT © Google (CC BY 4.0) y GOES-19"
SIGMA_KM = 15.0
CIUDADES = {"Guayaquil": (-2.19, -79.89), "Samborondón": (-2.14, -79.87), "Durán": (-2.17, -79.83), "Daule/Nobol": (-1.87, -79.98),
            "Milagro": (-2.13, -79.59), "Babahoyo": (-1.80, -79.53), "Quevedo": (-1.03, -79.46), "Santo Domingo": (-0.25, -79.17),
            "Santa Elena": (-2.23, -80.86), "Machala": (-3.26, -79.96), "Manta": (-0.95, -80.73), "Portoviejo": (-1.05, -80.45),
            "Esmeraldas": (0.96, -79.65)}
PUEBLOS = {"Naranjal": (-2.67, -79.62), "Balzar": (-1.36, -79.90), "El Empalme": (-1.04, -79.64), "Vinces": (-1.56, -79.75),
           "Ventanas": (-1.44, -79.46), "Naranjito": (-2.17, -79.46), "Bucay": (-2.20, -79.14), "La Troncal": (-2.42, -79.34),
           "Pedro Carbo": (-1.82, -80.24), "Playas": (-2.63, -80.39), "Salinas": (-2.21, -80.96), "Jipijapa": (-1.35, -80.58),
           "Chone": (-0.70, -80.09), "El Carmen": (-0.27, -79.46), "Pasaje": (-3.33, -79.81), "Santa Rosa": (-3.45, -79.96),
           "Huaquillas": (-3.48, -80.24), "Puerto López": (-1.56, -80.81), "Pedernales": (0.07, -80.05), "Atacames": (0.87, -79.85),
           "Quinindé": (0.33, -79.47), "La Concordia": (0.01, -79.40), "Buena Fe": (-0.89, -79.49), "Valencia": (-0.95, -79.35),
           "Mocache": (-1.19, -79.51), "Palenque": (-1.44, -79.76), "Pueblo Viejo": (-1.53, -79.53), "Catarama": (-1.57, -79.47),
           "Montalvo": (-1.79, -79.29), "Simón Bolívar": (-2.00, -79.49), "El Triunfo": (-2.33, -79.40), "Balao": (-2.91, -79.82),
           "Tenguel": (-3.00, -79.79), "El Guabo": (-3.24, -79.83), "Arenillas": (-3.56, -80.07), "Yaguachi": (-2.10, -79.70),
           "Jujan": (-1.89, -79.56), "Colimes": (-1.55, -80.01), "Palestina": (-1.63, -79.98), "Santa Lucía": (-1.72, -79.98),
           "Salitre": (-1.83, -79.82), "Baba": (-1.78, -79.68), "Echeandía": (-1.43, -79.28), "Caluma": (-1.63, -79.26),
           "Bahía de Caráquez": (-0.60, -80.42), "Muisne": (0.61, -80.02), "San Lorenzo": (1.29, -78.84), "Rocafuerte": (-0.92, -80.45),
           "Tosagua": (-0.79, -80.23), "Calceta": (-0.85, -80.16), "Flavio Alfaro": (-0.40, -79.90), "Paján": (-1.56, -80.43),
           "Olmedo": (-1.40, -80.21), "Lomas de Sargentillo": (-1.88, -80.08), "Isidro Ayora": (-1.88, -80.15),
           "Jama": (-0.20, -80.26), "Canoa": (-0.464, -80.456), "San Vicente": (-0.59, -80.41), "Montecristi": (-1.05, -80.66), "Santa Ana": (-1.21, -80.37),
           "Borbón": (1.09, -78.99), "Junín": (-0.93, -80.21), "Manglaralto": (-1.85, -80.75), "Pichincha": (-1.05, -79.82),
           "Puerto Bolívar": (-3.27, -80.00), "Ponce Enríquez": (-3.05, -79.74), "Marcelino Maridueña": (-2.20, -79.42)}


def km(a, b, c, d):
    return math.hypot((a - c) * 110.6, (b - d) * 111.3 * math.cos(math.radians((a + c) / 2)))


def bajar(url, t=120):
    req = urllib.request.Request(url, headers={"User-Agent": "DataLabEc-video"})
    with urllib.request.urlopen(req, timeout=t) as r:
        return r.read()


def en_tierra():
    """Función (lat, lon) → True si el punto está en tierra firme (Natural Earth 1:50 M, dominio público; la costa es aproximada, ± unos km)."""
    G = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "ecuador_ne50m.geojson"), encoding="utf8"))
    pol = []
    for f in G.get("features", [G]):
        g = f.get("geometry", f); pol += [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]

    def dentro(la, lo):
        for p in pol:
            r = p[0]; c = False
            for (x1, y1, *_), (x2, y2, *_) in zip(r, r[1:] + r[:1]):
                if (y1 > la) != (y2 > la) and lo < (x2 - x1) * (la - y1) / (y2 - y1) + x1: c = not c
            if c: return True
        return False
    return dentro


def nucleos_ciudades(tot, n0, o0, paso):
    """Igual que la lluvia 3D: máximos ≥ 60 km entre sí, ≤ 40 km de un lugar conocido, solo la Costa; total por ciudad."""
    L = {**CIUDADES, **PUEBLOS}
    la = n0 - paso * (np.arange(tot.shape[0]) + 0.5); lo = o0 + paso * (np.arange(tot.shape[1]) + 0.5)
    tierra = en_tierra()   # 22 dic: "Pedernales 152 mm" y "Manta 84 mm" eran puntos en el mar; los primeros lugares son solo de tierra firme
    nuc = []
    for idx in np.argsort(tot, axis=None)[::-1]:
        i, j = divmod(int(idx), tot.shape[1])
        if tot[i, j] < 15 or len(nuc) >= 6: break
        if not (-81.3 <= lo[j] <= -78.8 and -4.0 <= la[i] <= 1.3): continue
        if not tierra(la[i], lo[j]): continue
        nom, d = min(((k, km(la[i], lo[j], *v)) for k, v in L.items()), key=lambda x: x[1])
        if d > 40: continue
        if all(km(la[i], lo[j], x["lat"], x["lon"]) >= 60 for x in nuc):
            nuc.append({"lat": round(float(la[i]), 3), "lon": round(float(lo[j]), 3), "mm": round(float(tot[i, j])),
                        "lugar": nom, "km": round(d)})
    ciu = {}
    for c, (a, b) in CIUDADES.items():
        i, j = int((n0 - a) / paso + 1e-6), int((b - o0) / paso + 1e-6)
        if 0 <= i < tot.shape[0] and 0 <= j < tot.shape[1]: ciu[c] = round(float(tot[i, j]), 1)
    return nuc, ciu


def muestrear(P, la, lo):
    """Bilineal sobre la malla PARDIG (0,1°; celda (i, j) = (lat0 + 0,1 i, lon0 + 0,1 j))."""
    lat0, lon0 = -90 + 0.1 * SP.I0, 0.1 * SP.J0 - 360
    fi = np.clip((la - lat0) / 0.1, 0, P.shape[0] - 1.001); fj = np.clip((lo - lon0) / 0.1, 0, P.shape[1] - 1.001)
    FI, FJ = np.meshgrid(fi, fj, indexing="ij"); i0 = FI.astype(int); j0 = FJ.astype(int); di = FI - i0; dj = FJ - j0
    return (P[i0, j0] * (1 - di) * (1 - dj) + P[i0 + 1, j0] * di * (1 - dj) + P[i0, j0 + 1] * (1 - di) * dj + P[i0 + 1, j0 + 1] * di * dj)


def main():
    dia, out = sys.argv[1], sys.argv[2]
    A = json.loads(bajar(URL_D))
    if A.get("dia") != dia:
        print(f"lluvia 3D publicada es de {A.get('dia')}, no de {dia}: video sin PARDIG"); return
    if A.get("desde") not in (None, "00:00"):   # día parcial: PARDIG suma el día entero y no coincidiría con el rótulo
        print(f"lluvia 3D publicada empieza a las {A.get('desde')}: video sin PARDIG"); return
    P, n = SP.pardig_dia(dia)
    if P is None or n < 90:
        print(f"PARDIG {dia}: {n}/96 cuartos de hora: video sin PARDIG"); return
    F, C, n0, o0, paso = A["filas"], A["cols"], A["n"], A["o"], A["paso"]
    H = np.array([np.frombuffer(base64.b64decode(h), np.uint8).reshape(F, C) for h in A["horas"]], dtype=np.float32) / 2.0
    S = H.sum(0)
    la = n0 - paso * (np.arange(F) + 0.5); lo = o0 + paso * (np.arange(C) + 0.5)
    Pd = muestrear(P, la, lo)
    W = np.zeros((F, C), np.float32)
    LA, LO = np.meshgrid(la, lo, indexing="ij")
    for c in (A.get("estaciones") or {}):
        if c in CIUDADES:
            a, b = CIUDADES[c]
            d = np.hypot((LA - a) * 110.6, (LO - b) * 111.3 * math.cos(math.radians(a)))
            W = np.maximum(W, np.exp(-(d / SIGMA_KM) ** 2))
    T = W * S + (1 - W) * Pd
    hay = np.array(A.get("horas_con_datos") or [1] * 24, bool)
    G = np.where(S >= 0.5, T / np.maximum(S, 1e-6), 0)[None] * H
    vacio = (S < 0.5) & (T >= 0.5)
    if hay.any():
        G[hay] += np.where(vacio, T / hay.sum(), 0)[None]
    G = np.clip(G, 0, 127.5)
    q = np.round(G * 2).astype(np.uint8)
    tot = q.astype(np.float32).sum(0) / 2.0
    nuc, ciu = nucleos_ciudades(tot, n0, o0, paso)
    A.update({"horas": [base64.b64encode(x.tobytes()).decode() for x in q], "max_mm": round(float(tot.max())),
              "nucleos": nuc, "ciudades": ciu,
              "fuente": "PARDIG-NRT © Google LLC (CC BY 4.0, experimental), repartida por hora con GOES-19 (NOAA) y "
                        "corregida con estaciones del Inamhi cerca de las ciudades. Modificado por DataLab Ec."})
    os.makedirs(out, exist_ok=True)
    fd, fp = os.path.join(out, "acumulada.json"), os.path.join(out, "pagina.html")
    html = bajar(URL_P).decode("utf8")
    if FIRMA_VIEJA not in html:
        print("no encontré la firma del video en la página: video sin PARDIG"); return
    json.dump(A, open(fd, "w"), ensure_ascii=False, separators=(",", ":"))
    html = html.replace(FIRMA_VIEJA, FIRMA_NUEVA)
    # Luis 19 dic: los primeros lugares son estimación (PARDIG también falla a veces: 18 dic Esmeraldas 159,7 vs 14,8 medido)
    html = html.replace('<div id="top"></div>', '<div style="font-size:12px;opacity:.8;margin:6px 0 2px">Donde más llovió en tierra firme (estimación):</div><div id="top"></div>', 1)
    html = re.sub(r'<div class="txt">Donde más alto, más llovió\..*?</div>',
                  '<div class="txt">Donde más alto, más llovió. Estimación PARDIG-NRT (Google, experimental) repartida por hora con el satélite '
                  'GOES-19 y ajustada con estaciones del Inamhi cerca de las ciudades. Es una estimación.</div>', html, count=1, flags=re.S)
    # si el punto está lejos del pueblo, decirlo ("cerca de …")
    CE = '${x.km > 12 ? "cerca de " : ""}'
    for v, nv in (("(A.nucleos || []).slice(0, 3)", "(A.nucleos || []).slice(0, 6)"),                      # el video recorre hasta 6 lugares…
                  ('getElementById("top").innerHTML = NUC.map(', 'getElementById("top").innerHTML = NUC.slice(0, 3).map('),   # …y la lista muestra 3
                  ("<span>${x.lugar}<small>", "<span>" + CE + "${x.lugar}<small>"),
                  ("<span>${escH(x.lugar)} ${x.mm} mm", "<span>" + CE + "${escH(x.lugar)} ${x.mm} mm")):
        if v in html: html = html.replace(v, nv, 1)
        else: print("aviso: la página cambió, no encontré", v[:50])
    open(fp, "w", encoding="utf8").write(html)
    print(f"PARDIG {dia}: {n}/96 · máx {A['max_mm']} mm · núcleos", [(x["lugar"], x["mm"]) for x in nuc], "· ciudades", ciu)


if __name__ == "__main__":
    main()
