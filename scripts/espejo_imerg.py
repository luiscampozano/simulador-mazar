"""DataLab Ec · ESPEJO de la lluvia IMERG Early (NASA) recortada a Ecuador (Luis 18 dic: ahorrar minutos del repo privado
sin cambiar la calidad). Cada hora busca las medias horas de 4 a 15 h atrás que ya salieron en la NASA (GPM_3IMERGHHE v07)
y todavía no están en el espejo, y guarda el recorte (malla 0,1°, lat 2 a −5,5, lon −82 a −75) tal cual lo lee el privado
(misma consulta OPeNDAP y mismo procesamiento): quien lo lee obtiene exactamente los mismos números. Assets de la versión
"espejo-imerg" ("imerg_AAAAMMDDTHHMM.npz"); se borran a las HORAS_GUARDA h. Necesita EARTHDATA_TOKEN (secreto)."""
import io, os, re
from datetime import datetime, timedelta, timezone
import numpy as np
import requests
import espejo_goes as E   # mismas funciones de la versión (release) que el espejo GOES

CAJA = (2.0, -82.0, -5.5, -75.0)
HORAS_GUARDA = 30
E.TAG = "espejo-imerg"


def sesion_nasa():
    tok = os.environ.get("EARTHDATA_TOKEN", "").strip()
    if not tok: return None
    class Sesion(requests.Session):
        def rebuild_auth(self, prep, resp):
            h = requests.utils.urlparse(prep.url).hostname or ""
            if h.endswith("earthdata.nasa.gov") or h.endswith("eosdis.nasa.gov"): prep.headers["Authorization"] = "Bearer " + tok
            else: prep.headers.pop("Authorization", None)
    s = Sesion(); s.headers["Authorization"] = "Bearer " + tok
    return s


_CARPETAS = {}


def imerg_hh(SN, t):
    """Copia exacta de clima/goes_ir.py → imerg_hh del repo privado (lectura de datos públicos de la NASA)."""
    base = "https://gpm1.gesdisc.eosdis.nasa.gov"
    car = f"/GPM_L3/GPM_3IMERGHHE.07/{t:%Y}/{t.timetuple().tm_yday:03d}/"
    if car not in _CARPETAS:
        r = SN.get(base + "/data" + car, timeout=60)
        if r.status_code != 200: print(f"IMERG {t:%Y-%m-%d %H:%M}: carpeta {r.status_code}"); return None
        _CARPETAS[car] = r.text
    m = re.search(rf'(3B-HHR-E\.MS\.MRG\.3IMERG\.{t:%Y%m%d}-S{t:%H%M}00-E\d{{6}}\.\d{{4}}\.V07[A-Z]\.(?:HDF5|RT-H5|nc4))', _CARPETAS[car])
    if not m: return None
    LON0, LON1 = int((CAJA[1] + 180) / 0.1), int((CAJA[3] + 180) / 0.1)
    LAT0, LAT1 = int((CAJA[2] + 90) / 0.1), int((CAJA[0] + 90) / 0.1)
    filas = []
    for var in ("precipitation", "Grid/precipitation"):
        a = SN.get(f"{base}/opendap{car}{m.group(1)}.ascii?{var}[0:0][{LON0}:{LON1}][{LAT0}:{LAT1}]", timeout=120)
        if a.status_code != 200: continue
        for linea in a.text.splitlines():
            mm = re.match(r"^[\w./]*precipitation\[[^\]]*\]\[[^\]]*\],\s*(.+)$", linea.strip())
            if mm: filas.append([float(v) for v in mm.group(1).split(",")])
        if filas: break
    if not filas: print(f"IMERG {t:%Y-%m-%d %H:%M}: OPeNDAP sin filas"); return None
    M = np.array(filas, np.float32).T
    M[M < 0] = np.nan
    lats = np.array([-89.95 + (LAT0 + k) * 0.1 for k in range(M.shape[0])])
    lons = np.array([-179.95 + (LON0 + k) * 0.1 for k in range(M.shape[1])])
    return lats, lons, M, m.group(1)


def version():
    r = E.GH.get(f"{E.API}/releases/tags/{E.TAG}", timeout=30)
    if r.status_code == 200: return r.json()
    r = E.GH.post(f"{E.API}/releases", json={"tag_name": E.TAG, "name": "Espejo IMERG (Ecuador)", "prerelease": True,
                  "body": "Recortes de la lluvia IMERG Early de la NASA (datos públicos) sobre Ecuador; se renuevan cada hora y "
                          f"se borran a las {HORAS_GUARDA} h. Uso interno de DataLab Ec (scripts/espejo_imerg.py)."}, timeout=30)
    r.raise_for_status(); return r.json()


def main():
    SN = sesion_nasa()
    if SN is None: print("falta EARTHDATA_TOKEN"); return
    ahora = datetime.now(timezone.utc)
    rel = version(); A = E.assets(rel)
    for a in [x for x in A if x.get("state") != "uploaded"]:
        E.GH.delete(f"{E.API}/releases/assets/{a['id']}", timeout=30); A.remove(a)
    hay = {a["name"] for a in A}; subidos = fallas = borrados = 0
    for h in np.arange(15.0, 3.5, -0.5):
        t = ahora - timedelta(hours=float(h)); t = t.replace(minute=0 if t.minute < 30 else 30, second=0, microsecond=0)
        nom = f"imerg_{t:%Y%m%dT%H%M}.npz"
        if nom in hay: continue
        try:
            im = imerg_hh(SN, t)
            if im is None: continue
            lats, lons, M, archivo = im
            buf = io.BytesIO(); np.savez_compressed(buf, lats=lats, lons=lons, M=M, archivo=np.array(archivo)); b = buf.getvalue()
            r = E.GH.post(rel["upload_url"].split("{")[0], params={"name": nom}, data=b,
                          headers={"Content-Type": "application/octet-stream"}, timeout=120)
            if r.status_code == 201: subidos += 1; hay.add(nom)
            else: fallas += 1; print(f"subir {nom}: {r.status_code} {r.text[:100]}")
        except Exception as e:
            fallas += 1; print(f"IMERG {t:%H:%M}: {str(e)[:100]}")
    for a in A:
        mt = re.match(r"imerg_(\d{8}T\d{4})\.npz", a["name"])
        if mt and datetime.strptime(mt.group(1), "%Y%m%dT%H%M").replace(tzinfo=timezone.utc) < ahora - timedelta(hours=HORAS_GUARDA):
            if E.GH.delete(f"{E.API}/releases/assets/{a['id']}", timeout=30).status_code == 204: borrados += 1
    print(f"Espejo IMERG {ahora:%H:%M} UTC: {subidos} nuevos, {borrados} borrados, {fallas} fallas")


if __name__ == "__main__":
    main()
