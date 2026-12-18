"""Descargas en vivo del clima para el repo privado (Luis 18 dic: "los minutos no nos dan").
Baja lo mismo que hacía clima/registrar.py del repo privado, solo datos públicos y sin procesar:
  - estaciones del Inamhi en tiempo real alrededor de cada ciudad (servicios.inamhi.gob.ec, tiempo-real), cada corrida;
  - pronóstico diario de 7 modelos globales (Open-Meteo), cada corrida.
Guarda cada respuesta tal cual, con la misma dirección (URL) que pide el privado, en /tmp/vivo/*.json.gz; el workflow las
sube a la versión "descargas-clima" del repo (sin crecer el historial de git). El privado las usa si son recientes y, si no,
las baja él mismo como antes: la calidad no cambia."""
import gzip, json, os, sys, time
from datetime import datetime, timedelta, timezone
import requests

EC = timezone(timedelta(hours=-5))
# Mismas ciudades públicas que la página del clima (coordenadas idénticas a las del privado: las URL deben coincidir).
PUNTOS = {
    "Quito": (-0.18, -78.47), "Guayaquil": (-2.19, -79.89), "Cuenca": (-2.90, -79.00), "Paute/Mazar": (-2.58, -78.62),
    "Gualaceo": (-2.89, -78.78), "Azogues": (-2.74, -78.85), "Ambato": (-1.24, -78.62), "Riobamba": (-1.67, -78.65),
    "Latacunga": (-0.93, -78.61), "Ibarra": (0.35, -78.12), "Tulcán": (0.81, -77.72), "Loja": (-3.99, -79.20),
    "Zamora": (-4.07, -78.95), "Macas": (-2.31, -78.12), "Puyo": (-1.49, -78.00), "Tena": (-0.99, -77.81),
    "El Coca": (-0.46, -76.99), "Nueva Loja": (0.08, -76.88), "Coca Codo/El Chaco": (-0.34, -77.81),
    "Esmeraldas": (0.96, -79.65), "Santo Domingo": (-0.25, -79.17), "Quevedo": (-1.03, -79.46),
    "Babahoyo": (-1.80, -79.53), "Portoviejo": (-1.05, -80.45), "Manta": (-0.95, -80.73), "Santa Elena": (-2.23, -80.86),
    "Machala": (-3.26, -79.96), "Milagro": (-2.13, -79.59), "Daule/Nobol": (-1.87, -79.98), "Guaranda": (-1.59, -79.00),
    "Durán": (-2.17, -79.83), "Samborondón": (-2.14, -79.87),
    "Bahía de Caráquez": (-0.598, -80.424), "Piñas": (-3.681, -79.681),
    "Puerto Ayora": (-0.74, -90.31), "Puerto Baquerizo Moreno": (-0.90, -89.61), "Puerto Villamil": (-0.96, -90.97),
}
EXTRA = []   # las consultas extra de estaciones sueltas las sigue haciendo el privado (son 1–2 y no hace falta publicarlas)
MODELOS = ["ecmwf_ifs025", "gfs_seamless", "icon_seamless", "gem_seamless", "jma_seamless", "meteofrance_seamless", "ukmo_seamless"]
S = requests.Session(); S.headers["User-Agent"] = "DataLab Ec (registro de clima)"
OUT = "/tmp/vivo"


def _json(url, intentos=3):
    for i in range(intentos):
        try:
            r = S.get(url, timeout=40); r.raise_for_status(); return r.json()
        except Exception as e:
            err = e; time.sleep(3 * (i + 1))
    raise err


def _guardar(nombre, d):
    os.makedirs(OUT, exist_ok=True)
    with gzip.open(os.path.join(OUT, nombre), "wt", encoding="utf-8") as f: json.dump(d, f, ensure_ascii=False, separators=(",", ":"))


def estaciones(ahora):
    from concurrent.futures import ThreadPoolExecutor
    datos, fallas = {}, {}
    coords = list(PUNTOS.values()) + EXTRA
    urls = list(dict.fromkeys(f"https://servicios.inamhi.gob.ec/wp-json/inamhi/v1/tiempo-real?lat={la}&lon={lo}" for la, lo in coords))
    def uno(url):   # 4 a la vez (desde GitHub el Inamhi responde lento: en serie no alcanzaba el tiempo)
        try: return url, _json(url, intentos=2), None
        except Exception as e: return url, None, str(e)[:120]
    with ThreadPoolExecutor(4) as ex:
        for url, j, err in ex.map(uno, urls):
            if j is not None: datos[url] = j
            else: fallas[url] = err
    _guardar("estaciones.json.gz", {"generado": datetime.now(EC).isoformat(timespec="seconds"), "datos": datos, "fallas": fallas})
    print(f"Estaciones: {len(datos)}/{len(set(coords))} consultas")


def pronosticos(ahora):
    lat = ",".join(str(v[0]) for v in PUNTOS.values()); lon = ",".join(str(v[1]) for v in PUNTOS.values())
    datos, fallas = {}, {}
    for m in MODELOS:
        url = ("https://api.open-meteo.com/v1/forecast?latitude=" + lat + "&longitude=" + lon +
               "&daily=precipitation_sum,temperature_2m_max,temperature_2m_min&forecast_days=7"
               "&timezone=America%2FGuayaquil&models=" + m)
        try: datos[url] = _json(url)
        except Exception as e: fallas[m] = str(e)[:120]
        time.sleep(8)
    _guardar("pronosticos.json.gz", {"generado": datetime.now(EC).isoformat(timespec="seconds"), "datos": datos, "fallas": fallas})
    print(f"Pronósticos: {len(datos)}/{len(MODELOS)} modelos")


def subir():
    """Reemplaza los .json.gz en la versión "descargas-clima" (API de GitHub, sin gh; Luis 18 dic: en el bucle de espejo-goes)."""
    repo = os.environ.get("GITHUB_REPOSITORY", "luiscampozano/simulador-mazar"); api = f"https://api.github.com/repos/{repo}"
    gh = requests.Session(); gh.headers.update({"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}", "Accept": "application/vnd.github+json"})
    r = gh.get(f"{api}/releases/tags/descargas-clima", timeout=30); r.raise_for_status(); rel = r.json()
    for f in sorted(os.listdir(OUT)):
        if not f.endswith(".json.gz"): continue
        for a in rel.get("assets") or []:
            if a["name"] == f: gh.delete(f"{api}/releases/assets/{a['id']}", timeout=30)
        with open(os.path.join(OUT, f), "rb") as fh:
            u = gh.post(rel["upload_url"].split("{")[0], params={"name": f}, data=fh.read(),
                        headers={"Content-Type": "application/octet-stream"}, timeout=60)
        print(f"subido {f}: {u.status_code}")


if __name__ == "__main__":
    ahora = datetime.now(EC)
    try: estaciones(ahora)
    except Exception as e: print("estaciones falló:", str(e)[:120])
    if "--pronosticos" in sys.argv:
        try: pronosticos(ahora)
        except Exception as e: print("pronósticos falló:", str(e)[:120])
    if "--subir" in sys.argv: subir()
