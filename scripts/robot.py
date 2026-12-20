"""Robot del simulador Mazar (GitHub Actions, cada 2 horas).

Actualiza datos.json con datos que se publican en formato legible por máquina:
  - Celec Sur (servicio de datos del panel): cota de Mazar y caudal de entrada.
  - Cenace (página "Información Operativa"): generación térmica, importación,
    demanda nacional y energía de Coca Codo Sinclair, cada media hora.
  - Open-Meteo: temperatura máxima en Guayaquil y lluvia prevista en las
    cuencas del Paute y del Coca.
"Otras hidroeléctricas" es la generación medida por Cenace de todas las centrales
hidráulicas menos Coca Codo y el complejo Paute (Mazar, Molino, Sopladora). Paute
queda como la central que cubre lo que falta, igual que en la operación real.

Lo que no se publica como dato (los cortes a empresas) lo fija Claude en el
bloque "manual" de datos.json. El robot respeta siempre ese bloque:
  cut (MW de ahorro en un día con cortes), cut_dias (domingo a sábado, días con
  cortes en adelante) y cortes_registro ({"AAAA-MM-DD": MW}, lo que se aplicó
  de verdad cada día pasado; sirve para calcular la demanda de la semana medida) y
  cortes_plan ({"AAAA-MM-DD": MW}, cortes ya anunciados o de emergencia para hoy y días
  siguientes; mandan sobre cut_dias en esas fechas).
Si una fuente falla, el robot conserva el valor anterior de lo que depende de
ella y sigue con el resto.
"""
import base64, html as htmllib, json, math, os, re, ssl, struct, sys, urllib.request
from datetime import datetime, timedelta, timezone

EC = timezone(timedelta(hours=-5))
DIAS = ["lun", "mar", "mié", "jue", "vie", "sáb", "dom"]
MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]
MESES_LARGO = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
               "septiembre", "octubre", "noviembre", "diciembre"]

CELEC = "https://generacioncsr.celec.gob.ec:8443/ords/csr/sardomcsr/pointValues"
MRID_COTA, MRID_CAUDAL = 30031, 30538
CENACE = "https://www.cenace.gob.ec/info-operativa/InformacionOperativa.htm"
# Puntos de pronóstico: Guayaquil; cuenca alta del Paute (2); cuenca del Coca (2)
METEO = ("https://api.open-meteo.com/v1/forecast?latitude=-2.19,-2.75,-2.55,-0.20,-0.05"
         "&longitude=-79.89,-78.85,-78.60,-77.70,-77.55"
         "&daily=temperature_2m_max,precipitation_sum&past_days=7&forecast_days=7"
         "&timezone=America%2FGuayaquil")

SERIE = "serie_cenace.json"
LOG = []


def log(msg):
    LOG.append(msg)
    print(msg)


# El servidor de Cenace no envía su certificado intermedio (Sectigo DV R36). Se descarga desde la
# dirección que indica el propio certificado y se agrega a la lista de confianza; la verificación
# completa de la cadena hasta una raíz reconocida sigue activa.
INTERMEDIO_CENACE = "http://crt.sectigo.com/SectigoPublicServerAuthenticationCADVR36.crt"
_CTX = {}


def contexto(con_intermedio):
    if con_intermedio not in _CTX:
        ctx = ssl.create_default_context()
        if con_intermedio:
            der = urllib.request.urlopen(INTERMEDIO_CENACE, timeout=30).read()
            ctx.load_verify_locations(cadata=ssl.DER_cert_to_PEM_cert(der))
        _CTX[con_intermedio] = ctx
    return _CTX[con_intermedio]


def get(url, intermedio_cenace=False, timeout=40):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (simulador-mazar-robot)"})
    with urllib.request.urlopen(req, timeout=timeout, context=contexto(intermedio_cenace)) as r:
        return r.read()


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


def r10(v):
    return int(round(v / 10.0) * 10)


def corte_del_dia(manual, cut, fecha):
    """MW de ahorro por cortes a empresas en una fecha (date).
    1) manual["cortes_registro"]["AAAA-MM-DD"]: lo que Claude verificó que se aplicó ese día;
    2) si no está, manual["cut_dias"] (domingo a sábado) decide si hubo cortes (cut o 0);
    3) si tampoco hay cut_dias, se asume cut todos los días."""
    reg = manual.get("cortes_registro") or {}
    v = reg.get(fecha.isoformat()) if isinstance(reg, dict) else None
    if v is None:
        pl = manual.get("cortes_plan") or {}
        v = pl.get(fecha.isoformat()) if isinstance(pl, dict) else None
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(clamp(v, 0, 700))
    cd = manual.get("cut_dias")
    if isinstance(cd, list) and len(cd) == 7:
        return float(cut) if cd[(fecha.weekday() + 1) % 7] else 0.0
    return float(cut)


def corte_promedio(manual, cut, dias, pesos=None):
    """Ahorro medio por cortes en una lista de fechas 'AAAA-MM-DD' (los días medidos de Paute), con los mismos
    pesos que el promedio de Paute cuando se dan."""
    vals = [corte_del_dia(manual, cut, datetime.strptime(d, "%Y-%m-%d").date()) for d in dias]
    if not vals:
        return float(cut)
    w = pesos if pesos and len(pesos) == len(vals) else [1.0] * len(vals)
    return sum(v * x for v, x in zip(vals, w)) / sum(w)


# ---------------------------------------------------------------- Física de Paute (Celec Sur)
# Cuánto baja Mazar por cada MW que genera el complejo Paute no es un número fijo: Molino y
# Sopladora también usan el agua que llega a Amaluza entre las dos presas. Por eso se calcula
# con datos reales: energía diaria de Mazar, Molino y Sopladora, caudal de entrada y variación
# de la cota de los últimos días completos.
CELEC_ORDS = "https://generacioncsr.celec.gob.ec:8443/ords/csr/"
ENERGIA_PAUTE = ("sardommaz/mazEnerDia", "sardommol/molEnerDia", "sardomsop/sopEnerDia")


def _celec_items(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (simulador-mazar)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r).get("items", [])


def _celec_puntos(mrid, dia):
    ini = datetime(dia.year, dia.month, dia.day, 1, tzinfo=timezone(timedelta(hours=-5))).astimezone(timezone.utc)
    fin = ini + timedelta(hours=23)
    url = (f"{CELEC_ORDS}sardomcsr/pointValues?mrid={mrid}&fechaInicio={ini:%Y-%m-%dT%H:%M:%S.000Z}"
           f"&fechaFin={fin:%Y-%m-%dT%H:%M:%S.000Z}&fecha={dia:%d/%m/%Y}%2001:00:00")
    return sorted((i["loctimestamp"], float(i["valueedit"])) for i in _celec_items(url) if i.get("valueedit") is not None)


def fisica_paute(hoy_local, dias_k=10, dias_p=7):
    """Devuelve k (MW por m³/s que sale de Mazar), Paute medio de los últimos días y el detalle."""
    area = lambda c: 3.758 + 0.2177 * (c - 2115)   # hm³ por metro de cota
    filas = []
    for n in range(dias_k, 0, -1):
        d = hoy_local - timedelta(days=n)
        cota_fin = _celec_puntos(30031, d)
        cota_ini = _celec_puntos(30031, d - timedelta(days=1))
        caudal = _celec_puntos(30538, d)
        horas = []
        energia = 0.0
        for ep in ENERGIA_PAUTE:
            vals = [float(i["valueedit"]) for i in _celec_items(f"{CELEC_ORDS}{ep}?fecha={d:%d/%m/%Y}%2000:00:00")
                    if i.get("valueedit") is not None]
            horas.append(len(vals))
            energia += sum(vals)
        if len(cota_fin) < 20 or len(cota_ini) < 20 or len(caudal) < 20 or min(horas) < 20:
            continue  # día incompleto
        c0, c1 = cota_ini[-1][1], cota_fin[-1][1]
        q = sum(v for _, v in caudal) / len(caudal)
        p = energia / 24.0
        salida = q - (c1 - c0) * area((c0 + c1) / 2) * 1e6 / 86400   # m³/s que salieron de Mazar
        filas.append({"dia": d.isoformat(), "paute_mw": round(p), "caudal": round(q, 1),
                      "cota": round(c1, 2), "variacion": round(c1 - c0, 2), "salida": round(salida, 1)})
    if len(filas) < 5:
        raise ValueError(f"solo {len(filas)} días completos en Celec")
    k = sum(f["paute_mw"] for f in filas) / max(1.0, sum(f["salida"] for f in filas))
    ult = filas[-dias_p:]
    p7 = sum(f["paute_mw"] for f in ult) / len(ult)
    # Cada día pesa según su antigüedad: ayer pesa 1 y el peso se reduce a la mitad cada 3 días. Probado con
    # 1.356 días de Celec (2023–2026): predice mejor lo que Paute generará en los próximos 3, 7 y 14 días que el
    # promedio simple de 7 días, sobre todo después de un día atípico (−15 % de error), sin que un día lo cambie todo.
    for f in filas:
        edad = (hoy_local - datetime.strptime(f["dia"], "%Y-%m-%d").date()).days - 1
        f["peso"] = round(0.5 ** (edad / 3.0), 3)
    pp = sum(f["paute_mw"] * f["peso"] for f in filas) / sum(f["peso"] for f in filas)
    return {"k_mw_por_m3s": round(min(20.0, max(7.0, k)), 2), "paute_prom_mw": round(pp), "paute_prom7_mw": round(p7),
            "ponderado": "vida media 3 días", "dias_pond": len(filas),
            "dias_k": len(filas), "dias_p": len(ult), "desde": filas[0]["dia"], "hasta": filas[-1]["dia"],
            "detalle": filas}


# ---------------------------------------------------------------- Celec Sur
def celec_dia(mrid, dia):
    ini = datetime(dia.year, dia.month, dia.day, 1, tzinfo=EC).astimezone(timezone.utc)
    fin = ini + timedelta(hours=23)
    url = (f"{CELEC}?mrid={mrid}&fechaInicio={ini:%Y-%m-%dT%H:%M:%S.000Z}"
           f"&fechaFin={fin:%Y-%m-%dT%H:%M:%S.000Z}&fecha={dia:%d/%m/%Y}%2001:00:00")
    items = json.loads(get(url)).get("items", [])
    out = []
    for it in items:
        v = it.get("valueedit")
        if v is None:
            continue
        t = datetime.strptime(it["loctimestamp"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        out.append((t.astimezone(EC), float(v)))
    return out


def celec_serie(mrid, ahora):
    hoy = ahora.date()
    return sorted(celec_dia(mrid, hoy - timedelta(days=2)) + celec_dia(mrid, hoy - timedelta(days=1))
                  + celec_dia(mrid, hoy))


def valor_en(serie, t, tol_h=0.75):
    cand = [(abs((tt - t).total_seconds()), v) for tt, v in serie]
    cand = [c for c in cand if c[0] <= tol_h * 3600]
    return min(cand)[1] if cand else None


# ---------------------------------------------------------------- Cenace
FMT = {"f8": "d", "f4": "f", "i1": "b", "u1": "B", "i2": "h", "u2": "H", "i4": "i", "u4": "I"}


def plotly_y(y):
    if isinstance(y, dict) and "bdata" in y:
        dt = y.get("dtype", "f8").lstrip("<|")
        raw = base64.b64decode(y["bdata"])
        n = len(raw) // struct.calcsize(FMT[dt])
        vals = struct.unpack("<" + FMT[dt] * n, raw)
    else:
        vals = y
    return [None if (v is None or (isinstance(v, float) and math.isnan(v))) else float(v) for v in vals]


def cenace():
    page = get(CENACE, intermedio_cenace=True).decode("utf-8", "replace")
    texto = htmllib.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"<script.*?</script>", " ", page, flags=re.S)))
    texto = re.sub(r"\s+", " ", texto)
    m = re.search(r"PRODUCCIÓN EN TIEMPO REAL \w+, (\d{1,2}) de (\w+) de (\d{4})", texto)
    if not m:
        raise ValueError("no se encontró la fecha de 'Producción en tiempo real'")
    fecha = datetime(int(m.group(3)), MESES_LARGO.index(m.group(2).lower()) + 1, int(m.group(1))).date()

    dec = json.JSONDecoder()
    plots = []
    for mm in re.finditer(r'Plotly\.newPlot\(\s*"[^"]+",\s*', page):
        obj, _ = dec.raw_decode(page, mm.end())
        plots.append(obj)
    curvas = [p for p in plots if any(tr.get("name") == "DEMANDA NACIONAL" for tr in p)]
    plantas = next(p for p in plots if any(tr.get("name") == "Coca Codo" for tr in p))
    hoy_filas = filas(curvas[0])
    # Segundo bloque: "Información operativa diaria" (último día completo que publica Cenace)
    md = re.search(r"INFORMACIÓN OPERATIVA DIARIA \w+, (\d{1,2}) de (\w+) de (\d{4})", texto)
    perfil, fecha_perfil = {}, None
    if md and len(curvas) > 1:
        fecha_perfil = datetime(int(md.group(3)), MESES_LARGO.index(md.group(2).lower()) + 1, int(md.group(1))).date()
        perfil = filas(curvas[1])
    mwh = {tr["name"].strip(): float(tr["y"][0]) for tr in plantas if isinstance(tr.get("y"), list) and tr["y"]}
    # Energía hidráulica total (tortas) y por central (barras): [0] = hoy, [1] = último día completo
    tortas = [p for p in plots if any("HIDROELÉCTRICA" in (tr.get("labels") or []) for tr in p)]
    barras = [p for p in plots if any(tr.get("name") == "Coca Codo" for tr in p)]
    def hidro_total(torta):
        tr = torta[0]
        return float(tr["values"][tr["labels"].index("HIDROELÉCTRICA")])
    def por_central(barra):
        return {tr["name"].strip(): float(tr["y"][0]) for tr in barra if isinstance(tr.get("y"), list) and tr["y"]}
    energia = {}
    if tortas and barras:
        energia["hoy"] = {"hidro": hidro_total(tortas[0]), **por_central(barras[0])}
    if len(tortas) > 1 and len(barras) > 1:
        energia["perfil"] = {"hidro": hidro_total(tortas[1]), **por_central(barras[1])}
    mwh["_energia"] = energia
    puntos = {f"{fecha.isoformat()}T{hh}": f for hh, f in hoy_filas.items()}
    return fecha, puntos, mwh, perfil, fecha_perfil


def otras_mw(e, horas):
    """MW medios de las hidroeléctricas que no son Coca Codo ni el complejo Paute."""
    paute = sum(e.get(k, 0.0) for k in ("Paute", "Sopladora", "Mazar"))
    return (e["hidro"] - e.get("Coca Codo", 0.0) - paute) / horas, paute / horas


CLAVE = {"Hidráulica": "h", "Térmica": "t", "Importación": "i", "Renovable": "r",
         "Exportación": "e", "DEMANDA NACIONAL": "d"}


def filas(curva):
    """{'HH:MM': {h,t,i,r,e,d}} a partir de una curva de generación de Cenace."""
    series = {tr["name"]: plotly_y(tr["y"]) for tr in curva}
    out = {}
    for k, hh in enumerate(curva[0]["x"]):
        fila = {}
        for nombre, c in CLAVE.items():
            arr = series.get(nombre)
            if arr is None or k >= len(arr) or arr[k] is None:
                fila = None
                break
            fila[c] = arr[k]
        if fila and fila["d"] > 1000:  # descarta medias horas aún sin dato
            out[hh] = fila
    return out


# ---------------------------------------------------------------- Open-Meteo
def pronostico(ahora):
    locs = _json_url(METEO, timeout=40)   # 14 nov: con reintentos (4 intentos, esperas de 5, 10 y 15 s), como el caudal
    hoy = ahora.date().isoformat()
    gye = locs[0]["daily"]
    i_hoy = gye["time"].index(hoy)
    i_t = i_hoy + 1 if ahora.hour >= 18 else i_hoy  # en la noche se usa el pronóstico de mañana
    tmax = gye["temperature_2m_max"][i_t]
    try:   # pronóstico diario de Guayaquil para el laboratorio (candidatos de demanda + clima, Luis 1 nov)
        os.makedirs("registro", exist_ok=True)
        with open(os.path.join("registro", "gye_pronostico.json"), "w", encoding="utf-8") as fo:
            json.dump({"generado": ahora.isoformat(timespec="minutes"), "dias": gye["time"], "tmax": gye["temperature_2m_max"],
                       "lluvia_mm": gye["precipitation_sum"]}, fo, separators=(",", ":"))
    except Exception:
        pass
    try:   # laboratorio (cerebro de Mazar 9 dic, recesion_humeda_lluvia): lluvia diaria pronosticada en la cuenca del Paute
        p1, p2 = locs[1]["daily"], locs[2]["daily"]   # (media de los 2 puntos del Paute). Solo registro: no cambia lo publicado.
        ll = [round(((a or 0) + (b or 0)) / 2, 1) for a, b in zip(p1["precipitation_sum"], p2["precipitation_sum"])]
        with open(os.path.join("registro", "paute_pronostico.json"), "w", encoding="utf-8") as fo:
            json.dump({"generado": ahora.isoformat(timespec="minutes"), "dias": p1["time"], "lluvia_mm": ll}, fo, separators=(",", ":"))
    except Exception:
        pass
    try:   # laboratorio (investigador 20 dic, lluvia_coca_pron): lluvia diaria pronosticada en la cuenca del Coca (media de los 2
        c1, c2 = locs[3]["daily"], locs[4]["daily"]   # puntos del Coca). Solo registro: no cambia lo publicado.
        llc = [round(((a or 0) + (b or 0)) / 2, 1) for a, b in zip(c1["precipitation_sum"], c2["precipitation_sum"])]
        with open(os.path.join("registro", "coca_pronostico.json"), "w", encoding="utf-8") as fo:
            json.dump({"generado": ahora.isoformat(timespec="minutes"), "dias": c1["time"], "lluvia_mm": llc}, fo, separators=(",", ":"))
    except Exception:
        pass

    def cuenca(idx):
        pas, fut = [], []
        for j in idx:
            d = locs[j]["daily"]
            k = d["time"].index(hoy)
            pas.append(sum(x or 0 for x in d["precipitation_sum"][k - 7:k]))
            fut.append(sum(x or 0 for x in d["precipitation_sum"][k:k + 7]))
        return sum(pas) / len(pas), sum(fut) / len(fut)

    return tmax, cuenca([1, 2]), cuenca([3, 4]), gye["time"][i_t]


def categoria(pasado, futuro):
    """Regla fija: seco < 15 mm en 7 días; lluvia sostenida ('nino') solo si
    se esperan > 70 mm y ya llovieron > 40 mm la semana anterior; lo demás es
    un pulso de lluvia ('inamhi')."""
    if futuro < 15:
        return "seco"
    if futuro > 70 and pasado > 40:
        return "nino"
    return "inamhi"


NOMBRE_CAT = {"seco": "seco", "inamhi": "pulso de lluvia", "nino": "lluvia sostenida"}


def manual_activo(manual, clave, hoy):
    v = manual.get(clave)
    if v is None:
        return None
    hasta = manual.get(clave + "_hasta")
    if hasta and hoy > hasta:
        return None
    return v



