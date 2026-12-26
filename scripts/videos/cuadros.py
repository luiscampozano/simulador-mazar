"""DataLab Ec · cuadros del satélite y datos del video diario de tormentas (Luis, 15 nov).
Día calendario de AYER (Ecuador): imágenes GOES-19 banda 13 de 06:00 a 06:00 del día siguiente (hasta donde haya) recortadas a la Costa, con los límites de
provincias, y las tormentas del día con su pista (rama satelite, tormentas_estado.json → "ayer").
Uso: python3 scripts/videos/cuadros.py <carpeta del proyecto Remotion> [AAAA-MM-DD]"""
import json, os, sys, time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import numpy as np
import requests
from PIL import Image, ImageDraw

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import satelite_ahora as S

PRO = sys.argv[1]
DIA = sys.argv[2] if len(sys.argv) > 2 else ((datetime.now(timezone.utc) - timedelta(hours=5)).date() - timedelta(days=1)).isoformat()
RAW = "https://raw.githubusercontent.com/luiscampozano/simulador-mazar/satelite/"
SEM = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
O, E, N, SS = -82.0, -77.0, 1.6, -4.2
MADRUGADA = 6   # Luis, 21 dic (videos de 1:30): el mapa sigue hasta las 06:00 del día siguiente; esas horas van como "24:10" … "30:00"
W = 1080; ESC = W / (E - O); H = int(round((N - SS) * ESC))
X = lambda lo: (lo - O) * ESC; Y = lambda la: (N - la) * ESC


def color(k):
    if k >= 290: return (8, 13, 18)
    if k > 245: g = int(20 + (290 - k) / 45 * 90); return (g, g + 6, g + 12)
    st = [(245, (70, 120, 170)), (235, (60, 170, 200)), (225, (80, 200, 110)), (215, (245, 215, 60)), (205, (255, 140, 40)), (195, (240, 50, 50)), (185, (200, 60, 255))]
    for (k1, c1), (k2, c2) in zip(st, st[1:]):
        if k >= k2:
            f = (k1 - k) / (k1 - k2); return tuple(int(a + (b - a) * f) for a, b in zip(c1, c2))
    return st[-1][1]


def h24(hl):
    """Hora del cuadro; la madrugada siguiente se cuenta de corrido ("25:20" = 01:20 del otro día)."""
    d = (hl.date() - datetime.fromisoformat(DIA).date()).days
    return f"{hl.hour + 24 * d:02d}:{hl.minute:02d}"


def medido(dia, h0, h1):
    """[[ciudad, mm promedio de estaciones, nº de estaciones, ¿faltan 3 horas o más? (se dice "al menos")]] de h0 a h1 (horas del día), con la regla de la página (Luis, 26 dic: la misma cifra en
    todo lo que mostramos): estaciones a ≤ 15 km del centro con al menos 3/4 de las horas de la más completa, que debe tener ≥ 3/4 del
    periodo. En periodos de 6 horas o menos, solo estaciones con todas las horas.
    Los aeropuertos no entran: su lluvia es una intensidad estimada, no milímetros medidos."""
    horas = [f"{h:02d}" for h in range(h0, h1)]; out = []

    def una(c):
        try:
            j = requests.get("https://datalabecuador.com/d/c/obs", params={"c": c}, timeout=40).json()
        except Exception:
            return None
        t = []
        for k, e in ((j.get("estaciones") or {}).get(dia) or {}).items():
            if "aeropuerto" in (str(k) + str(e.get("n"))).lower() or (e.get("km") is not None and e["km"] > 15): continue
            v = [e["h"][h][0] for h in horas if h in e.get("h", {}) and isinstance(e["h"][h][0], (int, float)) and 0 <= e["h"][h][0] < 150]
            t.append((len(v), sum(v)))
        mas = max([n for n, _ in t] or [0])
        t = [x for n, x in t if (n == len(horas) if len(horas) <= 6 else mas >= 0.75 * len(horas) and n >= 0.75 * mas)]
        return [c, round(sum(t) / len(t), 1), len(t), len(horas) - mas >= 3] if t else None
    with ThreadPoolExecutor(4) as ex:
        out = [x for x in ex.map(una, CIUDADES_OBS) if x and x[1] >= 0.5]
    return sorted(out, key=lambda x: -x[1])


