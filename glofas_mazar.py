"""Prueba rápida GloFAS v5 (Copernicus CEMS, conjunto "cems-glofas-historical") para el caudal de entrada a Mazar.
Baja año por año el caudal medio diario de un cuadro pequeño sobre el río Paute aguas arriba de Mazar y guarda
TODAS las celdas (sin elegir ninguna aquí) en glofas/paute_<año>.csv. La comparación con Celec se hace aparte.
Pedido de Luis (15 dic 2026). Datos públicos. Uso: python3 glofas_mazar.py 2010 2026"""
import csv, glob, os, shutil, sys, time, zipfile

RAIZ = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(RAIZ, "glofas")
AREA = [-2.40, -79.10, -2.95, -78.45]   # N, O, S, E: cuenca alta del Paute hasta Mazar
CONJ = "cems-glofas-historical"


VARIANTE = {}


def pedir(c, anio, tipo, destino):
    base = {"system_version": ["version_5_0"], "hydrological_model": ["lisflood"], "product_type": [tipo],
           "variable": "average_river_discharge_in_the_last_24_hours", "year": [str(anio)],
           "month": [f"{m:02d}" for m in range(1, 13)], "day": [f"{d:02d}" for d in range(1, 32)],
           "data_format": "netcdf", "download_format": "zip", "area": AREA}
    variantes = [VARIANTE] if VARIANTE else [{"timespan": ["time_mean"]}, {"timespan": ["instantaneous"]}, {},
                                             {"timespan": ["time_mean"], "data_format": "grib"}]
    ultimo = None
    for v in variantes:
        req = dict(base); req.update(v)
        try:
            c.retrieve(CONJ, req, target=destino); VARIANTE.update(v); return
        except Exception as e:
            r = getattr(e, "response", None)
            ultimo = f"{e} | {v} | {(r.text if r is not None else '')[:600]}"
            print("  intento fallido:", ultimo, flush=True)
    raise RuntimeError(ultimo)


def a_csv(arch, anio):
    import xarray as xr
    tmp = os.path.join(OUT, "tmp"); shutil.rmtree(tmp, ignore_errors=True); os.makedirs(tmp)
    if zipfile.is_zipfile(arch):
        zipfile.ZipFile(arch).extractall(tmp)
    else:
        shutil.copy(arch, os.path.join(tmp, "a.nc"))
    filas = []
    arch_all = [p for p in glob.glob(os.path.join(tmp, "**", "*"), recursive=True) if os.path.isfile(p) and not p.endswith(".idx")]
    for nc in arch_all:
        ds = (xr.open_dataset(nc, engine="cfgrib") if not nc.endswith(".nc") else xr.open_dataset(nc)).load()
        v = [k for k in ds.data_vars][0]
        tdim = "valid_time" if "valid_time" in ds.dims else "time"
        da = ds[v]
        for t in range(da.sizes[tdim]):
            f = str(ds[tdim].values[t])[:10]
            sl = da.isel({tdim: t}).values
            for i, la in enumerate(ds["latitude"].values):
                for j, lo in enumerate(ds["longitude"].values):
                    q = float(sl[i, j])
                    if q == q:
                        filas.append([f, round(float(la), 3), round(float(lo), 3), round(q, 2)])
    shutil.rmtree(tmp, ignore_errors=True)
    with open(os.path.join(OUT, f"paute_{anio}.csv"), "w", newline="") as fh:
        w = csv.writer(fh); w.writerow(["fecha", "lat", "lon", "q_m3s"]); w.writerows(sorted(filas))
    return len(filas)


def main():
    from ecmwf.datastores import Client
    tok = os.environ.get("CDS_API_KEY", "").strip()
    if not tok:
        sys.exit("Falta CDS_API_KEY")
    c = Client(url="https://ewds.climate.copernicus.eu/api", key=tok, progress=False)
    os.makedirs(OUT, exist_ok=True)
    a, b = int(sys.argv[1]), int(sys.argv[2])
    for anio in range(a, b + 1):
        if anio < 2026 and os.path.exists(os.path.join(OUT, f"paute_{anio}.csv")):
            continue
        for tipo in (["consolidated", "intermediate"] if anio >= 2025 else ["consolidated"]):
            arch = os.path.join(OUT, f"a_{anio}.bin")
            try:
                t0 = time.time(); pedir(c, anio, tipo, arch)
                n = a_csv(arch, anio); os.remove(arch)
                print(f"{anio} {tipo}: {n} filas en {time.time()-t0:.0f} s", flush=True); break
            except Exception as e:
                print(f"{anio} {tipo}: ERROR {str(e)[:400]}", flush=True)
                if os.path.exists(arch): os.remove(arch)


if __name__ == "__main__":
    main()