# ---------------------------------------------------------------- Modelo calibrado con el historial
# Los parámetros los calcula scripts/calibrar.py una vez al día con todo el historial de Celec Sur.
# Aquí se preparan las entradas del día para modelo.js (que usan las dos páginas) y se repite el mismo
# cálculo en Python para guardar la predicción del día y medir después cuánto acertó.
F_PARAM = "parametros_modelo.json"
F_HIST = os.path.join("historial", "celec_diario.json")
F_CLIM = os.path.join("historial", "clima_lluvia_paute.json")
F_REG = os.path.join("registro", "predicciones.json")
F_VER = os.path.join("registro", "verificacion.json")
F_COCA_PRED = os.path.join("registro", "coca_predicciones.json")   # pronóstico GloFAS del río Coca en cada corrida
F_TRAY = os.path.join("registro", "trayectorias.json")             # trayectoria sin memoria de cada corrida (para la memoria de 48 h)
F_COTA_H = os.path.join("registro", "mazar_cota_horas.json")        # cota de Mazar hora a hora (Celec 30031; Luis 25 nov)
F_AMAL_H = os.path.join("registro", "amaluza_cota_horas.json")      # cota de Amaluza hora a hora (Celec 24019; Luis 27 nov)
F_PAUTE_QH = os.path.join("registro", "paute_cuenca_horas.json")    # caudal de la cuenca del Paute hora a hora (Celec 24812; Luis 19 nov)
MRID_CUENCA_PAUTE = 24812
F_MAZAR_QH = os.path.join("registro", "mazar_q_horas.json")         # caudal de entrada a Mazar hora a hora (Celec 30538; Luis 19 nov)
F_COCA_RIO = os.path.join("registro", "coca_rio.json")             # caudal REAL horario del río Coca en Coca Codo Sinclair (Celec, punto 100037)
MRID_COCA = 100037
# Coca Codo Sinclair: MW ≈ 5,25 × (caudal − 21 m³/s), con tope continuo de 1.200 MW (≈ 250 m³/s). Ajustado con la
# generación diaria de Cenace y el caudal de Celec (18–20 oct 2026); coincide con "240–250 m³/s para 1.200 MW".
CCS_K, CCS_E, CCS_CAP = 5.25, 21.0, 1200.0
RIO = None   # caché de caudales reales del río Coca (se llena en main)
TURB = None  # caché del caudal turbinado de Coca Codo (se llena en main)
# Cuánto se parece el río de los próximos días al caudal de AHORA; el resto lo pone su nivel NORMAL = mediana de los
# últimos 7 días (una crecida no la infla, a diferencia del promedio de 72 h). Desde el día 11 el río vuelve a ese nivel.
# Aprendido con el caudal horario de Celec (400 días, 1.448 casos; 597 tras crecidas): frente a la regla anterior
# (promedio de 72 h fijo) el sesgo optimista tras una crecida baja de +77/+75/+116 a +36/+14/+56 MW (días 4–10/11–20/21–30)
# y en días normales queda en ~0. Tras una crecida súbita los pesos aprendidos son casi iguales, así que no hace falta otra regla.
W_RIO = [0.565, 0.235, 0.158, 0.12, 0.147, 0.117, 0.084, 0.101, 0.108, 0.183]
F_COCA_OBS = os.path.join("registro", "coca_observado.json")       # caudal equivalente de Coca Codo (Cenace) en cada corrida   # cada predicción comparada con la cota real a la misma hora
HORIZ_VER = (1, 2, 3, 5, 7, 10, 14, 20, 30)


def _json_url(url, timeout=60, intentos=4):
    import time
    for k in range(intentos):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (simulador-mazar)"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except Exception:
            if k == intentos - 1:
                raise
            time.sleep(5 * (k + 1))


def _vol_amaluza(h, am_par):
    piso = am_par["piso"]; a, b = am_par["area"]
    if h <= piso:
        return 0.0
    return a * (h - piso) + b * ((h - 1971) ** 2 - (piso - 1971) ** 2) / 2


def serie_caudal_paute(par, q0, hoy_d, dias=61, semana_seca=False):
    """Caudal de entrada a Mazar día a día (relativo al de hoy) con el modelo lluvia–caudal calibrado.
    Lluvia: pronóstico ECMWF corregido por su sesgo medido en la cuenca (pronostica de más); desde el día 5
    se mezcla poco a poco con la lluvia normal de la fecha, que es la única que se usa desde el día 15."""
    locs = _json_url("https://api.open-meteo.com/v1/forecast?latitude=-2.75,-2.55&longitude=-78.85,-78.60"
                     "&daily=precipitation_sum&past_days=31&forecast_days=16&models=ecmwf_ifs025"
                     "&timezone=America%2FGuayaquil")
    sesgo = par.get("sesgo_lluvia_pronostico", 0.72)
    lluvia = {}
    for loc in locs:
        for t, v in zip(loc["daily"]["time"], loc["daily"]["precipitation_sum"]):
            if v is not None:
                lluvia.setdefault(t, []).append(v * sesgo)
    lluvia = {t: sum(v) / len(v) for t, v in lluvia.items()}
    clim = json.load(open(F_CLIM, encoding="utf-8"))
    if semana_seca:
        # Escenario "semana seca" (Luis, 4 nov): los próximos 7 días llueve la MITAD de lo normal para la fecha, y nunca más
        # que lo pronosticado. Antes era "como los 7 días anteriores": después de una semana muy lluviosa (28 oct–3 nov)
        # el escenario "seco" salía más lluvioso que el pronóstico y daba menos probabilidad de llegar a la zona crítica.
        for j in range(0, 8):
            d = hoy_d + timedelta(days=j)
            seco = 0.5 * clim[d.timetuple().tm_yday - 1]
            lluvia[d.isoformat()] = min(lluvia.get(d.isoformat(), seco), seco)
    def p(d):
        normal = clim[d.timetuple().tm_yday - 1]
        k = d.isoformat()
        if k not in lluvia:
            return normal
        j = (d - hoy_d).days
        w = 1.0 if j <= (7 if semana_seca else 5) else max(0.0, 1 - (j - 5) / 10)
        return w * lluvia[k] + (1 - w) * normal
    co = par["caudal_coef"]
    # caudal de los últimos 30 días (memoria de la sequía): historial de Celec + el de hoy
    H = json.load(open(F_HIST, encoding="utf-8"))
    hq = [H[k]["q"] for k in sorted(H) if k < hoy_d.isoformat()][-29:] + [q0]
    q = q0; serie = [1.0]
    for j in range(1, dias):
        d = hoy_d + timedelta(days=j)
        p36 = sum(p(d - timedelta(days=k)) for k in range(3, 7)) / 4
        p730 = sum(p(d - timedelta(days=k)) for k in range(7, 31)) / 24
        q = math.exp(co[0] + co[1] * math.log(max(q, 1.0)) + co[2] * math.log(max(sum(hq[-30:]) / len(hq[-30:]), 1.0))
                     + co[3] * p(d) + co[4] * p(d - timedelta(days=1)) + co[5] * p(d - timedelta(days=2))
                     + co[6] * p36 + co[7] * p730)
        hq.append(q)
        serie.append(round(q / q0, 4))
    previstos = sum(lluvia.get((hoy_d + timedelta(days=j)).isoformat(), 0) for j in range(1, 8))
    return serie, previstos


def serie_caudal_coca(dias=61):
    """Caudal del río Coca relativo al de hoy según el pronóstico hidrológico GloFAS (Open-Meteo)."""
    f = _json_url("https://flood-api.open-meteo.com/v1/flood?latitude=-0.2&longitude=-77.7"
                  f"&daily=river_discharge&past_days=1&forecast_days={dias}")
    v = [x for x in f["daily"]["river_discharge"]][1:1 + dias]
    if not v or not v[0]:
        raise ValueError("GloFAS sin datos para el río Coca")
    # Después de 10 días el pronóstico pierde precisión: su efecto se atenúa hacia el caudal de hoy
    out = []
    for j, x in enumerate(v):
        rel = min(2.5, max(0.4, (x or v[0]) / v[0]))
        w = 1.0 if j <= 10 else max(0.3, 1 - (j - 10) / 20)
        out.append(round(1 + (rel - 1) * w, 4))
    return out


def suavizar_empalme(serie, umbral=0.15, dias=10):
    """Luis 18 dic: GloFAS (Open-Meteo) empalma el pronóstico detallado (hasta ~día 15) con uno de largo plazo que sale
    más bajo, y el río Coca "cae" de golpe (p. ej. 1,16 → 0,72 del día 15 al 16). Un río no hace eso: si entre los días
    12 y 20 hay un salto > umbral (en logaritmo), se pasa del nivel de antes al de después en `dias` días."""
    if not serie or len(serie) < 22: return serie
    s = list(serie)
    j = max(range(12, 21), key=lambda k: abs(math.log(max(s[k + 1], 1e-6) / max(s[k], 1e-6))))
    if abs(math.log(max(s[j + 1], 1e-6) / max(s[j], 1e-6))) <= umbral: return serie
    if min(s[j], s[j + 1]) <= 0: return serie
    r = s[j] / s[j + 1]
    for k in range(1, dias + 1):
        if j + k < len(s): s[j + k] = round(s[j + k] * r ** (1 - k / dias), 4)
    return s


def perfil_py(kind, t, q0, target, serie):
    if kind == "auto" and serie and len(serie) > 1:
        i = min(len(serie) - 2, int(math.floor(t))); f = min(1.0, t - i)
        return q0 * (serie[i] + (serie[i + 1] - serie[i]) * f)
    if kind == "seco":
        return q0 * max(0.7, 1 - 0.01 * t)
    if kind in ("inamhi", "auto"):
        b0 = math.exp(-1.6)
        return q0 * (1 + 0.45 * max(0.0, math.exp(-((t - 2) ** 2) / 2.5) - b0) / (1 - b0))
    return q0 + (target - q0) * (1 - math.exp(-t / 7))


def sin_lluvia_py(qin, qout, cota, curva, observado=None, dias_obs=None, horizonte=60.0, dt=0.05):
    """Días hasta 2.116 y 2.115 m si lo que entra (qin) y sale (qout) de Mazar hoy se mantiene, en m³/s. None = no llega."""
    if qin is None or qout is None or qout <= qin:
        return {"qin": None if qin is None else round(qin), "qout": None if qout is None else round(qout), "dias_critica": None, "dias_parada": None}
    h, t, out = float(cota), 0.0, {}
    for u in (2116, 2115):
        while h > u and t < horizonte:
            area = curva["a"] + curva["b"] * (h - 2115)          # hm³ por metro a esa cota (la misma del ritmo de hoy)
            h -= (qout - qin) * 0.0864 * dt / max(0.5, area); t += dt
        out[u] = round(t, 1) if h <= u else None
    return {"qin": round(qin), "qout": round(qout), "dias_critica": out[2116], "dias_parada": out[2115],
            "lluvia_extra_llego": None if observado is None else max(0.0, round(observado, 2)), "dias_observados": dias_obs}


def simular_py(P, ctx, par, horizonte=60, pasos=False):
    """Mismo cálculo que modelo.js → simular(). pasos=True (solo el laboratorio, auditor 19 nov) guarda cada paso de 6 h en vez
    de solo los días enteros; por defecto no cambia nada."""
    dt = 0.25
    a, b = par["curva_mazar"]["a"], par["curva_mazar"]["b"]
    vol = lambda x: a * x + b * x * x / 2
    xo = lambda v: 0.0 if v <= 0 else (-a + math.sqrt(a * a + 2 * b * v)) / b
    kms, beta, eta = par["k_molino_sopladora"], par["beta_cuenca_intermedia"], par["eficiencia_mazar"]
    amC = ctx["amaluzaCota"]; am_rest = _vol_amaluza(amC, par["amaluza"]); am_ritmo = max(0.0, ctx["amaluzaRitmo"])
    V = vol(ctx["cota"] - 2115); VMAX = vol(2153 - 2115); Vv = V
    kA = float(ctx.get("ajuste") or 1.0)
    mem = ctx.get("memoria") or None
    mem_at = (lambda t: float(mem[min(len(mem) - 1, int(math.floor(t)))] or 0.0)) if mem else (lambda t: 0.0)
    fac = ctx.get("ccsFactor") or None
    # Solo laboratorio (Luis, 9 nov; el titular no usa estas claves): aporte fijo de los ríos entre Mazar y Amaluza
    # (m³/s) y "domingo parado" (Mazar cerrado domingos/feriados mientras Amaluza tenga agua; al día siguiente Mazar la repone).
    inter_fijo = ctx.get("interFijo")
    peso_rf_otras = ctx.get("otrasPesoRf")   # solo laboratorio (cerebro 23 nov): None = como el titular
    dom = ctx.get("domingoParado") or None
    # Solo laboratorio (Luis, 27 nov; el titular no usa esta clave): el Cenace opera el Paute como un múltiplo de lo que
    # permite el agua que entra ("a filo de agua"): Paute = min(lo que pide la demanda, veces × filo de agua).
    tope_filo = ctx.get("pauteFilo")
    deuda = float((dom or {}).get("deuda0") or 0.0); pago_ritmo = deuda

    def fac_at(t):   # paro de Coca Codo: fracción de lo que permite el río (igual que modelo.js)
        if not fac:
            return 1.0
        i = int(math.floor(t))
        if i >= len(fac) - 1:
            return float(fac[-1])
        return fac[i] + (fac[i + 1] - fac[i]) * (t - i)
    diarios, cruce = [], None
    for step in range(int(horizonte / dt) + 1):
        t = step * dt
        # cota al INICIO del paso: el registro del día t es la cota en t (antes quedaba 6 h adelantado)
        cota_ini, cotaV_ini = 2115 + xo(V), 2115 + (xo(Vv) if Vv > 0 else Vv / a)
        dia = (ctx["diaSemana0"] + int(math.floor(t))) % 7
        qin = perfil_py(P["wPaute"], t, P["qMazar"], 66, ctx["serieMazar"])
        qc = perfil_py(P["wCoca"], t, P["qCoca"], 280, ctx["serieCoca"])
        rf = min(1.35, max(0.8, qc / P["qCoca"]))
        plan = (ctx.get("cutPlan") or [])
        kd = int(math.floor(t))
        if kd < len(plan) and isinstance(plan[kd], (int, float)) and not isinstance(plan[kd], bool):
            cut = plan[kd]
        else:
            cut = P["cut"] if (not ctx.get("cutDias") or ctx["cutDias"][dia]) else 0
        fer = ctx.get("feriados") or []
        dd = 0 if (kd < len(fer) and fer[kd]) else dia      # feriado: Paute como un domingo (historial 2010–2026)
        dx = ctx.get("demandaExtra")   # Luis 7 dic: MW que se suman a la demanda por día (calor/lluvia de Guayaquil del titular)
        demanda = P["demanda"] + ctx["deltaDia"][dd] - cut + (float(dx[kd]) if dx and kd < len(dx) and dx[kd] is not None else 0.0)
        ccs = min(5 * qc, 1200) * (0.5 if qc > 450 else 1) * fac_at(t)
        otr = ctx.get("otrasRios")
        # Solo laboratorio (cerebro 23 nov; el titular no usa esta clave): peso del río Coca en las "otras" sin serie propia
        rf_otras = rf if peso_rf_otras is None else 1 + peso_rf_otras * (rf - 1)
        if ctx.get("otrasTopeRf") is not None:   # solo laboratorio (cerebro 7 dic, otras_tope_105); el titular no usa esta clave
            rf_otras = min(rf_otras, float(ctx["otrasTopeRf"]))
        if otr and otr.get("serie"):
            se = otr["serie"]; i = int(math.floor(t))
            sv = se[-1] if i >= len(se) - 1 else se[i] + (se[i + 1] - se[i]) * (t - i)
            other = P["other"] * ((1 - otr["frac"]) * rf_otras + otr["frac"] * sv)
        else:
            other = P["other"] * rf_otras
        req = demanda - ccs - other - P["therm"] - P["imp"]
        cota_ahora = 2115 + xo(V)
        kmz = 0.00981 * eta * max(20.0, cota_ahora - amC)
        saque = min(am_ritmo * dt, am_rest); am_rest -= saque
        inter = (inter_fijo if inter_fijo is not None else beta * qin) + saque / dt / 0.0864
        pv = min(max(req, 0), 1757)
        if tope_filo:
            pv = min(pv, tope_filo * (qin * (0.00981 * eta * max(20.0, 2115 + (xo(Vv) if Vv > 0 else Vv / a) - amC) + kms) + kms * (inter - saque / dt / 0.0864)))
        kmzv = 0.00981 * eta * max(20.0, 2115 + (xo(Vv) if Vv > 0 else Vv / a) - amC)
        dqv = qin - max(0.0, (pv - kms * inter) / (kmzv + kms))
        if dqv < 0:
            dqv *= kA
        dqv += mem_at(t)
        Vv = min(VMAX, Vv + dqv * 86400 * dt / 1e6)
        if V > 0:
            paute = min(max(req, 0), 1757)
            if tope_filo:
                paute = min(paute, tope_filo * (qin * (kmz + kms) + kms * (inter - saque / dt / 0.0864)))   # sin lo que se saca de Amaluza: así se midió
            qt = max(0.0, (paute - kms * inter) / (kmz + kms))
            if dom is not None and dd == 0:           # domingo/feriado: Molino usa primero Amaluza, Mazar solo lo que falte
                pide = max(0.0, paute / kms - inter)
                da = max(0.0, min(pide, am_rest / dt / 0.0864))
                am_rest -= da * dt * 0.0864; deuda += da * dt * 0.0864; pago_ritmo = deuda
                qt = max(0.0, (paute - kms * (inter + da)) / (kmz + kms))
            elif dom is not None and deuda > 1e-9:    # día siguiente: Mazar repone a Amaluza lo prestado (en ~1 día)
                pago = min(deuda, max(pago_ritmo, 0.3) * dt)
                deuda -= pago; am_rest += pago
                qt += pago / dt / 0.0864
            dq = qin - qt
            if dq < 0:
                dq *= kA                      # autoajuste: corrige la bajada según los aciertos recientes
            dq += mem_at(t)                   # memoria de las corridas de las últimas 48 h
            Vp = V; V += dq * 86400 * dt / 1e6
            V = min(V, VMAX)
            if V <= 0 and cruce is None:
                cruce = t + dt * (Vp / (Vp - V)); V = 0.0
        else:
            filo = qin * (kmz + kms) + kms * inter
            paute = min(max(req, 0), filo, 1757)
            qt = max(0.0, (paute - kms * inter) / (kmz + kms))
            V += max(0.0, qin - qt) * 86400 * dt / 1e6
        if pasos or abs(t - round(t)) < 1e-9:
            diarios.append({"t": t, "cota": cota_ini, "cotaV": cotaV_ini,
                            "paute": paute, "qturb": qt, "qin": qin})
    return diarios, cruce


# Corte de la memoria: solo se promedian corridas hechas con el modelo vigente. Se mueve cuando cambia la forma de
# calcular (28-oct-2026 20:50: paro de Coca Codo + autoajuste del caudal del Paute), no por datos raros.
# 31-oct-2026 18:00 (Luis, 1 nov: un corte más suave que las 00:00, para que pocas corridas no muevan de golpe el número): patrón semanal de la demanda nacional; las corridas anteriores suponían Paute ~890 MW
# cuando fue ~270 y arrastraban ~−17 m³/s de pesimismo en la memoria (Mazar subió 1,13 m en 24 h, ellas decían ~0).
MEMORIA_DESDE = "2026-10-31T18:00:00-05:00"


# Cortes conocidos (Luis, 30-oct-2026): un anuncio de cortes es un HECHO, no ruido. Cada corrida guarda los cortes que
# suponía por fecha; si el plan de hoy es distinto en alguna fecha futura, su trayectoria se corrige con la diferencia
# que produce ese cambio (simulada con los datos de hoy) antes de promediar. Así el anuncio entra de una vez en la
# memoria, el número grande y las trayectorias del laboratorio; los pronósticos (lluvia, río) se siguen promediando.
# Corridas guardadas antes de CORTES_DESDE no traen "cortes": en las 48 h previas todas suponían 0 MW desde el 31 oct.
CORTES_DESDE = "2026-10-30T17:00:00-05:00"