CIUDADES_OBS = ["Guayaquil", "Durán", "Samborondón", "Daule/Nobol", "Milagro", "Babahoyo", "Quevedo", "Santo Domingo", "Esmeraldas",
                "Portoviejo", "Manta", "Bahía de Caráquez", "Santa Elena", "Machala"]


def main():
    E0 = requests.get(RAW + "tormentas_estado.json", timeout=60).json(); E_ = E0.get("ayer") or {}
    if E_.get("dia") != DIA:
        raise SystemExit(f"las tormentas de {DIA} no están (ayer guardado: {E_.get('dia')})")
    G = (requests.get(RAW + "tormentas_galapagos_estado.json", timeout=60).json().get("ayer") or {})
    R = requests.get("https://datalabecuador.com/3d/d/ecuador.json", timeout=120).json()
    try:
        loc = os.environ.get("ACUMULADA_LOCAL")   # la misma lluvia (PARDIG) que usa el video 3D: los dos videos dicen lo mismo
        A = json.load(open(loc)) if loc and os.path.exists(loc) else requests.get("https://datalabecuador.com/3d/d/acumulada.json", timeout=120).json()
        A = A if A.get("dia") == DIA else None
    except Exception:
        A = None
    lut = np.array([color(i + 150) for i in range(255)] + [(8, 13, 18)], dtype=np.uint8)
    j0, j1 = int(round((O + 82) / 0.05)), int(round((E + 82) / 0.05)); i0, i1 = int(round((2 - N) / 0.05)), int(round((2 - SS) / 0.05))
    ini = datetime.fromisoformat(DIA).replace(hour=11, tzinfo=timezone.utc)   # 06:00 Ecuador
    ks = []
    for h in range(18 + MADRUGADA + 1):
        if ini + timedelta(hours=h) > datetime.now(timezone.utc): break
        ks += [k for k in S.listar("ABI-L2-CMIPF", ini + timedelta(hours=h)) if "M6C13" in k]

    def una(k):
        for _ in range(3):
            try:
                T, t, _ = S.escena(k)
                return t, np.where(np.isfinite(T), np.clip(np.rint(T - 150), 0, 254), 255).astype(np.uint8)
            except Exception:
                time.sleep(2)
    with ThreadPoolExecutor(6) as ex:
        r = sorted([x for x in ex.map(una, ks) if x], key=lambda x: x[0])
    fin = ini + timedelta(hours=18 + MADRUGADA)
    r = [x for x in r if x[0] <= fin + timedelta(minutes=5)]
    os.makedirs(os.path.join(PRO, "public", "cuadros"), exist_ok=True)
    fr = []
    for t, a in r:
        hl = t - timedelta(hours=5)
        im = Image.fromarray(lut[a[i0:i1, j0:j1]]).resize((W, H), Image.BICUBIC)
        d = ImageDraw.Draw(im)
        for ring in R["limites"]:
            d.line([(X(lo), Y(la)) for lo, la in ring], fill=(170, 190, 205), width=2)
        n = h24(hl); im.save(os.path.join(PRO, "public", "cuadros", n.replace(":", "") + ".jpg"), quality=88); fr.append(n)
    T = E_.get("tormentas") or []
    tor = [{"id": s["id"], "fuerte": s.get("nivel_max") == "tormenta fuerte",
            "p": [[round(X(lo), 1), round(Y(la), 1), h] for la, lo, h in s.get("pista") or [] if O < lo < E and SS < la < N]} for s in T]
    # madrugada siguiente: tormentas que el robot ya sigue en el día nuevo (numeradas otra vez desde el 1)
    otro = (datetime.fromisoformat(DIA) + timedelta(days=1)).date().isoformat()
    if E0.get("dia") == otro:
        for s in E0.get("tormentas") or []:
            p = [[round(X(lo), 1), round(Y(la), 1), f"{int(h[:2]) + 24:02d}{h[2:]}"] for la, lo, h in s.get("pista") or [] if O < lo < E and SS < la < N and int(h[:2]) < MADRUGADA]
            if p: tor.append({"id": f"m{s['id']}", "fuerte": s.get("nivel_max") == "tormenta fuerte", "p": p})
    # 21 dic: la más grande y las notas salen solo de las tormentas que se ven en el mapa (antes podía ganar una de Colombia o el Oriente)
    en = {s["id"] for s in tor if s["p"]}; TV = [s for s in T if s["id"] in en]
    grande = max(TV, key=lambda s: s.get("area_max_km2") or 0) if TV else None
    notas = []
    for s in sorted(TV, key=lambda s: -(s.get("area_max_km2") or 0))[:7]:   # la más grande primero: gana si dos nacen a la misma hora
        if s.get("ya_estaba") or s["nace"] < "06:00": continue   # el video empieza a las 06:00
        notas.append([s["nace"], f"Nace la tormenta #{s['id']} {s.get('nace_donde', '')}".strip()])
    if grande:
        txt = f"La #{grande['id']} fue la más grande del mapa: {grande['area_max_km2']:,} km²".replace(",", ".") + (f" y {grande['rayos_max_15min']} rayos en 15 min" if grande.get("rayos_max_15min") else "")
        hora_fin = max([x for x in fr if x < "24:00"], default="23:50")
        notas.append([min(hora_fin, max((p[2] for p in next(t["p"] for t in tor if t["id"] == grande["id"])), default="12:00")), txt])
    if any(x >= "24:00" for x in fr):
        notas.append(["24:00", f"Empieza el {SEM[(datetime.fromisoformat(DIA) + timedelta(days=1)).weekday()]}: así siguió la madrugada (las tormentas se numeran de nuevo)"])
    vistas = {}
    for n_ in notas: vistas.setdefault(n_[0], n_)
    notas = sorted(vistas.values())
    ciudades = sorted({c for s in T for c in s.get("encima") or []})
    ciu = {"Guayaquil": (-2.19, -79.89), "Quevedo": (-1.03, -79.46), "Santo Domingo": (-0.25, -79.17), "Babahoyo": (-1.80, -79.53), "Milagro": (-2.13, -79.59),
           "Daule": (-1.87, -79.98), "Esmeraldas": (0.96, -79.65), "Manta": (-0.95, -80.73), "Santa Elena": (-2.23, -80.86), "Machala": (-3.26, -79.96)}
    # zonas donde más llovió: el momento en que la nube encima estuvo más fría (± 2 h) y dónde acercarse
    zonas = []
    esc = [(h24(t - timedelta(hours=5)), a) for t, a in r]
    for x in ((A or {}).get("nucleos") or [])[:3]:
        i, j = int((2 - x["lat"]) / 0.05), int((x["lon"] + 82) / 0.05)
        v = [(float(np.min(np.where(a[max(0, i - 2):i + 3, max(0, j - 2):j + 3] == 255, 254, a[max(0, i - 2):i + 3, max(0, j - 2):j + 3]))) + 150 - 273.15, h) for h, a in esc if h < "24:00"]
        if not v: continue
        k, h = min(v); nh = [q for q, _ in esc]; c = nh.index(h); s0 = max(0, min(c - 12, len(nh) - 25))
        zonas.append({"lugar": x["lugar"], "km": x.get("km"), "mm": x["mm"], "x": round(X(x["lon"]), 1), "y": round(Y(x["lat"]), 1), "hora": h, "tope": round(k), "cuadros": nh[s0:s0 + 25]})
    med = medido(DIA, 0, 24); mad = medido(otro, 0, MADRUGADA) if any(x >= "29:00" for x in fr) else []
    out = {"dia": DIA, "zonas": zonas, "pardig": "PARDIG" in ((A or {}).get("fuente") or ""), "medido": med[:5], "medido_madrugada": mad[:5], "W": W, "H": H, "cuadros": fr, "tormentas": tor, "grande": grande and grande["id"], "notas": notas,
           "ciudades": {k: [round(X(lo)), round(Y(la))] for k, (la, lo) in ciu.items()},
           "resumen": {"continente": len(T), "fuertes": sum(1 for s in T if s.get("nivel_max") == "tormenta fuerte"),
                       "galapagos": len(G.get("tormentas") or []) if G.get("dia") == DIA else None,
                       "ciudades": ciudades, "desde": E_.get("desde", "00:00"),
                       "nucleos": [[("cerca de " if (x.get("km") or 0) > 12 else "") + x["lugar"], x["mm"]] for x in (A or {}).get("nucleos", [])[:3]]}}
    json.dump(out, open(os.path.join(PRO, "src", "datos.json"), "w"), ensure_ascii=False)
    print(DIA, len(fr), "cuadros,", len(T), "tormentas; notas:", notas, "· zonas:", [(z["lugar"], z["mm"], z["hora"], z["tope"]) for z in zonas], "· medido:", med[:5], "· madrugada:", mad[:5])


if __name__ == "__main__":
    main()
