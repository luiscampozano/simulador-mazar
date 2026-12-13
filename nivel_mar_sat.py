"""Altura del mar por satélite (Copernicus C3S, conjunto "satellite-sea-level-global", vDT2021) en puntos frente a
La Libertad y Galápagos, 1993 en adelante. Pedido de Luis (13 dic 2026) para la sesión de papers.
Baja mes a mes (mapas diarios del mundo), se queda solo con los puntos y borra lo demás. Retoma lo que falte.
Uso: python3 nivel_mar_sat.py AAAA-MM AAAA-MM   (desde, hasta; incluidos)"""
import csv, glob, json, os, shutil, sys, tarfile, time, zipfile
from datetime import date, datetime, timezone

RAIZ = os.path.dirname(os.path.abspath(__file__))
CSV = ESTADO = None   # por tramo: nivel_mar/sla_<desde>.csv y estado_<desde>.json (tramos en paralelo, sin choques)
CONJ = "satellite-sea-level-global"
# punto: (lat, lon) de referencia; se toma la celda de mar más cercana con dato (±2 celdas de 0,25°) y la media de un cuadro de 1°
PUNTOS = {"la_libertad": (-2.22, -81.00), "galapagos_santa_cruz": (-0.80, -90.30)}
CAMPOS = ["fecha", "punto", "lat_celda", "lon_celda", "sla_m", "adt_m", "sla_media_1grado_m", "celdas_1grado"]


def meses(a, b):
    y, m = map(int, a.split("-")); y2, m2 = map(int, b.split("-"))
    while (y, m) <= (y2, m2):
        yield y, m
        m += 1
        if m == 13: y, m = y + 1, 1


def hechos():
    if not os.path.exists(CSV): return set()
    with open(CSV) as f: return {r["fecha"][:7] for r in csv.DictReader(f)}


def leer_dia(nc):
    import numpy as np, xarray as xr
    ds = xr.open_dataset(nc)
    lat = ds["latitude"].values; lon = ds["longitude"].values
    t = str(ds["time"].values[0])[:10]
    sla = ds["sla"].isel(time=0).values; adt = ds["adt"].isel(time=0).values if "adt" in ds else None
    filas = []
    for p, (la, lo) in PUNTOS.items():
        lo2 = lo % 360 if lon.max() > 180 else lo
        i = int(np.abs(lat - la).argmin()); j = int(np.abs(lon - lo2).argmin())
        mejor = None
        for r in range(0, 3):
            for di in range(-r, r + 1):
                for dj in range(-r, r + 1):
                    v = sla[i + di, j + dj]
                    if np.isfinite(v):
                        d = di * di + dj * dj
                        if mejor is None or d < mejor[0]: mejor = (d, i + di, j + dj)
            if mejor: break
        caja = sla[max(0, i - 2):i + 3, max(0, j - 2):j + 3]
        ok = np.isfinite(caja)
        fila = {"fecha": t, "punto": p, "lat_celda": "", "lon_celda": "", "sla_m": "", "adt_m": "",
                "sla_media_1grado_m": round(float(caja[ok].mean()), 4) if ok.any() else "", "celdas_1grado": int(ok.sum())}
        if mejor:
            _, a, b = mejor
            fila.update(lat_celda=round(float(lat[a]), 3), lon_celda=round(float((lon[b] + 180) % 360 - 180), 3),
                        sla_m=round(float(sla[a, b]), 4), adt_m=round(float(adt[a, b]), 4) if adt is not None and np.isfinite(adt[a, b]) else "")
        filas.append(fila)
    ds.close()
    return filas


def main():
    from ecmwf.datastores import Client
    tok = os.environ.get("CDS_API_KEY", "").strip()
    if not tok: sys.exit("Falta el secreto CDS_API_KEY")
    c = Client(url="https://cds.climate.copernicus.eu/api", key=tok, progress=False)
    global CSV, ESTADO
    desde, hasta = sys.argv[1], sys.argv[2]
    CSV = os.path.join(RAIZ, "nivel_mar", f"sla_{desde}.csv"); ESTADO = os.path.join(RAIZ, "nivel_mar", f"estado_{desde}.json")
    est = json.load(open(ESTADO)) if os.path.exists(ESTADO) else {"meses": {}}
    ya = hechos(); t_ini = time.time(); limite = float(os.environ.get("MINUTOS", "320")) * 60
    for y, m in meses(desde, hasta):
        k = f"{y}-{m:02d}"
        if k in ya: continue
        if time.time() - t_ini > limite: print("tiempo agotado; sigue en la próxima corrida"); break
        tmp = f"/tmp/nm_{k}"; shutil.rmtree(tmp, ignore_errors=True); os.makedirs(tmp)
        t0 = time.time(); err = None
        import calendar
        req = {"variable": ["daily"], "year": [str(y)], "month": [f"{m:02d}"],
               "day": [f"{d:02d}" for d in range(1, calendar.monthrange(y, m)[1] + 1)], "version": "vdt2021"}
        for intento in range(4):   # la CDS solo acepta pedidos de uno en uno por conjunto: si hay cola, esperar y reintentar
            try:
                c.retrieve(CONJ, req, target=f"{tmp}/a.bin"); err = None; break
            except Exception as e:
                err = str(e)[:600]; print(k, "intento", intento + 1, "error:", err, flush=True)
                if "queued requests" not in err: break
                time.sleep(120)
        if err:
            est["meses"][k] = {"error": err, "seg": round(time.time() - t0)}; break
        tam = os.path.getsize(f"{tmp}/a.bin")
        try:
            if zipfile.is_zipfile(f"{tmp}/a.bin"): zipfile.ZipFile(f"{tmp}/a.bin").extractall(tmp)
            elif tarfile.is_tarfile(f"{tmp}/a.bin"): tarfile.open(f"{tmp}/a.bin").extractall(tmp, filter="data")
            else: os.rename(f"{tmp}/a.bin", f"{tmp}/a.nc")
        except Exception as e:
            est["meses"][k] = {"error": "descomprimir: " + str(e)[:300]}; break
        filas = []
        for nc in sorted(glob.glob(f"{tmp}/**/*.nc", recursive=True)):
            filas += leer_dia(nc)
        nuevo = not os.path.exists(CSV)
        with open(CSV, "a", newline="") as f:
            w = csv.DictWriter(f, fieldnames=CAMPOS)
            if nuevo: w.writeheader()
            for r in sorted(filas, key=lambda r: (r["fecha"], r["punto"])): w.writerow(r)
        est["meses"][k] = {"dias": len(filas) // len(PUNTOS), "mb": round(tam / 1e6, 1), "seg": round(time.time() - t0)}
        print(k, est["meses"][k], flush=True)
        shutil.rmtree(tmp, ignore_errors=True)
        est["actualizado"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        json.dump(est, open(ESTADO, "w"), indent=1)
    est["actualizado"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    json.dump(est, open(ESTADO, "w"), indent=1)


if __name__ == "__main__":
    main()