FERIADOS_PASADOS = {"2026-01-01", "2026-02-16", "2026-02-17", "2026-04-03", "2026-05-01", "2026-05-25", "2026-08-10", "2026-10-09"}


def patron_demanda(manual, dias=91, min_por_dia=3):
    """Patrón semanal de la demanda nacional por la parte que toma Paute (MW; 0 = domingo) con el balance diario del Cenace
    (registro/generacion.json) de los últimos `dias`, solo días SIN cortes registrados/planificados ni feriados.
    None si falta algún día de la semana con al menos `min_por_dia` datos."""
    try:
        b = (_leer_json(os.path.join("registro", "generacion.json"), {}) or {}).get("balance") or {}
        reg = dict((manual.get("cortes_plan") or {})); reg.update(manual.get("cortes_registro") or {})
        fer = FERIADOS_PASADOS | set((manual.get("feriados") or {}).keys())
        ks = sorted(b)[-dias:]
        por = {}
        for k in ks:
            v = b[k]
            if not isinstance(v.get("total"), (int, float)) or k in fer or (reg.get(k) or 0) > 0: continue
            dem = v["total"] + (v.get("imp_col") or 0) + (v.get("imp_peru") or 0) - (v.get("exp_col") or 0) - (v.get("exp_peru") or 0)
            por.setdefault((datetime.fromisoformat(k).weekday() + 1) % 7, []).append(dem)
        if len(por) < 7 or min(len(x) for x in por.values()) < min_por_dia: return None
        med = [sum(por[i]) / len(por[i]) for i in range(7)]
        m = sum(med) / 7
        # En el modelo toda variación de demanda cae sobre Paute (la térmica queda fija); en la realidad Paute toma solo una
        # parte. Se mide esa parte con los desvíos dentro de la semana (demanda vs Paute, mismos días): hoy ≈ 0,8.
        cp = _leer_json(F_HIST, {}) or {}
        xs, ys = [], []
        for k in ks:
            v, c = b[k], cp.get(k) or {}
            pa = ((c.get("maz") or 0) + (c.get("mol") or 0) + (c.get("sop") or 0)) / 24
            if not isinstance(v.get("total"), (int, float)) or pa < 50: continue
            xs.append(v["total"] + (v.get("imp_col") or 0) + (v.get("imp_peru") or 0) - (v.get("exp_col") or 0) - (v.get("exp_peru") or 0)); ys.append(pa)
        dv = lambda a: [a[i] - sum(a[max(0, i - 3):i + 4]) / len(a[max(0, i - 3):i + 4]) for i in range(len(a))]
        dx, dy = dv(xs), dv(ys)
        den = sum(x * x for x in dx)
        parte = max(0.5, min(1.0, sum(x * y for x, y in zip(dx, dy)) / den)) if len(xs) >= 30 and den > 0 else 0.8
        pat = [round((x - m) * parte, 1) for x in med]
        try:   # último patrón válido: respaldo si los cortes diarios dejan sin días limpios (revisor)
            with open(os.path.join("registro", "patron_demanda.json"), "w", encoding="utf-8") as fo:
                json.dump({"fecha": ks[-1], "patron": pat, "parte_paute": round(parte, 3), "dias_regresion": len(xs),
                           "dias_por_dia": [len(por[i]) for i in range(7)]}, fo)
        except Exception:
            pass
        return pat
    except Exception:
        return None


def cortes_efectivos(P, ctx, fecha0, dias=60):
    """MW de corte que la simulación usa en cada fecha (misma regla que simular_py). Solo fechas con corte.
    Un feriado (Luis, 31 oct) cuenta como corte equivalente: lo que Paute baja ese día frente a un día normal de esa
    semana (deltaDia del día − deltaDia del domingo). Así las corridas que no sabían del feriado se corrigen de golpe."""
    out, plan, fer = {}, (ctx.get("cutPlan") or []), (ctx.get("feriados") or [])
    for k in range(dias + 1):
        dia = (ctx["diaSemana0"] + k) % 7
        if k < len(plan) and isinstance(plan[k], (int, float)) and not isinstance(plan[k], bool):
            v = plan[k]
        else:
            v = P["cut"] if (not ctx.get("cutDias") or ctx["cutDias"][dia]) else 0
        if k < len(fer) and fer[k] and ctx.get("deltaDia"):
            v = v + max(0.0, ctx["deltaDia"][dia] - ctx["deltaDia"][0])
        if v:
            out[(fecha0 + timedelta(days=k)).isoformat()] = round(float(v), 1)
    return out


def ajuste_por_cortes(P, ctx, par, fecha0, plan_hoy, horizonte=60):
    """Devuelve f(plan_de_otra_corrida) → lista de diferencias de cota (m) por día desde hoy: lo que cambia la
    trayectoria de HOY si en vez de los cortes que esa corrida suponía se usan los de hoy (solo fechas desde mañana).
    None si no hay diferencia."""
    cache = {}
    fechas = [(fecha0 + timedelta(days=k)).isoformat() for k in range(1, horizonte + 1)]
    base = [float(plan_hoy.get(fecha0.isoformat(), 0.0))] + [float(plan_hoy.get(f, 0.0)) for f in fechas]

    def dz(plan_e, hasta=None):
        # hasta: última fecha que cubría esa corrida; más allá se toma el plan de hoy (no hay diferencia que corregir)
        alt = [base[0]] + [float(plan_e.get(f, 0.0)) if (hasta is None or f <= hasta) else b for f, b in zip(fechas, base[1:])]
        if all(abs(x - y) < 1 for x, y in zip(base, alt)):
            return None
        clave = tuple(round(x) for x in alt)
        if clave not in cache:
            # los feriados ya van como corte equivalente dentro de base/alt: no contarlos dos veces
            c1 = dict(ctx, cutPlan=base, memoria=None, feriados=None); c2 = dict(ctx, cutPlan=alt, memoria=None, feriados=None)
            d1, _ = simular_py(dict(P), c1, par, horizonte=horizonte)
            d2, _ = simular_py(dict(P), c2, par, horizonte=horizonte)
            cache[clave] = [a["cotaV"] - b["cotaV"] for a, b in zip(d1, d2)]
        return cache[clave]
    return dz


def memoria_corridas(ts, cota0, diarios, par, horas=48, tope=40.0, cortes=None, ajuste=None, cortes_base=None, guardar=True):
    """Ladrillo a ladrillo: guarda la trayectoria de esta corrida (sin memoria) y calcula cuánto difiere de ella
    el promedio de las corridas de las últimas `horas` (cada una anclada a su propia cota). Devuelve la diferencia
    como caudal de corrección diario (m³/s) para que ningún dato suelto mueva sola la proyección."""
    t_now = datetime.fromisoformat(ts)
    cv = [round(d["cotaV"], 3) for d in diarios]
    reg = [e for e in _leer_json(F_TRAY, []) if not guardar or e.get("ts") != ts]   # sin guardar: se conserva la corrida buena previa
    nueva = {"ts": ts, "cota": cota0, "cv": cv, "al": 1}   # al: trayectoria alineada (cv[k] = cota en el día k)
    if cortes is not None:
        nueva["cortes"] = cortes                          # cortes que suponía esta corrida, por fecha (solo > 0)
    if guardar:
        reg.append(nueva)     # una corrida con Celec o Cenace caídos no entra a la memoria (1 nov: una así movió el número 15 → 26 días)
    reg = [e for e in reg if (t_now - datetime.fromisoformat(e["ts"])).total_seconds() <= 72 * 3600]
    reg.sort(key=lambda e: e["ts"])
    os.makedirs("registro", exist_ok=True)
    with open(F_TRAY, "w", encoding="utf-8") as fo:
        json.dump(reg, fo, ensure_ascii=False, separators=(",", ":"))
    def en(a, x):
        n = len(a) - 1
        if x >= n:
            return a[n] + (a[n] - a[n - 1]) * (x - n)
        i = int(math.floor(x)); return a[i] + (a[i + 1] - a[i]) * (x - i)
    def pos(e, x):
        # Corridas guardadas antes del 23-oct-2026 tienen cv adelantado 6 h (cv[k] = cota en k + 0,25 días)
        if e.get("al"):
            return en(e["cv"], x)
        if x >= 0.25:
            return en(e["cv"], x - 0.25)
        return e["cota"] + (e["cv"][0] - e["cota"]) * x / 0.25
    usadas = []
    corte = datetime.fromisoformat(MEMORIA_DESDE)
    for e in reg:
        o = (t_now - datetime.fromisoformat(e["ts"])).total_seconds() / 86400
        if 0 <= o < horas / 24 and datetime.fromisoformat(e["ts"]) >= corte:
            usadas.append((e, o))
    if not usadas:
        return None, 0, None
    # Cortes conocidos: corrige las corridas que suponían otros cortes (ver CORTES_DESDE). No se guarda corregido:
    # cada corrida recalcula la diferencia con los datos de ese momento, y si un corte se cancela, se deshace solo.
    n_cortes = 0
    if ajuste is not None and cortes is not None:
        lim = datetime.fromisoformat(CORTES_DESDE)
        def en0(r, x):
            if x <= 0:
                return 0.0
            return en(r, x)
        nuevas = []
        for e, o in usadas:
            if e["ts"] != ts and e.get("al"):
                pe = e.get("cortes")
                if pe is None:
                    # sin "cortes" guardados: antes de CORTES_DESDE no suponían ninguno; después, los cortes de hoy SIN
                    # feriados (cortes_base), porque esas corridas no sabían de los feriados
                    pe = {} if datetime.fromisoformat(e["ts"]) < lim else (cortes_base if cortes_base is not None else cortes)
                try:
                    hasta = (datetime.fromisoformat(e["ts"]).date() + timedelta(days=len(e["cv"]) - 1)).isoformat()
                    r = ajuste(pe, hasta) if isinstance(pe, dict) else None
                except Exception:
                    r = None   # una entrada dañada no apaga la memoria: esa corrida queda sin corregir
                if r:
                    e = dict(e, cv=[c + en0(r, k - o) for k, c in enumerate(e["cv"])])
                    n_cortes += 1
            nuevas.append((e, o))
        usadas = nuevas
    # Peso de cada corrida: (1) antigüedad, la mitad cada 24 h; (2) acierto, comparando lo que dijo con la cota REAL de
    # las corridas que vinieron después (error de 0,5 m → pesa 60 % menos). La corrida más nueva, que aún no se puede
    # comparar, recibe el mejor acierto del grupo. Probado con 52 corridas: mismo error a 1–3 días que pesos iguales,
    # pero el número responde a lo que la realidad confirma (p. ej. una crecida) sin saltar más de ~5 días por corrida.
    def acierto(e, o):
        err = []
        for f, of in usadas:
            if of < o:
                err.append(pos(e, o - of) - f["cota"])
        if not err:
            return None
        rmse = math.sqrt(sum(x * x for x in err) / len(err))
        return math.exp(-0.5 * (rmse / 0.5) ** 2), rmse
    ac = [acierto(e, o) for e, o in usadas]
    mejor = max([x[0] for x in ac if x], default=1.0)
    pesos = [(0.5 ** o) * (x[0] if x else mejor) for (e, o), x in zip(usadas, ac)]
    sw = sum(pesos)
    a, b = par["curva_mazar"]["a"], par["curva_mazar"]["b"]
    V = lambda c: (a * (c - 2115) + b * (c - 2115) ** 2 / 2) if c >= 2115 else (c - 2115) * a
    cb = lambda t: cota0 + sum(w * (pos(e, o + t) - pos(e, o)) for (e, o), w in zip(usadas, pesos)) / sw
    mem = []
    for d in range(len(cv) - 1):
        v = ((V(cb(d + 1)) - V(cb(d))) - (V(cv[d + 1]) - V(cv[d]))) * 1e6 / 86400
        mem.append(max(-tope, min(tope, v)))
    # Fechas de cruce de cada corrida (2.116 entrada a la zona crítica y 2.115 parada de Mazar): dan el RANGO del
    # número grande; el número es el cruce de la trayectoria promedio ponderada (cruce_cb, desde el 3 nov).
    def cruce(e, U):
        c, d = e["cv"], (0.0 if e.get("al") else 0.25)
        if not e.get("al") and c[0] <= U < e["cota"]:
            return (e["cota"] - U) / max(1e-6, e["cota"] - c[0]) * 0.25
        for k in range(1, len(c)):
            if c[k] <= U:
                return d + k - 1 + (c[k - 1] - U) / max(1e-6, c[k - 1] - c[k])
        return None
    def cruce_cb(U):
        n = len(cv) - 1
        prev = cb(0)
        if prev <= U:
            return 0.0
        for k in range(1, n + 1):
            c = cb(k)
            if c <= U:
                return k - 1 + (prev - U) / max(1e-6, prev - c)
            prev = c
        return None
    def num(U):
        vals = []
        for (e, o), w in zip(usadas, pesos):
            c = cruce(e, U)
            vals.append((max(0.0, (c if c is not None else 60.0) - o), w, c is not None))
        dias = sum(v * w for v, w, _ in vals) / sw
        orden = sorted(vals)
        acum, lo, hi = 0.0, None, None
        for v, w, _ in orden:
            acum += w / sw
            if lo is None and acum >= 0.1:
                lo = v
            if hi is None and acum >= 0.9:
                hi = v
        # Luis, 3 nov: el número es la fecha en que la TRAYECTORIA PROMEDIO (cb, la misma de la gráfica) cruza U, no el
        # promedio de las fechas: si una corrida queda rozando la línea por centímetros, contarla como "60 días" movía el
        # número una semana (3 nov 21:00: promedio de fechas 21,2 días; trayectoria promedio ~14,5). El rango sigue
        # saliendo de las fechas de cada corrida, porque es la incertidumbre.
        c_prom = cruce_cb(U)
        d_num = c_prom if c_prom is not None else 60.0
        if lo is not None and hi is not None and not (lo <= d_num <= hi):
            print(f"Número grande ({U}): la trayectoria promedio da {d_num:.1f} días, fuera del rango {lo:.1f}–{hi:.1f}; se ajusta al borde")
            d_num = min(max(d_num, lo), hi)
        return {"dias": round(d_num, 1), "rango": [round(lo, 1), round(hi, 1)],
                "entran": round(sum(w for _, w, x in vals if x) / sw, 2), "promedio_fechas": round(dias, 1)}
    numero = {"critica": num(2116.0), "parada": num(2115.0), "corridas": len(usadas),
              "peso_ultima": round(pesos[-1] / sw, 3), "corregidas_por_cortes": n_cortes,
              "nota": "fecha en que la trayectoria promedio ponderada de las corridas de las últimas 48 h (antigüedad y acierto) cruza la cota; el rango sale de las fechas de cada corrida"}
    return mem, len(usadas), numero


def rango_py(diarios, cuant, cota0, umbral=2115):
    """Mismo cálculo que modelo.js → rango()."""
    if not cuant:
        return None
    hs = sorted(int(h) for h in cuant)
    def q(t, i):
        h = hs[0]
        for k in hs:
            if abs(k - t) < abs(h - t):
                h = k
        return cuant[str(h)][i]
    def cruza(i):
        for k in range(1, len(diarios)):
            c1 = cota0 - q(diarios[k]["t"], i) * (cota0 - diarios[k]["cotaV"])
            if c1 <= umbral:
                c0 = cota0 - q(diarios[k - 1]["t"], i) * (cota0 - diarios[k - 1]["cotaV"])
                return diarios[k - 1]["t"] + (c0 - umbral) / max(1e-6, c0 - c1)
        return None
    if cota0 <= umbral:
        return 0.0, 0.0
    return cruza(1), cruza(0)


def date_from(txt):
    from datetime import date as _d
    return _d.fromisoformat(txt)



def zona_critica_py(diarios, cruce, cota0, umbral=2116.0):
    """Mismo cálculo que modelo.js → zonaCritica(): entrada y salida de la zona crítica (2.116 m),
    punto más bajo de ese episodio y si la parada (2.115 m) ocurre dentro de él."""
    entrada = 0.0 if cota0 <= umbral else None
    salida = None
    for k in range(1, len(diarios)):
        a, b = diarios[k - 1], diarios[k]
        if entrada is None:
            if b["cota"] <= umbral:
                entrada = a["t"] + (a["cota"] - umbral) / max(1e-6, a["cota"] - b["cota"])
        elif b["cota"] > umbral:
            salida = a["t"] + (umbral - a["cota"]) / max(1e-6, b["cota"] - a["cota"])
            break
    minimo = None
    if entrada is not None:
        for r in diarios:
            if r["t"] >= math.floor(entrada) and (salida is None or r["t"] <= math.ceil(salida)) \
                    and (minimo is None or r["cota"] < minimo["cota"]):
                minimo = {"t": r["t"], "cota": round(r["cota"], 2)}
    en_ventana = cruce is not None and entrada is not None and (salida is None or cruce <= salida)
    return {"entrada": entrada, "salida": salida, "parada": cruce, "parada_en_ventana": en_ventana, "minimo": minimo}

def probabilidades_py(diarios, perc, cota0, umbral, horizontes=(7, 14, 30)):
    """Mismo cálculo que modelo.js → probabilidades()."""
    if not perc:
        return None
    hs = sorted(int(h) for h in perc)
    n = len(perc[str(hs[0])])
    def r(t, i):
        h = hs[0]
        for k in hs:
            if abs(k - t) < abs(h - t):
                h = k
        return perc[str(h)][i]
    tiempos = []
    for i in range(n):
        tc = 0.0 if cota0 <= umbral else None
        for k in range(1, len(diarios)):
            if tc is not None:
                break
            c1 = cota0 - r(diarios[k]["t"], i) * (cota0 - diarios[k]["cotaV"])
            if c1 <= umbral:
                c0 = cota0 - r(diarios[k - 1]["t"], i) * (cota0 - diarios[k - 1]["cotaV"])
                tc = diarios[k - 1]["t"] + (c0 - umbral) / max(1e-6, c0 - c1)
        tiempos.append(tc)
    return {str(H): round(sum(1 for t in tiempos if t is not None and t <= H) / n, 3) for H in horizontes}



def _leer_json(ruta, defecto):
    try:
        return json.load(open(ruta, encoding="utf-8"))
    except Exception:
        return defecto


