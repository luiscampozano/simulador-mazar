"""Prueba GloFAS v5 (Copernicus CEMS, "cems-glofas-historical") para el caudal de entrada a Mazar.
Pide MES por MES el caudal medio diario de un cuadro pequeño sobre el río Paute aguas arriba de Mazar y guarda
todas las celdas en glofas/paute_<AAAA-MM>.csv (la celda se elige después, por criterio físico).
Cada pedido espera como máximo ESPERA minutos y deja anotado su estado. Retoma lo que falte.
Pedido de Luis (15 dic 2026). Datos públicos. Uso: python3 glofas_mazar.py AAAA-MM AAAA-MM"""
import csv, glob, os, shutil, sys, time, zipfile

RAIZ = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(RAIZ, "glofas")
AREA = [-2.40, -79.10, -2.95, -78.45]   # N, O, S, E: cuenca alta del Paute hasta Mazar
CONJ = "cems-glofas-historical"
ESPERA = float(os.environ.get("ESPERA_MIN", "45"))
TOPE = float(os.environ.get("MINUTOS", "250"))


def meses(a, b):
    y, m = map(int, a.split("-")); y2, m2 = map(int, b.split("-"))
    while (y, m) <= (y2, m2):
        yield y, m
        m += 1
        if m == 13: y, m = y + 1, 1


def pedido(y, m, tipo):
    return {"system_version": ["version_5_0"], "hydrological_model": ["lisflood"], "product_type": [tipo],
            "timespan": ["time_mean"], "variable": "average_river_discharge_in_the_last_24_hours",
            "year": [str(y)], "month": [f"{m:02d}"], "day": [f"{d:02d}" for d in range(1, 32)],
            "data_format": "netcdf", "download_format": "zip", "area": AREA}


def a_csv(arch, nombre):
    import xarray as xr
    tmp = os.path.join(OUT, "tmp"); shutil.rmtree(tmp, ignore_errors=True); os.makedirs(tmp)
    if zipfile.is_zipfile(arch):
        zipfile.ZipFile(arch).extractall(tmp)
    else:
        shutil.copy(arch, os.path.join(tmp, "a.nc"))
    filas = []
    for p in glob.glob(os.path.join(tmp, "**", "*"), recursive=True):
        if not os.path.isfile(p) or p.endswith(".idx"): continue
        ds = (xr.open_dataset(p) if p.endswith(".nc") else xr.open_dataset(p, engine="cfgrib")).load()
        v = list(ds.data_vars)[0]
        tdim = "valid_time" if "valid_time" in ds[v].dims else "time"
        da = ds[v]
        for t in range(da.sizes[tdim]):
            f = str(ds[tdim].values[t])[:10]
            sl = da.isel({tdim: t}).values
            for i, la in enumerate(ds["latitude"].values):
                for j, lo in enumerate(ds["longitude"].values):
                    q = float(sl[i, j])
                    if q == q:
                        filas.append([f, round(float(la), 3), round(float(lo), 3), round(q, 2)])
        ds.close()
    shutil.rmtree(tmp, ignore_errors=True)
    with open(os.path.join(OUT, f"paute_{nombre}.csv"), "w", newline="") as fh:
        w = csv.writer(fh); w.writerow(["fecha", "lat", "lon", "q_m3s"]); w.writerows(sorted(filas))
    return len(filas)


def bajar(c, req, destino):
    r = c.submit(CONJ, req); t0 = time.time(); ult = None
    print(f"  pedido {r.request_id}", flush=True)
    while time.time() - t0 < ESPERA * 60:
        s = r.status
        if s != ult:
            print(f"  estado {s} a los {int(time.time()-t0)} s", flush=True); ult = s
        if s == "successful":
            r.download(destino); return True
        if s in ("failed", "rejected", "dismissed", "deleted"):
            raise RuntimeError(f"{s}: {str(getattr(r, 'error', ''))[:500]}")
        time.sleep(20)
    print(f"  sin respuesta en {ESPERA:.0f} min (último estado: {ult}); se deja en cola de Copernicus", flush=True)
    return False


def main():
    from ecmwf.datastores import Client
    tok = os.environ.get("CDS_API_KEY", "").strip()
    if not tok:
        sys.exit("Falta CDS_API_KEY")
    c = Client(url="https://ewds.climate.copernicus.eu/api", key=tok, progress=False)
    os.makedirs(OUT, exist_ok=True)
    inicio = time.time()
    for y, m in meses(sys.argv[1], sys.argv[2]):
        nombre = f"{y}-{m:02d}"
        if os.path.exists(os.path.join(OUT, f"paute_{nombre}.csv")):
            continue
        if time.time() - inicio > TOPE * 60:
            print("Tope de tiempo: se sigue en la próxima corrida", flush=True); break
        for tipo in ("consolidated", "intermediate"):
            arch = os.path.join(OUT, f"a_{nombre}.bin")
            try:
                t0 = time.time()
                if not bajar(c, pedido(y, m, tipo), arch):
                    return
                n = a_csv(arch, nombre); os.remove(arch)
                print(f"{nombre} {tipo}: {n} filas en {time.time()-t0:.0f} s", flush=True); break
            except Exception as e:
                r = getattr(e, "response", None)
                print(f"{nombre} {tipo}: ERROR {str(e)[:300]} {(r.text if r is not None else '')[:400]}", flush=True)
                if os.path.exists(arch): os.remove(arch)


if __name__ == "__main__":
    main()