def autoajuste(ver, hoy_d):
    """Factor que corrige la bajada del modelo según cómo le fue de verdad (verificaciones a 1 y 2 días de los
    últimos 21 días). Se acerca a 1 cuando hay pocos datos (cada día distinto cuenta como un caso), y se limita
    a 0,80–1,30. Con menos de 3 días distintos no corrige."""
    desde = (hoy_d - timedelta(days=21)).isoformat()
    rat, dias = [], set()
    for v in ver:
        if v["h"] in (1, 2) and v["pred_ts"][:10] >= desde and v.get("cota0") is not None:
            cp = v["cota0"] - v["pred"]; cr = v["cota0"] - v["real"]
            if cp > 0.2:
                rat.append(cr / cp); dias.add(v["pred_ts"][:10])
    n = len(dias)
    if n < 3 or not rat:
        return {"factor": 1.0, "dias": n, "casos": len(rat), "ratio_mediana": None,
                "nota": "todavía pocos días comparados; sin corrección"}
    rat.sort(); med = rat[len(rat) // 2] if len(rat) % 2 else (rat[len(rat) // 2 - 1] + rat[len(rat) // 2]) / 2
    f = 1 + (med - 1) * n / (n + 10)
    f = max(0.80, min(1.30, f))
    return {"factor": round(f, 3), "dias": n, "casos": len(rat), "ratio_mediana": round(med, 3),
            "nota": f"la realidad bajó {med:.2f} veces lo predicho; se corrige {f:.3f} (con {n} días)"}


def verificar(ahora_lectura, cota_ahora):
    """Compara cada predicción guardada con la cota REAL de Celec Sur a la misma hora, 1–30 días después.
    Lee los puntos horarios de hoy y de los 2 días anteriores, así recupera lo que no alcanzó a ver antes."""
    reg = _leer_json(F_REG, [])
    ver = _leer_json(F_VER, [])
    hechas = {(v["pred_ts"], v["h"]) for v in ver}
    pts = {}
    d0 = ahora_lectura.date()
    for k in range(0, 3):
        try:
            for ts, val in _celec_puntos(30031, d0 - timedelta(days=k)):
                t = datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(ahora_lectura.tzinfo)
                pts[t.strftime("%Y-%m-%dT%H")] = val
        except Exception as e:
            log(f"Verificación: no se pudieron leer las cotas horarias ({e})")
    pts[ahora_lectura.strftime("%Y-%m-%dT%H")] = cota_ahora
    nuevas = 0
    for e in reg:
        ts = e.get("ts") or f"{e['fecha']}T{e.get('hora', '07:00')}:00-05:00"
        t0 = datetime.fromisoformat(ts)
        for h in HORIZ_VER:
            if (ts, h) in hechas:
                continue
            if e.get("traj") and len(e["traj"]) >= h:
                pred = e["traj"][h - 1]
            elif e.get("cota_pred", {}).get(str(h)) is not None:
                pred = e["cota_pred"][str(h)]
            else:
                continue
            obj = t0 + timedelta(days=h)
            real = pts.get(obj.strftime("%Y-%m-%dT%H"))
            if real is None:
                continue
            ver.append({"pred_ts": ts, "h": h, "obj_ts": obj.isoformat(timespec="minutes"), "cota0": e.get("cota"),
                        "pred": round(pred, 2), "real": round(real, 2), "err": round(pred - real, 2),
                        "origen": e.get("origen", "robot")})
            hechas.add((ts, h)); nuevas += 1
    limite = (d0 - timedelta(days=200)).isoformat()
    ver = sorted([v for v in ver if v["pred_ts"][:10] >= limite], key=lambda v: (v["obj_ts"], v["h"]))
    with open(F_VER, "w", encoding="utf-8") as fo:
        json.dump(ver, fo, ensure_ascii=False, indent=0)
    return ver, nuevas


def resumen_aciertos(ver):
    """Error medio y sesgo por horizonte (sesgo > 0: el modelo dijo más alto de lo que fue, optimista)."""
    out = {}
    for h in HORIZ_VER:
        es = [v["err"] for v in ver if v["h"] == h]
        if es:
            out[str(h)] = {"n": len(es), "dias": len({v["pred_ts"][:10] for v in ver if v["h"] == h}),
                           "error_medio_m": round(sum(abs(x) for x in es) / len(es), 2),
                           "sesgo_m": round(sum(es) / len(es), 2)}
    ult = [v for v in ver if v["h"] == 1]
    ultimo = ult[-1] if ult else None
    recientes = [v for v in ver if v["h"] == 1][-8:]
    # Última semana (por fecha verificada): error típico (mediana), 9 de cada 10 por debajo de (p90) y comparación
    # con "suponer que el nivel no cambia" (persistencia), que es la referencia mínima de cualquier pronóstico.
    semana = {}
    if ver:
        lim = max(v["obj_ts"] for v in ver)[:10]
        lim = (datetime.fromisoformat(lim) - timedelta(days=7)).date().isoformat()
        for h in HORIZ_VER:
            vv = [v for v in ver if v["h"] == h and v["obj_ts"][:10] > lim and v.get("cota0") is not None]
            if len(vv) >= 5:
                e = sorted(abs(v["err"]) for v in vv)
                pers = sum(abs(float(v["cota0"]) - v["real"]) for v in vv) / len(vv)
                semana[str(h)] = {"n": len(vv), "mediana_m": e[len(e) // 2], "p90_m": e[min(len(e) - 1, int(0.9 * len(e)))],
                                  "error_medio_m": round(sum(e) / len(e), 2), "persistencia_m": round(pers, 2)}
    # Detalle de la última semana a 1 día, día por día (panel "Aciertos de la semana"): cuántas predicciones, cuántas con
    # 5 cm o menos, error típico, mejor acierto, y horas de paro de Coca Codo ese día (explica los días con más error).
    det = None
    v1 = [v for v in ver if v["h"] == 1 and v.get("cota0") is not None]
    if v1:
        dias_obj = sorted({v["obj_ts"][:10] for v in v1})[-7:]
        sel = [v for v in v1 if v["obj_ts"][:10] in dias_obj]
        try:
            rio = RIO if RIO else _leer_json(F_COCA_RIO, {})
            tur = _leer_json(F_CCS_TURB, {})
        except Exception:
            rio, tur = {}, {}
        def paro_h(d):
            n = 0
            for k, q in rio.items():
                if k.startswith(d) and k in tur:
                    pos = ccs_mw_rio(float(q))
                    if pos >= 300 and float(tur[k]) * 8 * 5.25 < 0.5 * pos:
                        n += 1
            return n
        filas = []
        for d in dias_obj:
            vv = [v for v in sel if v["obj_ts"][:10] == d]
            e = sorted(abs(v["err"]) for v in vv)
            b = min(vv, key=lambda v: abs(v["err"]))
            filas.append({"dia": d, "n": len(vv), "n5": sum(1 for x in e if x <= 0.05), "n10": sum(1 for x in e if 0.05 < x <= 0.10), "mediana_m": e[len(e) // 2],
                          "mejor": {k: b[k] for k in ("pred_ts", "obj_ts", "pred", "real", "err")}, "paro_h": paro_h(d)})
        e = sorted(abs(v["err"]) for v in sel)
        b = min(sel, key=lambda v: (abs(v["err"]), v["obj_ts"]))
        det = {"dias": filas, "n": len(sel), "n5": sum(1 for x in e if x <= 0.05),
               "n10": sum(1 for x in e if 0.05 < x <= 0.10),   # error de más de 5 y hasta 10 cm (Luis, 31 oct)
               "hasta": {str(c): sum(1 for x in e if x <= c / 100 + 1e-9) for c in (5, 10, 15, 20, 30, 40)},
               "sesgo_m": round(sum(v["err"] for v in sel) / len(sel), 3),
               # dirección: solo cuando Mazar se movió ≥ 1 cm; predecir "queda igual" (< 1 cm) no cuenta como acierto
               "direccion": (lambda dv: round(sum(1 for r_, p_ in dv if abs(p_) >= 0.01 - 1e-9 and (r_ > 0) == (p_ > 0)) / len(dv), 3) if dv else None)(
                   [(v["real"] - float(v["cota0"]), v["pred"] - float(v["cota0"])) for v in sel if abs(v["real"] - float(v["cota0"])) >= 0.01 - 1e-9]),
               "mediana_m": e[len(e) // 2],
               "p90_m": e[min(len(e) - 1, int(0.9 * len(e)))], "error_medio_m": round(sum(e) / len(e), 2),
               "persistencia_m": round(sum(abs(float(v["cota0"]) - v["real"]) for v in sel) / len(sel), 2),
               "mejor": {k: b[k] for k in ("pred_ts", "obj_ts", "pred", "real", "err")}}
    return {"por_horizonte": out, "ultimo_1d": ultimo, "recientes_1d": recientes, "semana": semana, "semana_1d": det}



def ajuste_coca(hoy_d):
    """Corrección gradual del pronóstico GloFAS del río Coca según cómo le fue de verdad (análisis interno, no se
    muestra en las páginas). Compara cada pronóstico guardado con el caudal equivalente de Coca Codo (Cenace) 1–3
    días después a la misma hora (±1,5 h) y estima una deriva diaria a = mediana(ln(real/predicho)/k).
    Se acerca a 0 con pocos días (cada día distinto cuenta como un caso), se limita a ±5 %/día y se aplica hasta 7 días."""
    preds = _leer_json(F_COCA_PRED, [])
    obs = [(datetime.fromisoformat(o["ts"]), o["q"]) for o in _leer_json(F_COCA_OBS, []) if o.get("q")]
    if RIO:
        # Con el caudal REAL del río (Celec): pronóstico anclado al caudal real de las 24 h previas y comparado con
        # el caudal real de las 24 h previas al día objetivo. Ya no depende de lo que generó la central (que tiene tope).
        obs = []
        for p in preds:
            t0 = datetime.fromisoformat(p["ts"])
            q0r = rio_prom(RIO, t0)
            if q0r:
                p["q0"] = q0r
                for k in (1, 2, 3):
                    qk = rio_prom(RIO, t0 + timedelta(days=k))
                    if qk:
                        obs.append((t0 + timedelta(days=k), qk))
    desde = hoy_d - timedelta(days=21)
    tasas, dias, pares = [], set(), []
    for p in preds:
        t0 = datetime.fromisoformat(p["ts"])
        if t0.date() < desde or not p.get("q0") or not p.get("serie"):
            continue
        for k in (1, 2, 3):
            if k >= len(p["serie"]):
                continue
            obj = t0 + timedelta(days=k)
            cand = [o for o in obs if abs((o[0] - obj).total_seconds()) <= 5400]
            if not cand:
                continue
            real = min(cand, key=lambda o: abs((o[0] - obj).total_seconds()))[1]
            pred = p["q0"] * p["serie"][k]
            if pred > 0 and real > 0:
                tasas.append(math.log(real / pred) / k); dias.add(t0.date().isoformat())
                pares.append((k, pred, real))
    n = len(dias)
    if n < 3 or not tasas:
        return {"deriva_dia": 0.0, "dias": n, "casos": len(tasas), "nota": "pocos días; sin corrección"}
    tasas.sort(); m = tasas[len(tasas) // 2]
    a = max(-0.05, min(0.05, m * n / (n + 10)))
    err = {}
    for k in (1, 2, 3):
        e = [pr - re for kk, pr, re in pares if kk == k]
        if e:
            err[str(k)] = {"n": len(e), "error_medio": round(sum(abs(x) for x in e) / len(e), 1), "sesgo": round(sum(e) / len(e), 1)}
    return {"deriva_dia": round(a, 4), "deriva_observada": round(m, 4), "dias": n, "casos": len(tasas), "error_glofas": err,
            "nota": f"el Coca real va {m * 100:+.1f} %/día frente a GloFAS; se corrige {a * 100:+.1f} %/día (con {n} días)"}


def ccs_mw_rio(q):
    """MW que Coca Codo puede generar con un caudal real del río Coca."""
    return max(0.0, min(CCS_CAP, CCS_K * (q - CCS_E)))


def coca_rio(ahora, dias_atras=12):
    """Caudal real horario del río Coca (Celec). Guarda una caché en registro/coca_rio.json (hora local → m³/s):
    cada corrida vuelve a leer hoy y ayer y completa los días que falten."""
    cache = _leer_json(F_COCA_RIO, {})
    hoy_d = ahora.date()
    for n in range(dias_atras, -1, -1):
        d = hoy_d - timedelta(days=n)
        if n <= 1 or sum(1 for k in cache if k.startswith(d.isoformat())) < 20:
            try:
                for ts, v in _celec_puntos(MRID_COCA, d):
                    t = datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(EC)
                    if 0 < v < 6000:
                        cache[t.strftime("%Y-%m-%dT%H")] = round(v, 1)
            except Exception as e:
                log(f"Río Coca (Celec) {d}: {e}")
    lim = (hoy_d - timedelta(days=400)).isoformat()
    cache = {k: v for k, v in sorted(cache.items()) if k >= lim}
    os.makedirs("registro", exist_ok=True)
    with open(F_COCA_RIO, "w", encoding="utf-8") as fo:
        json.dump(cache, fo, ensure_ascii=False, separators=(",", ":"))
    return cache


def _horas_rio(cache, fin, horas):
    ini = fin - timedelta(hours=horas)
    out = []
    for k, v in cache.items():
        t = datetime.strptime(k, "%Y-%m-%dT%H").replace(tzinfo=EC)
        if ini < t <= fin:
            out.append(v)
    return out


def rio_prom(cache, fin, horas=24):
    """Caudal real medio del río Coca en las `horas` anteriores a `fin` (None si faltan muchas horas)."""
    v = _horas_rio(cache, fin, horas)
    return sum(v) / len(v) if len(v) >= 0.6 * horas else None


def ccs_prom(cache, fin, horas=24):
    """MW medios que Coca Codo pudo generar con el río de esas horas (hora por hora, respetando el tope)."""
    v = _horas_rio(cache, fin, horas)
    return sum(ccs_mw_rio(x) for x in v) / len(v) if len(v) >= 0.6 * horas else None


F_CCS_REND = os.path.join("registro", "ccs_rendimiento.json")   # Coca Codo: lo que generó (Cenace) frente a lo que su río permitía


def rendimiento_ccs(cache, hoy_d):
    """Rendimiento de Coca Codo: generación real (Cenace, días completos) ÷ lo que permitía el río (fórmula).
    Se guarda cada día (con el río medio, para separar más adelante río normal y crecido). El factor es el promedio
    ponderado (la mitad cada 3 días) de los últimos 21 días, con freno n/(n+10) como el ajuste de GloFAS, entre 0,6 y 1."""
    reg = _leer_json(F_CCS_REND, {})
    serie = _leer_json(SERIE, {})
    for dia, v in (serie.get("plantas") or {}).items():
        h_dia = float(v.get("horas") or 0)
        if dia in reg or h_dia < 22 or not v.get("Coca Codo"):   # Luis 5 nov: el Cenace trae días de 22–23,5 h; antes se exigían 24
            continue
        d0 = datetime.strptime(dia, "%Y-%m-%d").replace(tzinfo=EC)
        q = [cache[k] for k in (f"{d0 + timedelta(hours=i):%Y-%m-%dT%H}" for i in range(24)) if cache.get(k) is not None]
        if len(q) < 18:
            continue
        cap = sum(ccs_mw_rio(x) for x in q) / len(q)
        real = float(v["Coca Codo"]) / min(24.0, h_dia)      # MWh de las horas que hay ÷ esas horas = MW medios
        if cap > 50:
            reg[dia] = {"real_mw": round(real), "rio_mw": round(cap), "rio_m3s": round(sum(q) / len(q), 1),
                        "rendimiento": round(real / cap, 3)}
    limite = (hoy_d - timedelta(days=150)).isoformat()
    reg = {k: v for k, v in sorted(reg.items()) if k >= limite}
    with open(F_CCS_REND, "w", encoding="utf-8") as fo:
        json.dump(reg, fo, ensure_ascii=False, indent=1)
    # los días de paro (rinde menos de la mitad) los maneja paro_ccs(); aquí solo el rendimiento normal
    usa = [(k, v) for k, v in reg.items() if k >= (hoy_d - timedelta(days=21)).isoformat() and v["rendimiento"] >= PARO_UMBRAL]
    if len(usa) < 3:
        return 1.0, {"factor": 1.0, "dias": len(usa), "nota": "pocos días; sin corrección"}
    w = [0.5 ** ((hoy_d - datetime.strptime(k, "%Y-%m-%d").date()).days / 3.0) for k, _ in usa]
    m = sum(wi * math.log(max(0.3, min(1.3, v["rendimiento"]))) for wi, (_, v) in zip(w, usa)) / sum(w)
    n = len(usa)
    f = max(0.6, min(1.0, math.exp(m * n / (n + 10))))
    return f, {"factor": round(f, 3), "observado": round(math.exp(m), 3), "dias": n,
               "nota": f"Coca Codo rindió {math.exp(m) * 100:.0f} % de lo que permitía su río (promedio ponderado de {n} días); "
                       f"se aplica {f * 100:.1f} %"}


F_CCS_TURB = os.path.join("registro", "ccs_turbinado.json")   # caudal turbinado por unidad en Coca Codo (Celec, punto 100039), hora local → m³/s
MRID_CCS_TURB = 100039
CRECIDA_BINS = [0, 500, 700, 1000, 1e9]   # caudal medio diario del río Coca (m³/s)


def ccs_turbinado(ahora, dias_atras=400):
    """Caudal turbinado de Coca Codo (Celec). Con el caudal del río dice cuánto de lo posible generó cada hora,
    también en días pasados (paros por crecidas y sedimentos). Rellena los días que falten en paralelo."""
    from concurrent.futures import ThreadPoolExecutor
    cache = _leer_json(F_CCS_TURB, {})
    hoy_d = ahora.date()
    falta = [hoy_d - timedelta(days=n) for n in range(dias_atras, -1, -1)
             if n <= 1 or sum(1 for k in cache if k.startswith((hoy_d - timedelta(days=n)).isoformat())) < 20]
    def leer(d):
        try:
            return d, _celec_puntos(MRID_CCS_TURB, d)
        except Exception as e:
            return d, None
    with ThreadPoolExecutor(8) as ex:
        for d, pts in ex.map(leer, falta[-120:]):   # como mucho 120 días por corrida
            for ts, v in pts or []:
                t = datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(EC)
                if 0 <= v < 60:
                    cache[t.strftime("%Y-%m-%dT%H")] = round(v, 2)
    lim = (hoy_d - timedelta(days=dias_atras + 5)).isoformat()
    cache = {k: v for k, v in sorted(cache.items()) if k >= lim}
    with open(F_CCS_TURB, "w", encoding="utf-8") as fo:
        json.dump(cache, fo, ensure_ascii=False, separators=(",", ":"))
    return cache


def _turb_esperado(q):
    """Caudal por unidad que Coca Codo turbinaría con ese río (8 unidades, 20 m³/s quedan en el río)."""
    return max(0.0, min((q - 20.0) / 8.0, 27.5))


def riesgo_crecida(rio, turb):
    """Cuánto rinde Coca Codo según el caudal medio diario de su río, aprendido de la historia de Celec:
    rendimiento = lo turbinado ÷ lo que el río permitía, día por día. Devuelve una función q → factor (0,5–1),
    relativa a los días normales (menos de 500 m³/s), con freno n/(n+5), y la tabla."""
    dias = {}
    for k, q in rio.items():
        if k in turb:
            dias.setdefault(k[:10], []).append((q, turb[k]))
    filas = []
    for d, v in dias.items():
        if len(v) < 18: continue
        e = sum(_turb_esperado(q) for q, _ in v)
        if e <= 0: continue
        g = sum(min(t, _turb_esperado(q)) for q, t in v)
        filas.append((sum(q for q, _ in v) / len(v), g / e))
    if len(filas) < 60:
        return None, None
    tabla = []
    for a, b in zip(CRECIDA_BINS, CRECIDA_BINS[1:]):
        r = [x for q, x in filas if a <= q < b]
        tabla.append({"desde": a, "hasta": None if b > 1e8 else b, "dias": len(r),
                      "rendimiento": round(sum(r) / len(r), 3) if r else None, "malos": sum(1 for x in r if x < 0.7)})
    base = tabla[0]["rendimiento"] or 1.0
    for t in tabla:
        n = t["dias"]
        t["factor"] = 1.0 if not n else round(max(0.5, min(1.0, 1 + ((t["rendimiento"] / base) - 1) * n / (n + 5))), 3)
    for a, b in zip(tabla, tabla[1:]):   # a más caudal, nunca mejor rendimiento que con menos
        b["factor"] = min(b["factor"], a["factor"])
    def fac(q):
        for t in tabla:
            if q >= t["desde"] and (t["hasta"] is None or q < t["hasta"]):
                return t["factor"]
        return 1.0
    return fac, {"dias": len(filas), "tabla": tabla}


PARO_UMBRAL = 0.5                      # Coca Codo genera menos de la mitad de lo que permite su río → paro (sedimentos, fallas)
# Vuelta a lo normal día a día (0 = sigue en paro; 1 = recuperada). Historia de Celec (≈400 días, caudal turbinado hora a
# hora): 31 paros, mediana 5 h, 9 de cada 10 duran 11 h o menos y solo 1 pasó de 24 h → al día siguiente casi siempre ya volvió.
PARO_RECUPERA = [0.0, 0.95, 1.0]


def coca_ahora(horas=3, ahora=None):
    """Coca Codo en las últimas horas (Celec, hora a hora): MW reales (caudal turbinado × 8 unidades × 5,25) frente a lo
    que permite el río. Sirve para saber si un paro del día ya terminó."""
    rio = RIO if RIO else _leer_json(F_COCA_RIO, {})
    tur = _leer_json(F_CCS_TURB, {})
    ks = [k for k in sorted(tur) if k in rio][-horas:]
    if len(ks) < 2:
        return None
    if ahora is not None:
        ult = datetime.fromisoformat(ks[-1] + ":00").replace(tzinfo=EC)
        if ahora - ult > timedelta(hours=4):
            return None
    real = sum(float(tur[k]) * 8 * 5.25 for k in ks) / len(ks)
    pos = sum(ccs_mw_rio(float(rio[k])) for k in ks) / len(ks)
    if pos < 200:
        return None
    return {"horas": [ks[0], ks[-1]], "real_mw": round(real), "posible_mw": round(pos), "fraccion": round(real / pos, 3)}


def paro_ccs(serie, posible_mw):
    """Paro de Coca Codo: compara lo que generó hoy (Cenace, energía del día ÷ horas, mínimo 4 h; si no, ayer completo)
    con lo que su río permite. Si genera menos de la mitad, devuelve el factor día a día (hoy la fracción real, luego
    vuelve a 1 en 4 días). Así el modelo ve el hueco que Paute está cubriendo sin cambiar el caudal del río."""
    if not posible_mw or posible_mw < 200:
        return None, None
    dias = sorted((serie.get("plantas") or {}).items())
    base = next(((d, p) for d, p in reversed(dias) if float(p.get("horas") or 0) >= 4 and p.get("Coca Codo") is not None), None)
    if not base:
        return None, None
    real = float(base[1]["Coca Codo"]) / float(base[1]["horas"])
    frac = real / posible_mw
    info = {"dia": base[0], "horas": float(base[1]["horas"]), "real_mw": round(real), "posible_mw": round(posible_mw), "fraccion": round(frac, 3)}
    if frac >= PARO_UMBRAL:
        return None, dict(info, paro=False)
    f0 = max(0.05, frac)
    return [round(f0 + (1 - f0) * r, 3) for r in PARO_RECUPERA], dict(info, paro=True)


F_RIOS_MED = os.path.join("registro", "rios_medidos.json")    # caudal diario medido por Celec: Jubones (Minas San Francisco), Zamora (Delsitanisagua)
F_RIOS_PRED = os.path.join("registro", "rios_predicciones.json")  # pronóstico GloFAS de cada corrida para Pastaza, Zamora y Jubones
# Otras hidroeléctricas que dependen de un río con pronóstico: río → (punto GloFAS, centrales y su potencia instalada en MW)
C0_RIOS = 0.5
RIOS_OTRAS = {"pastaza": ((-1.425, -78.375), {"Agoyán": 156, "San Francisco": 230}),
              "zamora": ((-3.975, -78.925), {"Delsitanisagua": 180}),
              "jubones": ((-3.325, -79.475), {"Minas San Francisco": 275})}


def rios_medidos(ahora, dias=60):
    """Caudal que entra a Minas San Francisco (río Jubones) y a Delsitanisagua (río Zamora), un dato por día (Celec).
    Caché en registro/rios_medidos.json; cada corrida vuelve a leer hoy y ayer y completa lo que falte."""
    from concurrent.futures import ThreadPoolExecutor
    cache = _leer_json(F_RIOS_MED, {"jubones": {}, "zamora": {}})
    hoy_d = ahora.date()
    falta = [hoy_d - timedelta(days=n) for n in range(dias, -1, -1)
             if n <= 1 or (hoy_d - timedelta(days=n)).isoformat() not in cache.get("jubones", {})]
    def leer(d):
        out = {}
        f = f"?fecha={d:%d/%m/%Y}%2000:00:00"
        try:
            for i in _celec_items(f"{CELEC_ORDS}sardomcsr/repDiaNivQIng{f}"):
                if i.get("embalse") == "Minas San Francisco" and i.get("q_ingresado") is not None:
                    out["jubones"] = round(float(i["q_ingresado"]), 1)
            for i in _celec_items(f"{CELEC_ORDS}sardomgen/repDiaNivQIngDel{f}"):
                if i.get("q_ingresado") is not None:
                    out["zamora"] = round(float(i["q_ingresado"]), 1)
        except Exception:
            pass
        return d, out
    with ThreadPoolExecutor(6) as ex:
        for d, out in ex.map(leer, falta):
            for k, v in out.items():
                cache.setdefault(k, {})[d.isoformat()] = v
    lim = (hoy_d - timedelta(days=400)).isoformat()
    cache = {k: {d: v for d, v in sorted(x.items()) if d >= lim} for k, x in cache.items()}
    with open(F_RIOS_MED, "w", encoding="utf-8") as fo:
        json.dump(cache, fo, ensure_ascii=False, separators=(",", ":"))
    return cache


def otras_rios(hoy_d, ts, serie, other_mw, medidos, dias=61):
    """Parte de las 'otras hidroeléctricas' que depende de un río con pronóstico. Para cada central: MW de ayer
    (Cenace, día completo) × cambio que pronostica GloFAS en su río (corregido según lo que de verdad subió o bajó
    en días anteriores, como en el Paute), con tope en su potencia instalada. Devuelve la fracción de 'otras' que
    representan y su serie relativa (1 = como ayer), día a día."""
    pl = next((p for d, p in sorted((serie.get("plantas") or {}).items(), reverse=True)
               if float(p.get("horas") or 0) >= 20), None)
    if not pl or not other_mw:
        return None, None
    lat = ",".join(str(v[0][0]) for v in RIOS_OTRAS.values()); lon = ",".join(str(v[0][1]) for v in RIOS_OTRAS.values())
    f = _json_url(f"https://flood-api.open-meteo.com/v1/flood?latitude={lat}&longitude={lon}"
                  f"&daily=river_discharge&past_days=1&forecast_days={dias}")
    preds = _leer_json(F_RIOS_PRED, {})
    total0 = 0.0; mw_t = [0.0] * dias; info = {}
    for (rio, (_, plantas)), x in zip(RIOS_OTRAS.items(), f):
        v = [q for q in x["daily"]["river_discharge"]][1:1 + dias]
        if not v or not v[0]:
            continue
        rel = [min(3.0, max(0.3, (q or v[0]) / v[0])) for q in v]
        # Aprendizaje: de cada subida o bajada que prometía GloFAS, cuánto pasó de verdad (caudal medido por Celec)
        c, casos = C0_RIOS, 0   # mientras no haya aprendizaje, prudente: en el Paute llegó ~40 % de lo que prometía
        med = medidos.get(rio) or {}
        if med:
            num = den = 0.0
            for p in preds.get(rio, []):
                t0 = date_from(p["ts"][:10]); q0 = med.get(t0.isoformat())
                if not q0: continue
                for k in range(1, min(8, len(p["rel"]))):
                    d = (t0 + timedelta(days=k)).isoformat()
                    if d >= hoy_d.isoformat() or d not in med: continue
                    w = 0.5 ** ((hoy_d - t0).days / 3.0)
                    num += w * (med[d] / q0 - 1) * (p["rel"][k] - 1); den += w * (p["rel"][k] - 1) ** 2; casos += 1
            if casos >= 10 and den > 0:
                n = len({p["ts"][:10] for p in preds.get(rio, [])})
                c = C0_RIOS + (max(0.0, min(1.2, num / den)) - C0_RIOS) * n / (n + 10)
        preds.setdefault(rio, [])
        preds[rio] = [p for p in preds[rio] if p["ts"][:10] != hoy_d.isoformat()] + [{"ts": ts, "rel": [round(r, 4) for r in rel[:15]]}]
        preds[rio] = [p for p in preds[rio] if date_from(p["ts"][:10]) >= hoy_d - timedelta(days=45)]
        for j in range(dias):
            w = 1.0 if j <= 10 else max(0.3, 1 - (j - 10) / 20)        # después de 10 días se atenúa, como en el Coca
            r = 1 + (rel[j] - 1) * c * w
            for nom, cap in plantas.items():
                mw0 = float(pl.get(nom) or 0) / float(pl["horas"])
                mw_t[j] += min(cap, mw0 * r)
        mw0r = sum(float(pl.get(nom) or 0) / float(pl["horas"]) for nom in plantas)
        total0 += mw0r
        info[rio] = {"mw_ayer": round(mw0r), "rel_7d": round(rel[min(7, dias - 1)], 3), "aprendizaje": round(c, 3), "casos": casos}
    with open(F_RIOS_PRED, "w", encoding="utf-8") as fo:
        json.dump(preds, fo, ensure_ascii=False, separators=(",", ":"))
    if total0 < 50:
        return None, None
    frac = max(0.0, min(0.9, total0 / other_mw))
    return {"frac": round(frac, 3), "serie": [round(m / total0, 4) for m in mw_t]}, dict(info, mw_total=round(total0), other=round(other_mw))


F_OTRAS_SOMBRA = os.path.join("registro", "otras_sombra.json")   # prueba en sombra: otras hidro con su propio río vs. siguiendo al Coca


def otras_sombra(hoy_d, ts, P, ctx, otr, serie):
    """Guarda en cada corrida los MW de 'otras hidroeléctricas' que esperan las dos formas para los días 1–7
    (la nueva: cada central con río propio sigue a su río; la anterior: todas siguen al río Coca) y los compara con lo
    que de verdad generaron (Cenace, días completos). No cambia el número grande: solo mide cuál acierta más."""
    reg = _leer_json(F_OTRAS_SOMBRA, {"pred": [], "real": {}})
    # lo real de cada día completo: toda la hidráulica − Coca Codo − complejo Paute
    pts = serie.get("puntos") or {}
    for d, pl in (serie.get("plantas") or {}).items():
        if float(pl.get("horas") or 0) < 24 or d in reg["real"]: continue
        hs = [v["h"] for k, v in pts.items() if k.startswith(d) and v.get("h") is not None]
        if len(hs) < 40: continue
        cp = sum(float(pl.get(c) or 0) for c in ("Coca Codo", "Paute", "Sopladora", "Mazar")) / 24.0
        reg["real"][d] = round(sum(hs) / len(hs) - cp)
    def rf(t):
        qc = perfil_py(P["wCoca"], t, P["qCoca"], 280, ctx.get("serieCoca"))
        return min(1.35, max(0.8, qc / P["qCoca"]))
    se = otr["serie"] if otr else None
    vieja = [round(P["other"] * rf(k)) for k in range(8)]
    nueva = [round(P["other"] * ((1 - otr["frac"]) * rf(k) + otr["frac"] * se[min(k, len(se) - 1)])) for k in range(8)] if otr else vieja
    reg["pred"] = [x for x in reg["pred"] if x["ts"][:13] != ts[:13]] + [{"ts": ts, "nueva": nueva, "vieja": vieja}]
    lim = (hoy_d - timedelta(days=40)).isoformat()
    reg["pred"] = [x for x in reg["pred"] if x["ts"][:10] >= lim]
    reg["real"] = {d: v for d, v in reg["real"].items() if d >= lim}
    # error medio por forma (días 1–7)
    err = {"nueva": [], "vieja": []}
    for x in reg["pred"]:
        d0 = date_from(x["ts"][:10])
        for k in range(1, 8):
            d = (d0 + timedelta(days=k)).isoformat()
            if d in reg["real"]:
                for m in err: err[m].append(abs(x[m][k] - reg["real"][d]))
    res = {m: (round(sum(v) / len(v)) if v else None) for m, v in err.items()}
    res["casos"] = len(err["nueva"])
    reg["resumen"] = res
    with open(F_OTRAS_SOMBRA, "w", encoding="utf-8") as fo:
        json.dump(reg, fo, ensure_ascii=False, separators=(",", ":"))
    return res


F_PAUTE_PRED = os.path.join("registro", "paute_predicciones.json")   # pronósticos de caudal de Mazar de cada corrida
F_CELEC_DIARIO = os.path.join("historial", "celec_diario.json")


def ajuste_paute(hoy_d, dias_atras=21):
    """Corrige la SUBIDA de caudal que promete la lluvia pronosticada en el Paute según cuánto de esa subida llegó de
    verdad (caudal diario de entrada a Mazar, Celec Sur). Para cada pronóstico guardado y cada día 1..7:
    subida prometida = q0·serie[k] − q0, subida real = q_real(día) − q0. Factor c = Σw·real / Σw·prometida
    (w: la mitad cada 3 días de antigüedad), entre 0 y 1,2, con freno n/(n+10) según los días distintos con datos.
    Solo se aplica a las subidas (serie > 1): de cada m³/s extra que prometía la lluvia se cuenta c."""
    preds = _leer_json(F_PAUTE_PRED, [])
    obs = {k: v.get("q") for k, v in _leer_json(F_CELEC_DIARIO, {}).items() if v.get("q") is not None}
    desde = hoy_d - timedelta(days=dias_atras)
    num = den = 0.0; dias = set(); casos = 0
    for p in preds:
        t0 = datetime.fromisoformat(p["ts"])
        if t0.date() < desde or not p.get("q0") or not p.get("serie"):
            continue
        edad = (hoy_d - t0.date()).days
        w = 0.5 ** (edad / 3.0)
        for k in range(1, min(8, len(p["serie"]))):
            d = (t0 + timedelta(days=k)).date()
            if d >= hoy_d or d.isoformat() not in obs:
                continue
            prom = p["q0"] * p["serie"][k] - p["q0"]
            if prom > 2:
                num += w * (obs[d.isoformat()] - p["q0"]); den += w * prom; casos += 1; dias.add(t0.date())
    n = len(dias)
    if n < 3 or den <= 0:
        return 1.0, {"factor": 1.0, "dias": n, "casos": casos, "nota": "pocos días; sin corrección"}
    c_obs = max(0.0, min(1.2, num / den))
    c = 1 + (c_obs - 1) * n / (n + 10)
    return c, {"factor": round(c, 3), "observado": round(num / den, 3), "dias": n, "casos": casos,
               "nota": f"de cada m³/s extra que prometía la lluvia en el Paute llegó {max(0, num / den) * 100:.0f} % "
                       f"(últimos {n} días, lo reciente pesa más); se aplica {c * 100:.0f} %"}


def guardar_paute(ts, q0, serie):
    try:
        lim = (datetime.fromisoformat(ts) - timedelta(days=45)).isoformat()
        pr = [p for p in _leer_json(F_PAUTE_PRED, []) if p["ts"] >= lim and p["ts"] != ts]
        pr.append({"ts": ts, "q0": q0, "serie": [round(x, 4) for x in serie[:15]]})
        with open(F_PAUTE_PRED, "w", encoding="utf-8") as fo:
            json.dump(sorted(pr, key=lambda p: p["ts"]), fo, ensure_ascii=False, separators=(",", ":"))
    except Exception as e:
        log(f"Registro del caudal del Paute: {e}")


def coca_base(cache, fin):
    """Caudal esperado del río Coca para los días 1..10 y, en la posición 11, el nivel normal al que vuelve (sin pronóstico de lluvia)."""
    ult = _horas_rio(cache, fin, 2)
    v24, v72, v7d = _horas_rio(cache, fin, 24), _horas_rio(cache, fin, 72), _horas_rio(cache, fin, 168)
    if not ult or len(v72) < 40 or len(v7d) < 100:
        return None, None
    ahora_q, q72 = sum(ult) / len(ult), sum(v72) / len(v72)
    s7 = sorted(v7d); n7 = len(s7)
    m7 = s7[n7 // 2] if n7 % 2 else (s7[n7 // 2 - 1] + s7[n7 // 2]) / 2
    prev = sorted(v24[:-1]) or [ahora_q]
    med = prev[len(prev) // 2]
    crecida = ahora_q >= 2.5 * med and med < 300          # solo informativo
    return [w * ahora_q + (1 - w) * m7 for w in W_RIO] + [m7], {"ahora": round(ahora_q, 1), "q72": round(q72, 1),
                                                                  "mediana7": round(m7, 1), "crecida": crecida}


def guardar_coca(ts, q0, serie_bruta):
    try:
        os.makedirs("registro", exist_ok=True)
        lim = (datetime.fromisoformat(ts) - timedelta(days=45)).isoformat()
        pr = [p for p in _leer_json(F_COCA_PRED, []) if p["ts"] >= lim and p["ts"] != ts]
        pr.append({"ts": ts, "q0": q0, "serie": [round(x, 4) for x in serie_bruta[:15]]})
        ob = [o for o in _leer_json(F_COCA_OBS, []) if o["ts"] >= lim and o["ts"] != ts]
        ob.append({"ts": ts, "q": q0})
        with open(F_COCA_PRED, "w", encoding="utf-8") as fo:
            json.dump(sorted(pr, key=lambda p: p["ts"]), fo, ensure_ascii=False, indent=0)
        with open(F_COCA_OBS, "w", encoding="utf-8") as fo:
            json.dump(sorted(ob, key=lambda o: o["ts"]), fo, ensure_ascii=False, indent=0)
    except Exception as e:
        log(f"Registro del río Coca: {e}")


def bloque_modelo(datos, hoy, ahora, fis, notas, fuentes):
    if not os.path.exists(F_PARAM):
        log("Modelo: falta parametros_modelo.json; se usa el modelo simple")
        return
    par = json.load(open(F_PARAM, encoding="utf-8"))
    hoy_d = datetime.fromisoformat(datos["fecha"]).date()
    manual = datos.get("manual", {})
    previo = datos.get("modelo") or {}
    mod = {k: par[k] for k in ("curva_mazar", "eficiencia_mazar", "k_molino_sopladora", "beta_cuenca_intermedia",
                               "amaluza", "rango_cuantiles", "retrospectiva", "calibrado", "historial")}
    mod["diaSemana0"] = (hoy_d.weekday() + 1) % 7          # JavaScript: 0 = domingo
    # Con caudal bajo (como en las sequías de 2023 y 2024) el rango sale solo de esas fechas
    if hoy.get("qMazar", 99) < 35 and par.get("rango_cuantiles_caudal_bajo"):
        mod["rango_cuantiles"] = par["rango_cuantiles_caudal_bajo"]
        mod["ratios_percentiles"] = par.get("ratios_percentiles_caudal_bajo")
        mod["retrospectiva"] = par.get("retrospectiva_caudal_bajo")
        mod["rango_base"] = "caudal bajo"
    else:
        mod["rango_base"] = "todas las fechas de estiaje"
        mod["ratios_percentiles"] = par.get("ratios_percentiles")
    # Amaluza: cota de ahora y cuánto se le ha sacado por día en la última semana
    try:
        pts = _celec_puntos(24019, ahora.date()) or _celec_puntos(24019, ahora.date() - timedelta(days=1))
        am_hoy = pts[-1][1]
        H = json.load(open(F_HIST, encoding="utf-8"))
        hace7 = (ahora.date() - timedelta(days=7)).isoformat()
        am_7 = H[hace7]["am"] if hace7 in H else am_hoy
        ritmo = max(0.0, (_vol_amaluza(am_7, par["amaluza"]) - _vol_amaluza(am_hoy, par["amaluza"])) / 7)
        mod["amaluzaCota"] = round(am_hoy, 2); mod["amaluzaRitmo"] = round(ritmo, 3)
        mod["amaluzaVolumen"] = round(_vol_amaluza(am_hoy, par["amaluza"]), 2)
    except Exception as e:
        log(f"Amaluza: {e}")
        if previo.get("amaluzaCota") and previo.get("amaluzaCota") != 1980.0:
            mod["amaluzaCota"] = previo["amaluzaCota"]; mod["amaluzaRitmo"] = previo.get("amaluzaRitmo", 0.0)
            mod["amaluzaVolumen"] = previo.get("amaluzaVolumen")
            log("Se conserva la última lectura buena de Amaluza")
        else:
            # Sin lectura buena previa: última cota de Amaluza del historial diario (nunca un valor inventado)
            try:
                H = json.load(open(F_HIST, encoding="utf-8"))
                ult = [H[k]["am"] for k in sorted(H) if H[k].get("am")][-1]
                mod["amaluzaCota"] = round(ult, 2); mod["amaluzaRitmo"] = float(previo.get("amaluzaRitmo") or 0.0)
                mod["amaluzaVolumen"] = round(_vol_amaluza(ult, par["amaluza"]), 2)
                log("Amaluza: se usa la última cota del historial diario")
            except Exception:
                mod["amaluzaCota"] = 1980.0; mod["amaluzaRitmo"] = 0.0; mod["amaluzaVolumen"] = None
    # Día de la semana (MW sobre o bajo el promedio). Luis, 1 nov: se usa el patrón de la DEMANDA nacional del Cenace (días
    # sin cortes ni feriados): el de Paute escalado subestimaba los fines de semana (domingo −117 frente a ≈ −350 real;
    # sábado −25 frente a ≈ −150). Si no hay datos suficientes, se vuelve al patrón de Paute.
    pat = patron_demanda(manual)
    fuente = "demanda nacional (Cenace, días sin cortes ni feriados) × parte de Paute"
    if not pat:
        g = _leer_json(os.path.join("registro", "patron_demanda.json"), {}) or {}
        if isinstance(g.get("patron"), list) and len(g["patron"]) == 7:
            pat, fuente = g["patron"], f"último patrón válido de la demanda ({g.get('fecha')})"
    if pat:
        pd = _leer_json(os.path.join("registro", "patron_demanda.json"), {}) or {}
        mod["deltaDia"] = pat
        mod["deltaDia_fuente"] = fuente
        log(f"Día de la semana ({fuente}; parte de Paute {pd.get('parte_paute')}, {pd.get('dias_regresion')} días): "
            + ", ".join(f"{n} {v:+.0f}" for n, v in zip("DLMXJVS", pat)))
    else:
        p7 = (fis or {}).get("paute_prom_mw") or 900
        f = par["factor_dia_semana_lun_dom"]
        js = [f[6]] + f[:6]
        mod["deltaDia"] = [round((x - 1) * p7, 1) for x in js]
        mod["deltaDia_fuente"] = "Paute (respaldo)"
    cd = manual.get("cut_dias")
    mod["cutDias"] = cd if (isinstance(cd, list) and len(cd) == 7) else None
    # Cortes ya anunciados o de emergencia por fecha (manual.cortes_plan, y cortes_registro para hoy):
    # mandan sobre el patrón semanal en esos días.
    plan_m = manual.get("cortes_plan") or {}
    reg_m = manual.get("cortes_registro") or {}
    try:
        auto = noticias_auto(hoy_d)
    except Exception as e:
        log(f"Vigía de noticias: error ({str(e)[:100]}); se sigue sin noticias automáticas"); auto = {"cortes_plan": {}, "feriados": {}}
    veto = manual.get("bloqueo_auto") if isinstance(manual.get("bloqueo_auto"), dict) else {}
    usadas = {}
    cplan = []
    for k in range(61):
        fk = (hoy_d + timedelta(days=k)).isoformat()
        v = plan_m.get(fk) if isinstance(plan_m, dict) else None
        if v is None and isinstance(reg_m, dict):
            v = reg_m.get(fk)
        if v is None and fk in auto["cortes_plan"] and fk not in veto:   # lo manual siempre gana
            v = auto["cortes_plan"][fk]; usadas[fk] = f"corte {v:.0f} MW"
        cplan.append(float(clamp(v, 0, 1500)) if isinstance(v, (int, float)) and not isinstance(v, bool) else None)
    mod["cutPlan"] = cplan if any(x is not None for x in cplan) else None
    # Feriados nacionales (manual.feriados {"AAAA-MM-DD": nombre}): Paute se comporta como un domingo. Historial de Celec
    # Sur 2010–2026 (178 feriados en días laborables): Paute baja ~175 MW, igual que el domingo vecino (~190 MW).
    fer_m = dict(manual.get("feriados") or {}) if isinstance(manual.get("feriados"), dict) else {}
    for fk, nom in auto["feriados"].items():
        if fk not in fer_m and fk not in veto:
            fer_m[fk] = nom; usadas[fk] = (usadas.get(fk, "") + f" feriado ({nom})").strip()
    mod["noticias_auto"] = {"usadas": usadas, "actualizado": auto.get("actualizado")} if usadas else None
    if usadas: log("Vigía de noticias (automático): " + ", ".join(f"{d} {x}" for d, x in sorted(usadas.items())))
    fer = [(hoy_d + timedelta(days=k)).isoformat() in fer_m for k in range(61)]
    mod["feriados"] = fer if any(fer) else None
    mod["feriados_txt"] = [{"fecha": (hoy_d + timedelta(days=k)).isoformat(), "nombre": fer_m[(hoy_d + timedelta(days=k)).isoformat()]}
                           for k in range(61) if fer[k]] or None
    if mod["feriados"]:
        log("Feriados (Paute como domingo): " + ", ".join(f"{x['fecha']} {x['nombre']}" for x in mod["feriados_txt"]))
    if mod["cutPlan"]:
        log("Cortes por fecha: " + ", ".join(f"{(hoy_d + timedelta(days=k)).isoformat()} {x:.0f} MW"
                                             for k, x in enumerate(cplan) if x is not None))
    # Pronóstico de caudales
    serieM = serieC = None
    try:
        serieM, mm7 = serie_caudal_paute(par, hoy["qMazar"], hoy_d)
        guardar_paute(datetime.fromisoformat(datos["fecha"]).isoformat(), hoy["qMazar"], serieM)
        try:
            c_p, info_p = ajuste_paute(hoy_d)
            mod["serieMazarBruta"] = [round(x, 4) for x in serieM]
            serieM = [round(1 + (x - 1) * c_p, 4) if x > 1 else x for x in serieM]
            mod["ajuste_paute"] = info_p
            log(f"Autoajuste caudal del Paute: {info_p['nota']}")
        except Exception as e:
            log(f"Autoajuste caudal del Paute: {e}")
        mod["serieMazar"] = serieM
        try:
            mod["serieMazarSeca"], _ = serie_caudal_paute(par, hoy["qMazar"], hoy_d, semana_seca=True)
        except Exception as e:
            log(f"Escenario semana seca: {e}")
        fuentes["pronostico_caudal"] = {"ok": True}
        log(f"Caudal Mazar previsto: {hoy['qMazar']} → {hoy['qMazar']*serieM[7]:.0f} m³/s en 7 días, "
            f"{hoy['qMazar']*serieM[30]:.0f} en 30 (lluvia prevista 7 días {mm7:.0f} mm)")
    except Exception as e:
        fuentes["pronostico_caudal"] = {"ok": False, "error": str(e)[:200]}
        log(f"Pronóstico de caudal del Paute falló: {e}")
        dias_previo = (hoy_d - date_from(previo.get("serie_fecha"))).days if previo.get("serie_fecha") else 99
        if previo.get("serieMazar") and dias_previo <= 2:
            s = previo["serieMazar"][dias_previo:]
            base = s[0]
            serieM = [round(x / base, 4) for x in s] + [round(s[-1] / base, 4)] * dias_previo
            mod["serieMazar"] = serieM
            log(f"Se conserva el pronóstico de caudal anterior ({previo.get('serie_fecha')})")
    serieC_bruta = None
    q_coca_dia = None   # caudal del río Coca previsto día a día (m³/s)
    try:
        serieC = serie_caudal_coca()
        serieC_bruta = list(serieC)
        log(f"Río Coca (GloFAS): ×{serieC[7]:.2f} en 7 días, ×{serieC[30]:.2f} en 30")
    except Exception as e:
        log(f"GloFAS Coca falló: {e}")
        serieC = None
        prev_b = previo.get("serieCocaBruta") or previo.get("serieCoca")
        if prev_b:
            serieC = list(prev_b); serieC_bruta = list(prev_b)
            log("Se conserva el pronóstico anterior del río Coca")
    if serieC_bruta:
        # Autoajuste interno del río Coca según los aciertos de GloFAS (no se muestra en las páginas)
        try:
            ac = ajuste_coca(hoy_d)
            a = ac["deriva_dia"]
            serieC = [x * math.exp(a * min(k, 7)) for k, x in enumerate(serieC_bruta)]
            mod["ajuste_coca"] = ac
            log(f"Autoajuste río Coca: {ac['nota']}")
        except Exception as e:
            log(f"Autoajuste río Coca: {e}")
            serieC = list(serieC_bruta)
        mod["serieCoca"] = [round(x, 4) for x in serieC]
        mod["serieCocaBruta"] = [round(x, 4) for x in serieC_bruta]
        # Con el caudal real: el pronóstico es del RÍO; lo que importa al sistema es lo que Coca Codo puede generar con
        # ese río (tope de 1.200 MW). Se convierte día a día y se expresa relativo a lo de las últimas 24 h.
        try:
            if RIO:
                ahora_l = datetime.fromisoformat(datos["fecha"])
                q24 = rio_prom(RIO, ahora_l); g24 = ccs_prom(RIO, ahora_l)
                base, info = coca_base(RIO, ahora_l)
                if q24 and g24 and g24 > 50 and base:
                    serieC_rio = list(serieC)
                    # día d: nivel esperado por la historia del río (base) × cambio que pronostica GloFAS (lluvia)
                    qd = [base[min(d, len(base)) - 1] if d >= 1 else q24 for d in range(len(serieC_rio))]
                    qd = [(base[-1] if d > len(base) else qd[d]) for d in range(len(serieC_rio))]
                    serieC = [1.0] + [round(ccs_mw_rio(qd[d] * serieC_rio[d]) / g24, 4) for d in range(1, len(serieC_rio))]
                    q_coca_dia = [qd[d] * serieC_rio[d] for d in range(len(serieC_rio))]
                    mod_q_coca = [round(x, 1) for x in q_coca_dia[:31]]   # Luis 23 nov: la gráfica del Coca muestra esto mismo
                    mod["serieCoca"] = serieC
                    mod["serieCocaRio"] = [round(x, 4) for x in serieC_rio]
                    mod["coca_rio"] = {"q24": round(q24, 1), "mw24": round(g24), "k": CCS_K, "e": CCS_E, "tope": CCS_CAP, **info,
                                       "mw_1d": round(ccs_mw_rio(qd[1] * serieC_rio[1])), "mw_3d": round(ccs_mw_rio(qd[3] * serieC_rio[3])),
                                       "mw_7d": round(ccs_mw_rio(qd[7] * serieC_rio[7])), "q_dias": mod_q_coca}
                    log(f"Río Coca real: ahora {info['ahora']:.0f} m³/s, 72 h {info['q72']:.0f}, nivel normal (mediana 7 días) {info['mediana7']:.0f}" + (" (crecida súbita)" if info["crecida"] else "")
                        + f" → Coca Codo {g24:.0f} MW (24 h); día 1 {mod['coca_rio']['mw_1d']} MW, día 3 {mod['coca_rio']['mw_3d']} MW, "
                          f"día 7 {mod['coca_rio']['mw_7d']} MW")
        except Exception as e:
            log(f"Conversión río → generación de Coca Codo: {e}")
        guardar_coca(ahora.isoformat(timespec="minutes"), hoy.get("qCoca"), serieC_bruta)
    mod["serie_fecha"] = hoy_d.isoformat() if serieM is not None and fuentes.get("pronostico_caudal", {}).get("ok") else previo.get("serie_fecha")
    # Escenario automático = pronóstico calibrado (salvo que Claude haya fijado otro)
    hoy_txt = ahora.date().isoformat()
    if serieM and not manual_activo(manual, "wPaute", hoy_txt):
        hoy["wPaute"] = "auto"
    if serieC and not manual_activo(manual, "wCoca", hoy_txt):
        hoy["wCoca"] = "auto"
    datos["modelo"] = mod

    # Predicción del día con el mismo cálculo de la página
    P = {"qMazar": hoy["qMazar"], "qCoca": hoy["qCoca"], "wPaute": hoy["wPaute"], "wCoca": hoy["wCoca"],
         "demanda": hoy["dBase"] + 50 * (hoy["tCosta"] - 32), "cut": hoy["cut"], "imp": hoy["imp"],
         "therm": hoy["therm"], "other": hoy["other"]}
    ctx = {"cota": datos["cota"], "diaSemana0": mod["diaSemana0"], "amaluzaCota": mod["amaluzaCota"],
           "amaluzaRitmo": mod["amaluzaRitmo"], "deltaDia": mod["deltaDia"], "cutDias": mod["cutDias"],
           "cutPlan": mod.get("cutPlan"), "feriados": mod.get("feriados"), "serieMazar": serieM, "serieCoca": serieC}
    # Paro de Coca Codo (sedimentos/fallas): lo que de verdad genera frente a lo que permite su río
    mod.pop("ccsFactor", None)
    try:
        fac, info_paro = paro_ccs(_leer_json(SERIE, {}), min(5 * hoy["qCoca"], 1200))
        # ¿El paro ya terminó? Si en las últimas horas Coca Codo volvió a generar lo que permite su río, el paro de hoy
        # no se proyecta a mañana (antes se suponía una recuperación en 4 días y el pronóstico salía pesimista).
        if fac:
            ah = coca_ahora(3, ahora)
            if ah and ah["fraccion"] >= 0.6:
                log(f"Coca Codo ya se recuperó: {ah['real_mw']} MW de {ah['posible_mw']} posibles en {ah['horas'][0][11:]}–{ah['horas'][1][11:]} h; el paro de hoy no se proyecta")
                info_paro = dict(info_paro, paro=False, recuperado=ah)
                fac = None
            elif ah:
                info_paro = dict(info_paro, ahora=ah)
        mod["ccs_paro"] = info_paro
        if fac:
            # ¿Cuánto del hueco cubre de verdad Paute? (el resto lo cubren térmicas, otras hidroeléctricas o menos demanda)
            # Se mide con la generación real del complejo Paute de hoy frente a la que el modelo daría sin paro.
            try:
                d0, _ = simular_py(P, dict(ctx, ccsFactor=None), par, horizonte=1)
                p_sin = d0[0]["paute"]
                pl = (_leer_json(SERIE, {}).get("plantas") or {}).get(info_paro["dia"]) or {}
                p_real = sum(float(pl.get(c) or 0) for c in ("Paute", "Sopladora", "Mazar")) / max(1.0, float(pl.get("horas") or 0))
                hueco = info_paro["posible_mw"] - info_paro["real_mw"]
                cub = max(0.3, min(1.0, (p_real - p_sin) / hueco)) if hueco > 50 and p_real > 0 else 1.0
            except Exception as e:
                cub, p_sin, p_real = 1.0, None, None
                log(f"Paro de Coca Codo: no se pudo medir cuánto cubre Paute ({e})")
            fac = [round(1 - cub * (1 - x), 3) for x in fac]
            info_paro.update({"paute_real_mw": round(p_real) if p_real else None, "paute_sin_paro_mw": round(p_sin) if p_sin else None,
                              "cubre_paute": round(cub, 2), "factor": fac})
            log(f"Paute real hoy {info_paro['paute_real_mw']} MW frente a {info_paro['paute_sin_paro_mw']} sin paro: cubre el {cub * 100:.0f} % del hueco")
            mod["ccsFactor"] = fac; ctx["ccsFactor"] = fac
            log(f"Coca Codo en PARO: genera {info_paro['real_mw']} MW de {info_paro['posible_mw']} que permite el río "
                f"({info_paro['fraccion'] * 100:.0f} %, {info_paro['dia']}); el modelo lo usa hoy y supone que mañana ya volvió (paros: mediana 5 h): {fac}")
            notas["coca"] = (notas.get("coca") or "") + (f" ⚠️ Coca Codo está generando solo {info_paro['real_mw']} MW de ~{info_paro['posible_mw']} posibles "
                             f"(probable paro por sedimentos): Paute cubre ~{info_paro.get('cubre_paute', 1) * 100:.0f} % del hueco. El modelo lo incluye hoy y supone que mañana ya volvió (9 de cada 10 paros duran menos de 12 h).")
        elif info_paro:
            log(f"Coca Codo normal: {info_paro['real_mw']} MW de {info_paro['posible_mw']} posibles ({info_paro['fraccion'] * 100:.0f} %)")
    except Exception as e:
        log(f"Paro de Coca Codo: {e}")
    # Riesgo de paro por crecida: en días con el río Coca muy crecido, Coca Codo suele cerrar la toma por sedimentos.
    # Lo aprendido de la historia de Celec se aplica al caudal previsto de cada día (se multiplica con el paro de hoy).
    try:
        if RIO and TURB and q_coca_dia:
            f_cr, info_cr = riesgo_crecida(RIO, TURB)
            if f_cr:
                cr = [f_cr(q) for q in q_coca_dia]
                info_cr["previsto"] = [{"dia": (hoy_d + timedelta(days=d)).isoformat(), "q": round(q_coca_dia[d]), "factor": cr[d]}
                                       for d in range(len(cr)) if cr[d] < 0.995][:10]
                mod["ccs_crecida"] = info_cr
                if info_cr["previsto"]:
                    base_f = mod.get("ccsFactor") or [1.0]
                    fac2 = [round((base_f[min(d, len(base_f) - 1)]) * (cr[d] if d >= 1 else 1.0), 3) for d in range(len(cr))]
                    mod["ccsFactor"] = fac2; ctx["ccsFactor"] = fac2
                    pr = info_cr["previsto"]
                    txt = ", ".join(f"{x['dia'][8:10]}/{x['dia'][5:7]} ~{x['q']} m³/s ({x['factor'] * 100:.0f} %)" for x in pr[:4])
                    log(f"Riesgo de paro por crecida del Coca: {txt}")
                    notas["coca"] = (notas.get("coca") or "") + (f" 🌊 Crecida prevista del río Coca ({txt}): con ríos así Coca Codo "
                                     f"suele perder generación por sedimentos; el modelo la descuenta.")
                else:
                    log("Riesgo de paro por crecida del Coca: ningún día previsto sobre 500 m³/s")
    except Exception as e:
        log(f"Riesgo de paro por crecida: {e}")
    # Otras hidroeléctricas con río propio (Pastaza, Zamora, Jubones): siguen el pronóstico de su río
    mod.pop("otrasRios", None)
    try:
        med = rios_medidos(ahora)
        otr, info_otr = otras_rios(hoy_d, ahora.isoformat(timespec="minutes"), _leer_json(SERIE, {}), hoy.get("other"), med)
        if otr:
            mod["otrasRios"] = otr; mod["otras_rios_info"] = info_otr; ctx["otrasRios"] = otr
            log(f"Otras hidro con río propio: {info_otr['mw_total']} MW de {info_otr['other']} ({otr['frac'] * 100:.0f} %); "
                f"en 7 días ×{otr['serie'][7]:.2f} · " + ", ".join(f"{k} ×{v['rel_7d']:.2f} (aprende {v['aprendizaje']}, {v['casos']} casos)"
                                                         for k, v in info_otr.items() if isinstance(v, dict)))
    except Exception as e:
        log(f"Otras hidro con río propio: {e}")
    try:
        r_s = otras_sombra(hoy_d, ahora.isoformat(timespec="minutes"), P, ctx, mod.get("otrasRios"), _leer_json(SERIE, {}))
        mod["otras_sombra"] = r_s
        log(f"Otras hidro en sombra: error medio a 1–7 días · con su propio río {r_s['nueva']} MW, siguiendo al Coca {r_s['vieja']} MW ({r_s['casos']} casos)")
    except Exception as e:
        log(f"Otras hidro en sombra: {e}")
    aj = autoajuste(_leer_json(F_VER, []), hoy_d)
    mod["ajuste"] = aj["factor"]; mod["ajuste_info"] = aj
    ctx["ajuste"] = aj["factor"]
    log(f"Autoajuste por aciertos: {aj['nota']}")
    # Laboratorio en sombra: si algún candidato ya pasó a titular (laboratorio/titular.json), se aplica aquí
    P_base, ctx_base = json.loads(json.dumps(P)), json.loads(json.dumps(ctx))
    _prom = []
    try:
        import laboratorio as LAB
        mod["_ts"] = datetime.fromisoformat(datos["fecha"]).isoformat(timespec="minutes")   # candidatos que usan la hora (revisor)
        try:
            P, ctx, _prom = LAB.aplicar_titular(P, ctx, mod, log)
        finally:
            mod.pop("_ts", None)
        # Luis 7 dic (demanda_real_mem titular): la página arma la demanda como dBase + 50·(tCosta − 32), con dBase en
        # pasos de 10 MW (control de la página); se publica ese dBase y el robot usa exactamente lo mismo
        if any(c in LAB.MEMORIA_FACTOR for c in (_prom or [])):   # demanda_real* aplicado en esta corrida
            hoy["dBase"] = int(clamp(round((float(P["demanda"]) - 50 * (hoy["tCosta"] - 32)) / 10) * 10, 3500, 5200))
            P["demanda"] = hoy["dBase"] + 50 * (hoy["tCosta"] - 32)
            datos.setdefault("notas", {})["demanda"] = (
                f"Demanda real medida por Cenace en las últimas 72 h, sumando los cortes y quitando el efecto de cada día "
                f"de la semana: {hoy['dBase']} MW. El calor previsto en Guayaquil (máxima de cada día) se suma día por día.")
    except Exception as e:
        LAB = None
        log(f"Laboratorio (titular): {e}")
    if not ctx.get("demandaExtra"):
        mod.pop("demandaExtra", None)   # sin titular que la use (o no se aplicó en esta corrida): la página no la lee
    diarios, cruce = simular_py(P, ctx, par)
    try:   # SOMBRA (Luis 18 dic): empalme del río Coca suavizado; solo se registra, la página aún no lo usa
        sc = ctx.get("serieCoca"); ss = suavizar_empalme(sc)
        if sc and ss != sc:
            zs0 = zona_critica_py(diarios, cruce, datos["cota"])
            d_s, c_s = simular_py(P, dict(ctx, serieCoca=ss), par); zs1 = zona_critica_py(d_s, c_s, datos["cota"])
            jj = next((k for k in range(len(sc)) if ss[k] != sc[k]), None)
            mod["prueba_coca_suave"] = {"sin": zs0["entrada"] and round(zs0["entrada"], 1), "con": zs1["entrada"] and round(zs1["entrada"], 1), "dia_salto": jj}
            log(f"Sombra río Coca suavizado: zona crítica en {mod['prueba_coca_suave']['con']} días (sin suavizar {mod['prueba_coca_suave']['sin']})")
        else:
            mod.pop("prueba_coca_suave", None)
    except Exception as e:
        log(f"Sombra río Coca suavizado: {e}")
    # Memoria de las corridas de las últimas 48 h: cada corrida suma un ladrillo a la proyección
    numero_corridas = None
    try:
        zc_foto = zona_critica_py(diarios, cruce, datos["cota"])
        ts_mem = datetime.fromisoformat(datos["fecha"]).isoformat(timespec="minutes")
        try:
            f0 = datetime.fromisoformat(datos["fecha"]).date()
            # la corrección por cortes de la memoria compara solo cortes: sin el calor del titular (demandaExtra)
            ctx_c = dict(ctx, demandaExtra=None)
            plan_hoy = cortes_efectivos(P, ctx_c, f0)
            plan_sin_fer = cortes_efectivos(P, dict(ctx_c, feriados=None), f0)
            aj_cortes = ajuste_por_cortes(P, ctx_c, par, f0, plan_hoy)
        except Exception as e:
            plan_hoy, aj_cortes, plan_sin_fer = None, None, None
            log(f"Cortes conocidos: {e}")
        sano = all((fuentes.get(k) or {}).get("ok", True) for k in ("celec", "cenace"))
        if not sano:
            log("Memoria: Celec o Cenace fallaron en esta corrida; no se guarda en la memoria (se usan las anteriores)")
        mem, n_mem, numero_corridas = memoria_corridas(ts_mem, datos["cota"], diarios, par, cortes=plan_hoy, ajuste=aj_cortes,
                                                       cortes_base=plan_sin_fer, guardar=sano)
        if numero_corridas and numero_corridas.get("corregidas_por_cortes"):
            log(f"Cortes conocidos: {numero_corridas['corregidas_por_cortes']} corridas de las últimas 48 h corregidas con el plan de cortes de hoy")
        mod["prediccion_foto"] = {"dias_critica": round(zc_foto["entrada"], 1) if zc_foto["entrada"] is not None else None,
                                  "cota_3d": round(diarios[3]["cota"], 2), "cota_5d": round(diarios[5]["cota"], 2)}
        f_mem = LAB.factor_memoria_titular(_prom) if LAB else 1.0   # solo los promovidos que SÍ se aplicaron
        if mem and f_mem != 1.0:
            log(f"Memoria: el titular conserva {f_mem:.0%} de la memoria de 48 h")
            mem = [round(x * f_mem, 3) for x in mem] if f_mem else None
        if mem:
            ctx["memoria"] = mem
            mod["memoria"] = [round(x, 2) for x in mem]
            mod["memoria_info"] = {"corridas": n_mem, "horas": 48,
                                   "nota": f"promedio ponderado de las {n_mem} corridas de las últimas 48 h (antigüedad y acierto), cada una anclada a su cota"}
            diarios, cruce = simular_py(P, ctx, par)
            log(f"Memoria: {n_mem} corridas de las últimas 48 h; sin memoria la zona crítica sería en "
                f"{mod['prediccion_foto']['dias_critica']} días")
        else:
            log(f"Memoria: solo {n_mem} corridas en 48 h; todavía sin memoria")
    except Exception as e:
        log(f"Memoria de corridas: {e}")
        ctx.pop("memoria", None)
    # Laboratorio en sombra: titular y candidatos con los mismos datos; solo mide, no cambia el número grande
    if LAB:
        try:
            marc = LAB.correr(P, ctx, par, mod, datos, simular_py, log, base=(P_base, ctx_base))
            ver = marc.get("veredicto") or {}
            mod["laboratorio"] = {"actualizado": marc["actualizado"],
                                  "titular_1d_m": ((marc["modelos"].get("titular") or {}).get("1") or {}).get("error_medio_m"),
                                  "candidatos": {m: {k: v.get(k) for k in ("estado", "mejora_1d", "dias")} for m, v in ver.items()}}
            log("Laboratorio: " + (", ".join(f"{m} {v['estado']}" + (f" ({v['mejora_1d']:+.0%} a 1 día, {v['dias']} días)" if "mejora_1d" in v else "")
                                             for m, v in ver.items()) or "midiendo"))
            aviso = LAB.promover(marc, marc["config"], log)
            if aviso:
                mod["laboratorio"]["aviso"] = aviso
        except Exception as e:
            log(f"Laboratorio: {e}")
    rg = rango_py(diarios, mod.get("rango_cuantiles"), datos["cota"])
    d0 = diarios[0]
    ritmo = (d0["qturb"] - d0["qin"]) * 0.0864 / (par["curva_mazar"]["a"] + par["curva_mazar"]["b"] * (datos["cota"] - 2115))
    # 11 dic (auditoría): el cálculo de arriba usa el caudal de este instante (p. ej. Mazar parado a esa hora) y decía
    # "hoy sube 150 cm" con la trayectoria subiendo 1,03 m en 24 h. Se usa el cambio de la propia trayectoria en las
    # próximas 24 h, el mismo que dibuja la curva.
    if len(diarios) > 1 and diarios[1].get("t") == 1:
        ritmo = -(diarios[1]["cota"] - diarios[0]["cota"])
    # Días hasta la zona de racionamiento (2.120 m)
    tz = 0.0 if datos["cota"] <= 2120 else None
    for k in range(1, len(diarios)):
        if tz is not None:
            break
        a_, b_ = diarios[k - 1], diarios[k]
        if b_["cota"] <= 2120:
            tz = a_["t"] + (a_["cota"] - 2120) / max(1e-6, a_["cota"] - b_["cota"])
    rgz = rango_py(diarios, mod.get("rango_cuantiles"), datos["cota"], 2120)
    mod["prediccion"] = {"dias_zona_2120": round(tz, 1) if tz is not None else None,
                         "rango_zona_2120": [(round(x, 1) if x is not None else None) for x in rgz] if rgz else None,
                         "dias": round(cruce, 1) if cruce is not None else None,
                         "rango": [(round(x, 1) if x is not None else None) for x in rg] if rg else None,
                         "ritmo_hoy_m_dia": round(-ritmo, 2)}
    # Zona crítica (2.116 m): número principal de las páginas; la parada (2.115 m) es "dias"
    zc = zona_critica_py(diarios, cruce, datos["cota"])
    rgc = rango_py(diarios, mod.get("rango_cuantiles"), datos["cota"], 2116)
    r1 = lambda v: round(v, 1) if v is not None else None
    if numero_corridas:
        mod["prediccion"]["numero"] = numero_corridas
        log(f"Número grande (trayectoria promedio de {numero_corridas['corridas']} corridas): zona crítica "
            f"{numero_corridas['critica']['dias']} días {numero_corridas['critica']['rango']}, parada {numero_corridas['parada']['dias']} días")
    mod["prediccion"].update({"dias_critica": r1(zc["entrada"]),
                              "rango_critica": [r1(x) for x in rgc] if rgc else None,
                              "salida_critica": r1(zc["salida"]),
                              "parada_en_ventana": zc["parada_en_ventana"],
                              "minimo_critica": zc["minimo"]})
    # Probabilidades (con la lluvia pronosticada y si la semana fuera seca), para dos umbrales
    probs = {}
    ctx_seco = dict(ctx, serieMazar=mod.get("serieMazarSeca") or serieM)
    di_seco, _ = simular_py(P, ctx_seco, par)
    for nombre, di in (("pronostico", diarios), ("semana_seca", di_seco)):
        probs[nombre] = {str(u): probabilidades_py(di, mod.get("ratios_percentiles"), datos["cota"], u) for u in (2120, 2116, 2115)}
    mod["probabilidades"] = probs
    # Escenario SIN LA LLUVIA PREVISTA (Luis 17 nov: Mazar bajaba 1,4 m/día y la página decía "más de 60 días" porque el
    # modelo contaba con lluvia en el Paute que llevaba 13 días sin llegar). Física simple: lo que entra y sale HOY se
    # mantiene; el embalse se achica al bajar (misma curva que el ritmo de hoy). No cuenta feriados, cortes ni Colombia.
    try:
        mod["prediccion"]["sin_lluvia"] = sin_lluvia_py(d0["qin"], d0["qturb"], datos["cota"], par["curva_mazar"],
                                                        (mod.get("ajuste_paute") or {}).get("observado"),
                                                        (mod.get("ajuste_paute") or {}).get("dias"))
        log(f"Sin la lluvia prevista: {mod['prediccion']['sin_lluvia']}")
    except Exception as e:
        log(f"Escenario sin lluvia: {e}")
    log(f"Probabilidad de llegar a 2.115 en 7/14/30 días: con lluvia {probs['pronostico']['2115']}, semana seca {probs['semana_seca']['2115']}")
    log(f"Zona crítica (2.116): {zc['entrada']}; ventana hasta {zc['salida']}; mínimo {zc['minimo']}")
    log(f"Modelo: {('%.1f días' % cruce) if cruce else 'más de 60 días'} hasta 2.115"
        + (f" (rango {rg[0]}–{rg[1]})" if rg else "") + f"; hoy {-ritmo:+.2f} m/día")
    # Registro de predicciones: una por corrida (cada 2 h), con la trayectoria de los próximos 14 días,
    # para comparar después lo que dijo con lo que pasó a la misma hora.
    try:
        os.makedirs("registro", exist_ok=True)
        reg = _leer_json(F_REG, [])
        hora = datetime.fromisoformat(datos["fecha"])
        ts = hora.isoformat(timespec="minutes")
        if not any(e.get("ts") == ts for e in reg):
            reg.append({"ts": ts, "fecha": hoy_d.isoformat(), "hora": hora.strftime("%H:%M"), "cota": datos["cota"],
                        "dias": mod["prediccion"]["dias"], "rango": mod["prediccion"]["rango"],
                        "dias_critica": mod["prediccion"].get("dias_critica"), "ajuste": aj["factor"],
                        "cota_pred": {str(h): round(diarios[h]["cota"], 2) for h in (1, 3, 7, 14)},
                        "traj": [round(diarios[h]["cota"], 2) for h in range(1, 41)]})
            limite = (hoy_d - timedelta(days=200)).isoformat()
            reg = sorted([e for e in reg if e["fecha"] >= limite], key=lambda e: e.get("ts") or e["fecha"])
            with open(F_REG, "w", encoding="utf-8") as fo:
                json.dump(reg, fo, ensure_ascii=False, indent=0)
            log("Predicción guardada en registro/predicciones.json")
    except Exception as e:
        log(f"Registro de predicciones: {e}")
    # Verificación: lo que el modelo dijo antes frente a la cota real a la misma hora
    try:
        ver, nuevas = verificar(datetime.fromisoformat(datos["fecha"]), datos["cota"])
        mod["aciertos"] = resumen_aciertos(ver)
        u = mod["aciertos"]["ultimo_1d"]
        log(f"Verificación: {nuevas} comparaciones nuevas; " + (f"última a 1 día: dijo {u['pred']} y fue {u['real']} "
            f"({u['err']:+.2f} m)" if u else "aún sin comparaciones a 1 día"))
    except Exception as e:
        log(f"Verificación: {e}")
    # Texto de control
    real7 = None
    hist = datos.get("historico", [])
    if len(hist) >= 8:
        real7 = (hist[-1][1] - hist[-8][1]) / 7
    c2 = lambda v: f"{v:.2f}".replace(".", ",")
    # positivo = baja; negativo = sube (se muestra el valor absoluto con el verbo correcto)
    rit = lambda v: (f"baja ≈ {c2(v)}" if v >= 0 else f"sube ≈ {c2(-v)}")
    txt = (f"Con los valores de \"Hoy\", Paute debe aportar ≈ {d0['paute']:.0f} MW y para eso Mazar suelta "
           f"≈ {d0['qturb']:.0f} m³/s mientras le entran {d0['qin']:.0f}: hoy {rit(ritmo)} m/día.")
    if real7 is not None:
        txt += f" Promedio real de los últimos 7 días: {rit(-real7).replace(' ≈', '')} m/día"
        if mod.get("amaluzaVolumen") is not None and mod["amaluzaVolumen"] < 1:
            txt += (f", cuando Amaluza todavía aportaba agua; hoy Amaluza está en {mod['amaluzaCota']:.1f}".replace(".", ",") + " m, "
                    "casi en su nivel mínimo, y casi no puede ayudar.")
        else:
            txt += "."
    notas["calibracion"] = txt

def noticias_auto(hoy_d):
    """Cortes y feriados de noticias CONFIRMADAS por el vigía (datalab-ec: equipo/traductor.py → /d/c/aplicables.json;
    Luis, 1 nov: se aplican solos). Solo se usan para PROYECTAR de hoy en adelante (cutPlan y feriados del modelo):
    no se escriben en el bloque manual, no tocan el pasado ni la demanda medida, y lo que Claude o Luis fijen a mano
    (manual.cortes_plan, cortes_registro, feriados) siempre gana. Veto: manual.bloqueo_auto {"AAAA-MM-DD": motivo}.
    Si el sitio no responde se usa la última copia (registro/noticias_aplicables.json) si tiene menos de 3 días."""
    F = os.path.join("registro", "noticias_aplicables.json")

    def limpio(a):
        if not isinstance(a, dict): return None
        cp, fe = a.get("cortes_plan"), a.get("feriados")
        if not isinstance(cp, dict) or not isinstance(fe, dict): return None
        ok_f = lambda k: isinstance(k, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", k) is not None
        return {"cortes_plan": {k: float(v) for k, v in cp.items() if ok_f(k) and isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 700},
                "feriados": {k: str(v)[:60] for k, v in fe.items() if ok_f(k) and isinstance(v, str)},
                "actualizado": str(a.get("actualizado") or "")[:25]}
    a = None
    try:
        a = limpio(_json_url("https://datalabecuador.com/d/c/aplicables.json", intentos=2))
        if a: json.dump(a, open(F, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    except Exception as e:
        log(f"Vigía de noticias: no se pudo leer ({str(e)[:80]}); se usa la última copia")
    if not a:
        a = limpio(_leer_json(F, None))
        try:
            if a and (datetime.now(EC) - datetime.fromisoformat(a["actualizado"])).days >= 3: a = None
        except Exception:
            a = None
    if not a: return {"cortes_plan": {}, "feriados": {}}
    h = hoy_d.isoformat()
    return {"cortes_plan": {k: v for k, v in a["cortes_plan"].items() if k >= h},
            "feriados": {k: v for k, v in a["feriados"].items() if k >= h}, "actualizado": a.get("actualizado")}


# ---------------------------------------------------------------- principal
def main():
    ahora = datetime.now(EC)
    with open("datos.json", encoding="utf-8") as f:
        datos = json.load(f)
    hoy = datos["hoy"]
    notas = datos.setdefault("notas", {})
    manual = datos.setdefault("manual", {"cut": hoy.get("cut", 300)})
    robot = datos.setdefault("robot", {})
    fuentes = robot.setdefault("fuentes", {})
    hoy_txt = ahora.date().isoformat()
    cambios = 0

    # --- Cortes (fijados por Claude a partir de las noticias)
    cut = manual.get("cut", hoy.get("cut", 300))
    hoy["cut"] = int(clamp(cut, 0, 700))
    # Luis 25 nov: el sitio azul mostraba "cortes 300 MW" (el valor de referencia "cut"); el corte REAL de hoy sale del
    # registro/plan día por día (hoy, 24–26 nov: desconexión AV1 = 140 MW; los días sin plan, 0)
    hoy["cut_hoy"] = int(round(corte_del_dia(manual, hoy["cut"], ahora.date())))

    try:   # Luis 27 nov: Amaluza hora a hora (el embalse de Molino) para la página; aparte de la cota de Mazar
        ah = _leer_json(F_AMAL_H, {})
        for tt, v in celec_serie(24019, ahora):
            if 1950 < v < 2000: ah[tt.strftime("%Y-%m-%dT%H")] = round(v, 2)
        lim_a = (ahora - timedelta(days=30)).strftime("%Y-%m-%dT%H")
        with open(F_AMAL_H, "w", encoding="utf-8") as fo:
            json.dump({k: ah[k] for k in sorted(ah) if k >= lim_a}, fo, separators=(",", ":"))
    except Exception as e:
        log(f"Amaluza hora a hora: {e}")

    # --- Celec: cota y caudal de entrada
    cota_t = cota_24 = q24 = t_cota = None
    try:
        cotas = celec_serie(MRID_COTA, ahora)
        t_cota, cota_t = cotas[-1]
        if not 2090 < cota_t < 2160:
            raise ValueError(f"cota fuera de rango: {cota_t}")
        cota_24 = valor_en(cotas, t_cota - timedelta(hours=24))
        try:   # Luis 25 nov: la cota hora a hora para la página (últimos 30 días)
            ch = _leer_json(F_COTA_H, {})
            for tt, v in cotas:
                if 2090 < v < 2160: ch[tt.strftime("%Y-%m-%dT%H")] = round(v, 2)
            lim_c = (ahora - timedelta(days=30)).strftime("%Y-%m-%dT%H")
            with open(F_COTA_H, "w", encoding="utf-8") as fo:
                json.dump({k: ch[k] for k in sorted(ch) if k >= lim_c}, fo, separators=(",", ":"))
        except Exception as e:
            log(f"cota hora a hora: {e}")
        serie_q = celec_serie(MRID_CAUDAL, ahora)
        caud = [v for tt, v in serie_q if t_cota - timedelta(hours=24) < tt <= t_cota and 0 <= v < 2000]
        try:   # Luis 19 nov: el caudal de entrada a Mazar hora a hora para la página (últimos 30 días)
            qh = _leer_json(F_MAZAR_QH, {})
            for tt, v in serie_q:
                if 0 <= v < 2000: qh[tt.strftime("%Y-%m-%dT%H")] = round(v, 1)
            lim = (ahora - timedelta(days=30)).strftime("%Y-%m-%dT%H")
            with open(F_MAZAR_QH, "w", encoding="utf-8") as fo:
                json.dump({k: qh[k] for k in sorted(qh) if k >= lim}, fo, separators=(",", ":"))
            # y el caudal de toda la cuenca del Paute (punto 24812 de la página de gráficas de Celec Sur, ~70 m³/s)
            qc = _leer_json(F_PAUTE_QH, {})
            for tt, v in celec_serie(MRID_CUENCA_PAUTE, ahora):
                if 0 <= v < 5000: qc[tt.strftime("%Y-%m-%dT%H")] = round(v, 1)
            with open(F_PAUTE_QH, "w", encoding="utf-8") as fo:
                json.dump({k: qc[k] for k in sorted(qc) if k >= lim}, fo, separators=(",", ":"))
        except Exception as e_:
            log(f"caudal horario de Mazar no guardado: {e_}")
        q24 = sum(caud) / len(caud) if len(caud) >= 12 else None
        fuentes["celec"] = {"ok": True, "lectura": t_cota.isoformat()}
        log(f"Celec: cota {cota_t:.2f} a las {t_cota:%H:%M}; hace 24 h {cota_24}; caudal 24 h {q24}")
    except Exception as e:
        fuentes["celec"] = {"ok": False, "error": str(e)[:200], "intento": ahora.isoformat(timespec='minutes')}
        log(f"Celec falló: {e}")

    if cota_t is not None and t_cota > datetime.fromisoformat(datos["fecha"]):
        cota = round(cota_t, 2)
        datos["cota"] = cota
        datos["fecha"] = t_cota.isoformat()
        datos["etiqueta"] = (f"datos al {DIAS[t_cota.weekday()]} {t_cota.day} {MESES[t_cota.month-1]} "
                             f"{t_cota.year}, {t_cota:%H:%M} (actualización automática)")
        dia = t_cota.date().isoformat()
        hist = [p for p in datos.get("historico", []) if p[0] != dia] + [[dia, cota]]
        datos["historico"] = sorted(hist)[-45:]
        cambios += 1
    if q24 is not None:
        hoy["qMazar"] = int(clamp(round(q24), 5, 120))
        notas["mazar"] = f"Promedio de las últimas 24 h: {q24:.0f} m³/s (Celec Sur, automático)."
        try:   # 15 nov (Luis): el promedio histórico del MES EN CURSO (antes decía fijo "octubre: 66"), del historial diario de Celec Sur
            HQ = {}
            for f_ in ("celec_2010_2022.json", "celec_diario.json"):
                HQ.update(json.load(open(os.path.join("historial", f_), encoding="utf-8")))
            mm_ = f"-{ahora.month:02d}-"
            qs_ = [v["q"] for d_, v in HQ.items() if mm_ in d_[4:8] and isinstance(v, dict) and isinstance(v.get("q"), (int, float))]
            if len(qs_) >= 100:
                notas["mazar"] += f" Promedio histórico de {MESES_LARGO[ahora.month - 1]}: {sum(qs_) / len(qs_):.0f} m³/s (2010–{ahora.year})."
        except Exception as e:
            log(f"Promedio histórico del mes: {str(e)[:80]}")

    # --- Cenace: térmica, importación, demanda, Coca Codo
    D = None
    try:
        fecha_rt, puntos, mwh, perfil, fecha_perfil = cenace()
        energia = mwh.pop("_energia", {})
        if fecha_rt != ahora.date():
            raise ValueError(f"la página de Cenace muestra el {fecha_rt}, no hoy")
        try:
            with open(SERIE, encoding="utf-8") as f:
                serie = json.load(f)
        except FileNotFoundError:
            serie = {"puntos": {}, "plantas": {}}
        serie["puntos"].update(puntos)
        n_hoy = len(puntos)
        if n_hoy:
            serie["plantas"][fecha_rt.isoformat()] = {"horas": n_hoy / 2.0, **mwh}
        corte = (ahora - timedelta(days=3)).strftime("%Y-%m-%dT%H:%M")
        serie["puntos"] = {k: v for k, v in sorted(serie["puntos"].items()) if k >= corte}
        serie["plantas"] = {k: v for k, v in sorted(serie["plantas"].items())
                            if k >= (ahora - timedelta(days=3)).date().isoformat()}
        with open(SERIE, "w", encoding="utf-8") as f:
            json.dump(serie, f, ensure_ascii=False, separators=(",", ":"))

        claves = sorted(serie["puntos"])
        ultimo = datetime.fromisoformat(claves[-1])
        # Ventana de 24 h (48 medias horas). Las que no tienen dato propio guardado se completan con
        # la misma media hora del último día completo que publica Cenace.
        ventana, reales = [], 0
        for k in range(48):
            ts = ultimo - timedelta(minutes=30 * k)
            if ts.strftime("%Y-%m-%dT%H:%M") in serie["puntos"]:
                ventana.append(serie["puntos"][ts.strftime("%Y-%m-%dT%H:%M")])
                reales += 1
            elif ts.strftime("%H:%M") in perfil:
                ventana.append(perfil[ts.strftime("%H:%M")])
        if reales < 8 or len(ventana) < 40:
            raise ValueError(f"datos insuficientes ({reales} medias horas propias, {len(ventana)} en total)")
        prom = {c: sum(p[c] for p in ventana) / len(ventana) for c in "htirde"}
        D = prom["d"]
        hoy["therm"] = int(clamp(r10(prom["t"] + prom["r"]), 700, 1700))
        hoy["imp"] = int(clamp(round(prom["i"] / 5) * 5, 0, 450))

        # Coca Codo: energía del día / horas transcurridas (si hay menos de 4 h, se usa el día anterior)
        dias = sorted(serie["plantas"].items())
        base = next(((d, p) for d, p in reversed(dias) if p.get("horas", 0) >= 4 and "Coca Codo" in p), None)
        if base:
            ccs_mw = base[1]["Coca Codo"] / base[1]["horas"]
            hoy["qCoca"] = int(clamp(round(ccs_mw / 5), 80, 450))
            notas["coca"] = (f"Coca Codo generó en promedio {ccs_mw:.0f} MW ({base[0]}, Cenace, automático), "
                             f"equivalente a ~{hoy['qCoca']} m³/s en el modelo. Necesita 240–250 m³/s para 1.200 MW.")
        # Caudal REAL del río Coca (Celec, cada hora): reemplaza al equivalente por generación, que nunca pasa del tope
        global RIO, TURB
        try:
            TURB = ccs_turbinado(ahora)
            log(f"Coca Codo turbinado (Celec): {len(TURB)} horas guardadas")
        except Exception as e:
            log(f"Coca Codo turbinado (Celec): {e}")
        try:
            RIO = coca_rio(ahora)
            # Auditor 17 dic: nombre propio (q24c); antes pisaba el q24 de Mazar y robot.caudal_entrada_24h salía con el río Coca (190 en vez de 53)
            q24c, g24 = rio_prom(RIO, ahora), ccs_prom(RIO, ahora)
            ult = max(RIO) if RIO else None
            if q24c and g24:
                try:
                    f_ccs, info_ccs = rendimiento_ccs(RIO, ahora.date())
                except Exception as e:
                    f_ccs, info_ccs = 1.0, {"factor": 1.0, "nota": f"sin dato: {e}"}
                robot["ccs_rendimiento"] = info_ccs
                log(f"Rendimiento de Coca Codo: {info_ccs.get('nota')}")
                hoy["qCoca"] = int(clamp(round(g24 * f_ccs / 5), 80, 450))
                hu = datetime.strptime(ult, "%Y-%m-%dT%H")
                notas["coca"] = (f"Río Coca en Coca Codo Sinclair (Celec, cada hora): {q24c:.0f} m³/s en promedio de 24 h; "
                                 f"a las {hu:%H}:00 iba en {RIO[ult]:.0f} m³/s. Con ese río Coca Codo puede generar ~{g24:.0f} MW "
                                 f"(tope continuo 1.200 MW desde ~250 m³/s)" + (f"; Cenace midió {ccs_mw:.0f} MW de promedio hoy." if base else ".")
                                 + f" En el modelo equivale a {hoy['qCoca']} m³/s"
                                 + (f" (rendimiento aplicado {f_ccs * 100:.1f} %)." if f_ccs < 0.999 else "."))
                fuentes["coca_rio"] = {"ok": True}
                log(f"Río Coca real (Celec): 24 h {q24c:.0f} m³/s, último {RIO[ult]:.0f} ({ult}); Coca Codo ~{g24:.0f} MW")
        except Exception as e:
            fuentes["coca_rio"] = {"ok": False, "error": str(e)[:200]}
            log(f"Río Coca real (Celec): {e}")
        # Otras hidroeléctricas: hoy si ya hay 12 h de datos; si no, el último día completo de Cenace
        horas_hoy = len(puntos) / 2.0
        if "hoy" in energia and horas_hoy >= 12:
            otras, paute_real = otras_mw(energia["hoy"], horas_hoy); ref = f"hoy, {horas_hoy:.0f} h"
        elif "perfil" in energia:
            otras, paute_real = otras_mw(energia["perfil"], 24.0); ref = f"día completo {fecha_perfil}"
        else:
            otras = None
        if otras is not None:
            hoy["other"] = int(clamp(r10(otras), 500, 2200))
            notas["otras"] = (f"Generación medida de las demás hidroeléctricas: {otras:.0f} MW ({ref}, Cenace, automático). "
                              f"El complejo Paute generó {paute_real:.0f} MW en ese mismo periodo.")
            log(f"Otras hidro {otras:.0f} MW, Paute real {paute_real:.0f} MW ({ref})")
        notas["importacion"] = (f"Promedio de las últimas 24 h: {prom['i']:.0f} MW (Cenace, automático). "
                                "Límite de la interconexión: 450 MW.")
        notas["termica"] = (f"Promedio de las últimas 24 h: {prom['t']:.0f} MW térmicos + {prom['r']:.0f} MW "
                            "renovables no convencionales (Cenace, automático).")
        prestadas = len(ventana) - reales
        fuentes["cenace"] = {"ok": True, "ultimo_dato": claves[-1], "medias_horas_propias": reales,
                             "completadas_con_dia": fecha_perfil.isoformat() if (prestadas and fecha_perfil) else None}
        log(f"Cenace: demanda {D:.0f}, térmica {prom['t']:.0f}, importación {prom['i']:.0f}, "
            f"hidro {prom['h']:.0f} MW ({reales} medias horas propias, {prestadas} del perfil del {fecha_perfil})")
        cambios += 1
    except Exception as e:
        fuentes["cenace"] = {"ok": False, "error": str(e)[:200], "intento": ahora.isoformat(timespec='minutes')}
        log(f"Cenace falló: {e}")

    # --- Open-Meteo: temperatura y lluvia
    try:
        tmax, (pp, pf), (cp, cf), dia_t = pronostico(ahora)
        t_man = manual_activo(manual, "tCosta", hoy_txt)
        hoy["tCosta"] = float(t_man) if t_man is not None else clamp(round(tmax * 2) / 2, 28, 36)
        wp, wc = categoria(pp, pf), categoria(cp, cf)
        wp_m, wc_m = manual_activo(manual, "wPaute", hoy_txt), manual_activo(manual, "wCoca", hoy_txt)
        hoy["wPaute"] = wp_m or wp
        hoy["wCoca"] = wc_m or wc
        notas["temperatura"] = (f"Máxima prevista en Guayaquil para el {dia_t}: {tmax:.1f} °C (Open-Meteo, automático). "
                                "El modelo suma 50 MW por cada °C sobre 32 °C.")
        notas["lluviaPaute"] = (f"Cuenca del Paute: {pp:.0f} mm en los últimos 7 días y {pf:.0f} mm previstos en los "
                                f"próximos 7 (Open-Meteo) → {NOMBRE_CAT[hoy['wPaute']]}"
                                + (" (fijado por Claude)." if wp_m else ", automático."))
        notas["lluviaCoca"] = (f"Cuenca del Coca: {cp:.0f} mm en los últimos 7 días y {cf:.0f} mm previstos en los "
                               f"próximos 7 (Open-Meteo) → {NOMBRE_CAT[hoy['wCoca']]}"
                               + (" (fijado por Claude)." if wc_m else ", automático."))
        fuentes["openmeteo"] = {"ok": True}
        log(f"Open-Meteo: Guayaquil {tmax} °C; Paute {pp:.0f}/{pf:.0f} mm → {wp}; Coca {cp:.0f}/{cf:.0f} mm → {wc}")
    except Exception as e:
        fuentes["openmeteo"] = {"ok": False, "error": str(e)[:200], "intento": ahora.isoformat(timespec='minutes')}
        log(f"Open-Meteo falló: {e}")

    # --- Física de Paute: agua por MW y generación real de la última semana (Celec Sur)
    fis = None
    try:
        fis = fisica_paute(ahora.date())
        fisica = {k: v for k, v in fis.items()}
        fisica["actualizado"] = ahora.isoformat(timespec="minutes")
        datos["fisica"] = fisica
        fuentes["celec_energia"] = {"ok": True}
        log(f"Física Paute: {fis['k_mw_por_m3s']} MW por m³/s ({fis['dias_k']} días), "
            f"Paute promedio {fis['paute_prom_mw']} MW ({fis['dias_p']} días)")
    except Exception as e:
        fuentes["celec_energia"] = {"ok": False, "error": str(e)[:200], "intento": ahora.isoformat(timespec='minutes')}
        log(f"Física Paute falló: {e}")
        # Si Celec Sur no responde, se usa la física de la última lectura buena (hasta 3 días), para que una
        # caída momentánea de la fuente no cambie de golpe la demanda ni la predicción.
        prev = datos.get("fisica") or {}
        try:
            edad = (ahora.date() - datetime.fromisoformat(prev["actualizado"]).date()).days
        except Exception:
            edad = 99
        if prev.get("paute_prom_mw") and prev.get("detalle") and edad <= 3:
            fis = prev
            log(f"Se usa la física de Paute de la última lectura buena ({prev.get('actualizado')})")
    k = (datos.get("fisica") or {}).get("k_mw_por_m3s", 9.0)

    # --- Demanda: equivalente a la última semana, para que un fin de semana no distorsione la proyección.
    #     Con lo medido hoy (Coca Codo, otras hidro, térmica, Colombia), Paute debe generar lo mismo que
    #     su promedio real de los últimos 7 días.
    if fis is not None:
        ccs0 = min(5 * hoy["qCoca"], 1200)
        # Coca Codo de los MISMOS días en que se midió Paute (con los mismos pesos): así, si hoy el Coca trae más
        # agua que esos días, Paute debe generar menos desde ya (y no se esconde en una demanda más alta).
        ccs_ref = ccs0
        try:
            if RIO and all("peso" in x for x in fis["detalle"]):
                pares = []
                for x in fis["detalle"]:
                    fin_d = datetime.strptime(x["dia"], "%Y-%m-%d").replace(tzinfo=EC) + timedelta(days=1)
                    g = ccs_prom(RIO, fin_d)
                    if g is not None:
                        pares.append((g, x["peso"]))
                if len(pares) >= 0.7 * len(fis["detalle"]):
                    ccs_ref = sum(g * w for g, w in pares) / sum(w for _, w in pares)
                    log(f"Coca Codo en los días de Paute: {ccs_ref:.0f} MW (hoy {ccs0:.0f} MW)")
        except Exception as e:
            log(f"Coca Codo de referencia: {e}")
        robot["ccs_referencia_mw"] = round(ccs_ref)
        dem = fis["paute_prom_mw"] + ccs_ref + hoy["other"] + hoy["therm"] + hoy["imp"]
        # Los cortes que de verdad hubo en la semana medida (no el valor de hoy repetido 7 días):
        # así un día sin cortes en cut_dias no suma dos veces un ahorro que no ocurrió.
        if all("peso" in x for x in fis["detalle"]):
            dias_sem = [x["dia"] for x in fis["detalle"]]
            cut_sem = corte_promedio(manual, hoy["cut"], dias_sem, [x["peso"] for x in fis["detalle"]])
        else:
            dias_sem = [x["dia"] for x in fis["detalle"][-fis["dias_p"]:]]
            cut_sem = corte_promedio(manual, hoy["cut"], dias_sem)
        robot["cortes_semana_medida"] = {"desde": dias_sem[0], "hasta": dias_sem[-1], "mw_promedio": round(cut_sem)}
        log(f"Cortes en la semana medida ({dias_sem[0]} a {dias_sem[-1]}): {cut_sem:.0f} MW en promedio")
        hoy["dBase"] = int(clamp(r10(dem + cut_sem - 50 * (hoy["tCosta"] - 32)), 3500, 5200))
        notas["demanda"] = (f"Equivale a los últimos días: Paute generó {fis['paute_prom_mw']} MW en promedio ponderado del "
                            f"{dias_sem[0]} al {fis['hasta']} (Celec Sur; los días recientes pesan más, cada día vale la mitad cada 3 días), con "
                            f"~{cut_sem:.0f} MW medios de cortes a empresas."
                            + (f" Demanda atendida en las últimas 24 h: {D:.0f} MW (Cenace)." if D is not None else ""))
    elif D is not None:
        hoy["dBase"] = int(clamp(r10(D + corte_del_dia(manual, hoy["cut"], ahora.date())
                                     - 50 * (hoy["tCosta"] - 32)), 3500, 5200))
        notas["demanda"] = (f"Demanda atendida en las últimas 24 h: {D:.0f} MW medios (Cenace). Sin cortes ni calor "
                            f"extra sería ~{hoy['dBase']} MW.")

    # --- Modelo calibrado: pronóstico de caudales, Amaluza, día de la semana, predicción y registro
    try:
        bloque_modelo(datos, hoy, ahora, fis, notas, fuentes)
    except Exception as e:
        log(f"Modelo calibrado falló: {e}")

    if manual.get("nota_cortes"):
        notas["cortes"] = manual["nota_cortes"]

    robot["ultima_ejecucion"] = ahora.isoformat(timespec="minutes")
    robot["ultima_lectura"] = datos["fecha"]
    robot["caudal_entrada_24h"] = round(q24) if q24 is not None else None
    robot["variacion_cota_24h"] = round(cota_t - cota_24, 2) if (cota_t and cota_24) else None
    robot["registro"] = LOG[-8:]

    with open("datos.json", "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=2)
        f.write("\n")
    # Pestañas Hidroeléctricas, Térmicas, Otras fuentes y Clima (no tocan el modelo; si fallan, no pasa nada)
    try:
        import generacion
        generacion.actualizar(ahora, get, CENACE)
    except Exception as e:
        print(f"Pestañas de generación y clima: {e}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
