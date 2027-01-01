"""Laboratorio en sombra del modelo de Mazar.

En cada corrida del robot (cada 2 h) se calcula, con los MISMOS datos, la trayectoria del modelo titular y la de cada
modelo candidato (una variante: otra forma de tratar el río Coca, sin autoajuste, etc.). Nada de esto cambia la página:
solo se guarda en laboratorio/ y se compara después con la cota real de Celec a la misma hora.

Regla de reemplazo (laboratorio/config.json):
  - un candidato "listo" le gana al titular a 1 día con al menos `mejora_min` (10 %) durante `dias_min` días con
    datos, y además mejora a 3, 7 y 14 días al menos `entrada_min` (5 %, 3 % y 0 %) con `entrada_dias_min` días
    medidos (7, 10 y 10). Luis, 1 ene 2027; antes bastaba con no empeorar más de 5 %. Meta futura de Luis: 7 %, 5 % y 3 %;
  - si `promocion_automatica` es true y el candidato es de promoción "auto", pasa a titular solo (se anota en
    laboratorio/historial.json y el auditor avisa a Luis). Los de promoción "luis" (cambian la metodología del
    número grande) siempre esperan su visto bueno.
  - el titular reemplazado queda como "ex titular" (clave "anterior") en sombra 14 días más; vuelve a titular con la
    regla anterior (≥ `mejora_min` a 1 día y sin empeorar más de `tolerancia_*` a 3, 7 y 14 días): endurecer la entrada
    no debe hacer más difícil quitar una pieza que falla (Luis, 1 ene 2027).
  - Regla de permanencia (Luis, 8 nov, todos los simuladores): un candidato (o el ex titular) con ≥ 14 días en sombra y
    ≥ 7 días medidos a 1 día sigue en sombra solo si es al menos 1 % mejor que el titular en algún plazo; si no, se
    retira (laboratorio/retirados.json) y deja de correrse.

Cada candidato es una función que recibe copias de P y ctx (las mismas entradas de simular_py) y el bloque `mod`, y
devuelve (P, ctx, cambios_mod): cambios_mod son los campos de datos.json que hay que publicar si se vuelve titular,
para que la página (modelo.js) haga exactamente el mismo cálculo (paridad sin tocar modelo.js).
"""
import json
import math
import os
import statistics
from datetime import datetime, timedelta

DIR = "laboratorio"
F_CONF = os.path.join(DIR, "config.json")
F_PRED = os.path.join(DIR, "predicciones.json")
F_MARC = os.path.join(DIR, "marcador.json")
F_TIT = os.path.join(DIR, "titular.json")
F_HIST = os.path.join(DIR, "historial.json")
F_RET = os.path.join(DIR, "retirados.json")
HORIZ = (1, 2, 3, 5, 7, 10, 14)
HORIZ_REGION = 30   # días de la trayectoria completa que se guarda de la última corrida

CONF_DEF = {"promocion_automatica": True, "activar_desde": "2026-10-31", "dias_min": 7, "casos_min": 40, "mejora_min": 0.10,
            "tolerancia_3d": 0.05, "tolerancia_7d": 0.05, "tolerancia_14d": 0.05, "ventana_dias": 7, "ventana_largo_dias": 14,
            "dias_min_7d": 5, "dias_min_14d": 5, "objetivo_cm": 5, "posible_cm": 7, "revertir_dias": 3,
            "entrada_min": {"3": 0.05, "7": 0.03, "14": 0.0}, "entrada_dias_min": {"3": 7, "7": 10, "14": 10},
            "retiro_edad_dias": 14, "retiro_mejora_min": 0.01, "retiro_dias_min": 7, "retiro_casos_plazo": 5}
# Regla de permanencia (Luis, 8 nov): ≥ 14 días en sombra y ningún plazo ≥ 1 % mejor que el titular → se retira.
# Regla de Luis (30 oct): la meta es un modelo con error típico (mediana) de 5 cm o menos a 1 día ("objetivo"); 7 cm o
# menos es "posible". Antes de reemplazar al titular, el candidato también debe probarse a 7 y a 14 días (no puede
# empeorar), porque el modelo titular queda para siempre: un candidato nuevo tarda al menos ~19 días en poder calificar.


def _leer(ruta, defecto):
    try:
        with open(ruta, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return defecto


def _escribir(ruta, obj, compacto=False):
    os.makedirs(DIR, exist_ok=True)
    with open(ruta, "w", encoding="utf-8") as f:
        if compacto:
            json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
        else:
            json.dump(obj, f, ensure_ascii=False, indent=1)


# ---------------------------------------------------------------- candidatos
def c_coca_rio_real(P, ctx, mod):
    """El río Coca sigue el pronóstico de GloFAS del RÍO (sin la bajada por la historia del río). Es el 'modelo en
    prueba desde el 28 oct' de la pestaña Región."""
    s = mod.get("serieCocaRio")
    if not s:
        return None
    ctx["serieCoca"] = list(s)
    return P, ctx, {"serieCoca": list(s)}


def c_sin_autoajuste(P, ctx, mod):
    """Sin el factor que corrige la bajada según los aciertos recientes (¿el autoajuste ayuda o estorba?)."""
    ctx["ajuste"] = 1.0
    return P, ctx, {"ajuste": 1.0}


def c_paute_sin_ajuste(P, ctx, mod):
    """El caudal que llega a Mazar como lo promete la lluvia, sin el ajuste aprendido de lo que de verdad llegó."""
    s = mod.get("serieMazarBruta")
    if not s:
        return None
    ctx["serieMazar"] = list(s)
    return P, ctx, {"serieMazar": list(s)}


def c_sin_memoria(P, ctx, mod):
    """Solo la corrida de ahora, sin el promedio de las corridas de las últimas 48 h."""
    ctx["memoria"] = None
    return P, ctx, {"memoria": None}


CANDIDATOS = {
    "coca_rio_real": {"f": c_coca_rio_real, "nombre": "Río Coca con su caudal real", "promocion": "auto", "origen": "auditoría Mazar 29 oct",
                      "hipotesis": "El modelo es pesimista a 7 días porque baja a Coca Codo con la historia del río; con el pronóstico del río real acertaría más."},
    "sin_autoajuste": {"f": c_sin_autoajuste, "nombre": "Sin el autoajuste", "promocion": "auto", "origen": "laboratorio",
                       "hipotesis": "Comprobar si el factor de autoajuste mejora o empeora el pronóstico."},
    "paute_sin_ajuste": {"f": c_paute_sin_ajuste, "nombre": "Paute sin el ajuste aprendido", "promocion": "auto", "origen": "laboratorio",
                         "hipotesis": "Comprobar si el ajuste del caudal del Paute (≈42 % de lo que promete la lluvia) ayuda."},
    "sin_memoria": {"f": c_sin_memoria, "nombre": "Sin la memoria de 48 h", "promocion": "luis", "origen": "laboratorio",
                    "hipotesis": "Comprobar si promediar las corridas de 48 h estabiliza sin perder acierto."},
}


def c_sin_paro_hoy(P, ctx, mod):
    paro = mod.get("ccs_paro") or {}
    f_paro = paro.get("factor")
    fac = ctx.get("ccsFactor")
    if not paro.get("paro") or not f_paro or not fac:
        return None
    nuevo = []
    for d, v in enumerate(fac):
        fp = f_paro[min(d, len(f_paro) - 1)]
        nuevo.append(round(v / fp, 3) if fp > 0 else 1.0)
    if all(abs(x - 1.0) < 0.005 for x in nuevo):
        nuevo = None
    ctx["ccsFactor"] = nuevo
    return P, ctx, {"ccsFactor": nuevo}


CANDIDATOS["sin_paro_hoy"] = {"f": c_sin_paro_hoy, "nombre": "Sin el paro de hoy (conserva crecida)", "promocion": "luis", "origen": "Gemini 2026-10-30", "hipotesis": "Desactivar la proyección del paro actual de Coca Codo (conservando el descuento por riesgo de crecida de los días 1 a 14) reduce el error a 1 día cuando hay paros cortos por sedimentos."}


# ---------------------------------------------------------------- tanda Claude 30 oct (Luis: "muchos modelos sombra en paralelo")
# Diagnóstico: el titular es PESIMISTA y el sesgo crece con el plazo (aciertos.por_horizonte al 30 oct: −0,13 m a 1 día,
# −0,39 a 2, −0,86 a 3, −2,32 a 5, −4,19 a 7; err = predicho − real) y el error a 1 día está autocorrelacionado
# (−0,74 … −0,26 m en 8 corridas seguidas). Esta tanda prueba: (a) la misma maquinaria con otra fuerza (auto) y
# (b) corrección del error reciente o del sesgo por plazo (luis: mecanismo nuevo). OJO si alguno de memoria se promueve:
# hay que cambiar robot.py para aplicar la corrección DESPUÉS del paso de memoria (aplicar_titular corre antes y la
# memoria la sobreescribe) y sumarla al campo modelo.memoria.

def _dvdz(ctx, mod):
    """hm³ por metro de cota en la cota de hoy (curva de Mazar)."""
    c = mod.get("curva_mazar") or {"a": 3.6595, "b": 0.12497}
    return c["a"] + c["b"] * max(0.0, float(ctx["cota"]) - 2115)


def _sumar_memoria(ctx, corr):
    """Suma una corrección de caudal (m³/s por día) a la memoria; la página la usa igual (campo modelo.memoria)."""
    base = list(ctx.get("memoria") or [])
    n = max(len(base), len(corr))
    out = [round((base[i] if i < len(base) else 0.0) + (corr[i] if i < len(corr) else 0.0), 2) for i in range(n)]
    ctx["memoria"] = out
    return out


def _corr_error(P, ctx, mod, k, tau):
    """Corrige con el error a 1 día de las últimas k verificaciones (de la corrida anterior: sin datos del futuro).
    Si el modelo viene diciendo e metros de menos, suma el caudal que explica esos e metros en un día y lo apaga
    con constante de tiempo tau días."""
    ac = mod.get("aciertos") or {}
    rec = [x for x in (ac.get("recientes_1d") or []) if isinstance(x.get("err"), (int, float))]
    if len(rec) < max(2, k):
        return None
    rec = sorted(rec, key=lambda x: x["obj_ts"])[-k:]
    try:
        hoy = datetime.fromisoformat(str(mod.get("_ts") or rec[-1]["obj_ts"]))
        if (hoy - datetime.fromisoformat(rec[-1]["obj_ts"])).total_seconds() > 12 * 3600:
            return None           # verificaciones viejas: no corrige
    except Exception:
        pass
    e = sum(x["err"] for x in rec) / len(rec)
    q0 = -e * _dvdz(ctx, mod) / 0.0864
    q0 = max(-60.0, min(60.0, q0))
    corr = [q0 * math.exp(-d / tau) for d in range(60)]
    m = _sumar_memoria(ctx, corr)
    return P, ctx, {"memoria": m}


def c_corrige_error_3(P, ctx, mod):
    return _corr_error(P, ctx, mod, 3, 1.0)


def c_corrige_error_6(P, ctx, mod):
    return _corr_error(P, ctx, mod, 6, 1.0)


def c_corrige_error_6_lento(P, ctx, mod):
    return _corr_error(P, ctx, mod, 6, 3.0)


def _sesgo_plazo(P, ctx, mod, fuerza, desde=0):
    """Quita el sesgo medido por plazo (aciertos.por_horizonte, solo plazos con ≥30 casos), repartido día a día como caudal.
    desde = primer día en que se corrige (antes, 0); lo usa la combinación con la corrección del error reciente."""
    ph = (mod.get("aciertos") or {}).get("por_horizonte") or {}
    pts = [(0, 0.0)] + sorted((int(h), v["sesgo_m"]) for h, v in ph.items() if (v.get("n") or 0) >= 30 and v.get("sesgo_m") is not None)
    if len(pts) < 3:
        return None
    def s(t):
        for (h0, v0), (h1, v1) in zip(pts, pts[1:]):
            if t <= h1:
                return v0 + (v1 - v0) * (t - h0) / (h1 - h0)
        return pts[-1][1]
    k = _dvdz(ctx, mod) / 0.0864
    corr = [0.0 if d < desde else max(-80.0, min(80.0, -(s(d + 1) - s(d)) * k * fuerza)) for d in range(60)]
    m = _sumar_memoria(ctx, corr)
    return P, ctx, {"memoria": m}


def c_sesgo_plazo_50(P, ctx, mod):
    return _sesgo_plazo(P, ctx, mod, 0.5)


def c_sesgo_plazo_100(P, ctx, mod):
    return _sesgo_plazo(P, ctx, mod, 1.0)


def c_autoajuste_completo(P, ctx, mod):
    """El autoajuste usa el valor medido entero (ratio_mediana) en vez del recortado por pocos días."""
    r = (mod.get("ajuste_info") or {}).get("ratio_mediana")
    if not isinstance(r, (int, float)) or r <= 0:
        return None
    v = round(max(0.5, min(1.3, r)), 3)
    ctx["ajuste"] = v
    return P, ctx, {"ajuste": v}


def _paute_fuerza(P, ctx, mod, cual):
    bruta, info = mod.get("serieMazarBruta"), mod.get("ajuste_paute") or {}
    f = info.get(cual)
    if not bruta or not isinstance(f, (int, float)):
        return None
    actual = ctx.get("serieMazar") or bruta
    f = max(0.0, min(1.5, float(f)))                       # mismo criterio que el robot: solo donde la lluvia promete más (b > 1)
    serie = [round(1 + (b - 1) * f, 4) if b > 1 else a for a, b in zip(actual, bruta)]
    ctx["serieMazar"] = serie
    return P, ctx, {"serieMazar": serie}


def c_paute_ajuste_completo(P, ctx, mod):
    """El caudal del Paute con el ajuste observado entero (lo que de verdad llegó por cada m³/s que prometía la lluvia)."""
    return _paute_fuerza(P, ctx, mod, "observado")


def c_coca_mitad(P, ctx, mod):
    """Río Coca a medio camino entre la serie del titular y el pronóstico del río real."""
    a, b = ctx.get("serieCoca"), mod.get("serieCocaRio")
    if not a or not b:
        return None
    s = [round((x + y) / 2, 4) for x, y in zip(a, b)]
    ctx["serieCoca"] = s
    return P, ctx, {"serieCoca": s}


def c_otros_rios_planos(P, ctx, mod):
    """Las otras centrales siguen solo al río Coca (sin la serie propia de Pastaza, Zamora y Jubones)."""
    if not ctx.get("otrasRios"):
        return None
    ctx["otrasRios"] = None
    return P, ctx, {"otrasRios": None}


def c_dia_semana_suave(P, ctx, mod):
    """La diferencia de demanda entre días de la semana a la mitad."""
    dd = ctx.get("deltaDia")
    if not dd:
        return None
    v = [round(x * 0.5, 1) for x in dd]
    ctx["deltaDia"] = v
    return P, ctx, {"deltaDia": v}


def c_humedo_completo(P, ctx, mod):
    """Combinación: río Coca real + Paute con el ajuste observado entero."""
    r = c_coca_rio_real(P, ctx, mod)
    if not r:
        return None
    P, ctx, _ = r
    r2 = _paute_fuerza(P, ctx, mod, "observado")
    if not r2:
        return None
    P, ctx, _ = r2
    return P, ctx, {"serieCoca": ctx["serieCoca"], "serieMazar": ctx["serieMazar"]}


def c_cortes_siguen_7d(P, ctx, mod):
    """Los cortes de hoy siguen 7 días más (el esquema a empresas continúa), en vez de valer solo hoy. A 1 día no cambia nada: se mide a 3, 7 y 14 días."""
    plan = list(ctx.get("cutPlan") or [])
    hoy = plan[0] if plan and isinstance(plan[0], (int, float)) else None
    if not hoy:
        return None
    plan = plan + [None] * max(0, 8 - len(plan))
    for d in range(1, 8):
        if plan[d] is None:
            plan[d] = hoy
    ctx["cutPlan"] = plan
    return P, ctx, {"cutPlan": plan}


# ---------- Demanda real del Cenace + clima de la Costa (Luis, 1 nov) ----------
# El titular deduce la demanda de lo que generó Paute en los últimos días (vida media ~3 días), así que tarda 2–3 días en
# notar una baja brusca (lluvia en la Costa, menos aire acondicionado, fin de semana o feriado). El 31 oct supuso Paute
# ~890 MW y fue ~270. Estos candidatos parten de la demanda REAL de las últimas 24 h (Cenace, cada 30 min) y la mueven
# día a día con el pronóstico de Guayaquil (temperatura máxima: 50 MW por °C, el mismo coeficiente del titular; y, en
# una variante, lluvia). Como la memoria de 48 h del titular compensa justamente el sesgo de su Paute, aquí se apaga o
# se reduce (si no, se corregiría dos veces).
def _corte_dia_lab(manual, cut, fecha):
    """Copia de robot.corte_del_dia (el laboratorio no importa robot): registro > plan > cut_dias > cut; 0–700 MW."""
    k = fecha.isoformat()
    v = (manual.get("cortes_registro") or {}).get(k)
    if v is None: v = (manual.get("cortes_plan") or {}).get(k)
    if isinstance(v, (int, float)) and not isinstance(v, bool): return float(max(0, min(700, v)))
    cd = manual.get("cut_dias")
    if isinstance(cd, list) and len(cd) == 7: return float(cut) if cd[(fecha.weekday() + 1) % 7] else 0.0
    return float(cut)


def _patron_demanda():
    """Patrón semanal de la DEMANDA nacional (MW sobre su promedio, 0 = domingo), de los días SIN cortes a empresas
    (balance diario del Cenace antes del 11 oct). Distinto del de Paute (deltaDia): domingo ≈ −350, sábado ≈ −150."""
    from datetime import date as _d
    b = (_leer_json_lab("registro/generacion.json") or {}).get("balance") or {}
    por = {}
    for k, v in b.items():
        if k >= "2026-10-11" or k in ("2026-08-10", "2026-10-09") or not isinstance(v.get("total"), (int, float)): continue   # sin cortes ni feriados
        dem = v["total"] + (v.get("imp_col") or 0) + (v.get("imp_peru") or 0) - (v.get("exp_col") or 0) - (v.get("exp_peru") or 0)
        por.setdefault((_d.fromisoformat(k).weekday() + 1) % 7, []).append(dem)
    if len(por) < 7 or min(len(x) for x in por.values()) < 3: return None
    m = sum(sum(x) / len(x) for x in por.values()) / 7
    return [round(sum(por[i]) / len(por[i]) - m, 1) for i in range(7)]


def _demanda_real(P, ctx, mod, lluvia_mw=0.0, memoria=0.0):
    try:
        from datetime import date as _d
        ts = str(mod.get("_ts") or "")
        if len(ts) < 16: return None
        t0 = ts[:16]                                             # hora local de ESTA corrida (no la de datos.json, que es la anterior)
        f0 = _d.fromisoformat(ts[:10])
        t_ini = (datetime.fromisoformat(t0) - timedelta(hours=72)).isoformat(timespec="minutes")
        pts = (_leer_json_lab("serie_cenace.json") or {}).get("puntos") or {}
        ks = [k for k in sorted(pts) if t_ini < k <= t0 and isinstance(pts[k].get("d"), (int, float))]
        if len(ks) < 96: return None                             # al menos 48 h de datos en las últimas 72 h
        if (datetime.fromisoformat(t0) - datetime.fromisoformat(ks[-1])).total_seconds() > 4 * 3600: return None   # Cenace caído
        pat = _patron_demanda()
        if not pat: return None
        man = (_leer_json_lab("datos.json") or {}).get("manual") or {}
        fer = set((man.get("feriados") or {}).keys())
        efecto = lambda f: pat[0] if f.isoformat() in fer else pat[(f.weekday() + 1) % 7]   # feriado = domingo
        # base: demanda medida (72 h) + los cortes que ya la bajaron − el efecto de cada día (semana y feriados)
        vals = [pts[k]["d"] + _corte_dia_lab(man, P["cut"], _d.fromisoformat(k[:10])) - efecto(_d.fromisoformat(k[:10])) for k in ks]
        dem = round(sum(vals) / len(vals), 1)
        # hacia adelante se usa el patrón del titular (demanda × parte que toma Paute); el patrón completo solo sirve
        # para quitarle a la demanda medida el efecto de cada día
        # pronóstico de Guayaquil por día (Open-Meteo, lo guarda el robot): máxima y lluvia (≥ 2 mm = día lluvioso)
        g = _leer_json_lab("registro/gye_pronostico.json") or {}
        por = {t: (float(mx), (ll or 0) >= 2) for t, mx, ll in zip(g.get("dias") or [], g.get("tmax") or [], g.get("lluvia_mm") or []) if mx is not None}
        dias_v = [k[:10] for k in ks]
        cl = [por[d] for d in dias_v if d in por]
        if len(cl) < len(dias_v) * 0.8: return None
        tb = sum(x[0] for x in cl) / len(cl); lb = sum(1 for x in cl if x[1]) / len(cl)   # clima de la ventana medida
        # Luis 7 dic (titular): el calor/lluvia de cada día va en demandaExtra (MW que se SUMAN a la demanda), no en
        # cutPlan, que queda solo con los cortes anunciados (la portada los muestra como cortes). Misma cuenta que antes:
        # demanda − (corte − extra) = demanda − corte + extra. Se escribe en P/ctx solo al final (revisor 7 dic).
        extra = []
        for k in range(61):
            x = por.get((f0 + timedelta(days=k)).isoformat())
            extra.append(round((50 * (x[0] - tb) - lluvia_mw * (int(x[1]) - lb)) if x else 0.0, 1))   # sin pronóstico: sin ajuste
        P["demanda"] = dem
        ctx["demandaExtra"] = extra
        mem = ctx.get("memoria")
        ctx["memoria"] = [round(v_ * memoria, 3) for v_ in mem] if (mem and memoria) else None
        # Como titular (7 dic): el robot publica dBase equivalente y la memoria (que arma después) escalada con
        # factor_memoria_titular(); modelo.js lee demandaExtra del bloque publicado (configurar).
        return P, ctx, {"demanda": P["demanda"], "demandaExtra": extra}
    except Exception:
        return None


def _leer_json_lab(ruta):
    try:
        with open(ruta, encoding="utf-8") as f: return json.load(f)
    except Exception: return None


def c_demanda_real(P, ctx, mod): return _demanda_real(P, ctx, mod)
def c_demanda_real_mem(P, ctx, mod): return _demanda_real(P, ctx, mod, memoria=0.5)
def c_demanda_real_lluvia(P, ctx, mod): return _demanda_real(P, ctx, mod, lluvia_mw=100.0)


# ---------- Patrón semanal con distintas ventanas del historial de Paute (Luis, 1 nov) ----------
# El titular usa los últimos 91 días de demanda nacional × la parte de Paute. Aquí se prueba el patrón medido directo en
# Paute (Celec Sur 2010–2026) con otras ventanas: 1 año, la misma temporada de años anteriores y todo el historial.
# Cada día se compara con el promedio de su semana centrada (quita la tendencia) y se toma la MEDIANA por día de la
# semana (resiste feriados y paros).
def _patron_paute(filtro, fin):
    try:
        from datetime import date as _d
        h = dict(_leer_json_lab("historial/celec_2010_2022.json") or {}); h.update(_leer_json_lab("historial/celec_diario.json") or {})
        P = {}
        for k, v in h.items():
            try: P[_d.fromisoformat(k)] = ((v.get("maz") or 0) + (v.get("mol") or 0) + (v.get("sop") or 0)) / 24
            except Exception: pass
        por = {}
        for d0 in P:
            if d0 > fin - timedelta(days=4) or not filtro(d0) or P[d0] < 50: continue
            w = [P.get(d0 + timedelta(days=i)) for i in range(-3, 4)]
            if None in w: continue
            por.setdefault((d0.weekday() + 1) % 7, []).append(P[d0] - sum(w) / 7)
        if len(por) < 7 or min(len(x) for x in por.values()) < 8: return None
        med = lambda x: sorted(x)[len(x) // 2]
        pat = [med(por[i]) for i in range(7)]; m = sum(pat) / 7
        return [round(x - m, 1) for x in pat]
    except Exception:
        return None


def _con_patron(P, ctx, mod, filtro_de):
    from datetime import date as _d
    ts = str(mod.get("_ts") or "")
    if len(ts) < 10: return None
    fin = _d.fromisoformat(ts[:10])
    pat = _patron_paute(filtro_de(fin), fin)
    if not pat: return None
    ctx["deltaDia"] = pat
    return P, ctx, {"deltaDia": pat}


def c_patron_1ano(P, ctx, mod): return _con_patron(P, ctx, mod, lambda fin: (lambda d: d >= fin - timedelta(days=365)))
def c_patron_temporada(P, ctx, mod):   # mismos meses (±1) de los 3 años anteriores
    def f(fin):
        meses = {(fin.month - 2) % 12 + 1, fin.month, fin.month % 12 + 1}
        return lambda d: fin.year - 3 <= d.year < fin.year and d.month in meses
    return _con_patron(P, ctx, mod, f)
def c_patron_historico(P, ctx, mod): return _con_patron(P, ctx, mod, lambda fin: (lambda d: True))


# ---------- Cortes medidos (Luis, 1 nov: "habría que ver cuánto fue lo que se cortó a las empresas") ----------
F_CORTE_MED = os.path.join(DIR, "corte_medido.json")


def _clima_gye(desde, hasta):
    """Máxima y lluvia diarias medidas en Guayaquil (Open-Meteo, archivo histórico + últimos días)."""
    import urllib.request
    out = {}
    for url in (f"https://archive-api.open-meteo.com/v1/archive?latitude=-2.19&longitude=-79.89&start_date={desde}&end_date={hasta}"
                "&daily=temperature_2m_max,precipitation_sum&timezone=America%2FGuayaquil",
                "https://api.open-meteo.com/v1/forecast?latitude=-2.19&longitude=-79.89&past_days=10&forecast_days=1"
                "&daily=temperature_2m_max,precipitation_sum&timezone=America%2FGuayaquil"):
        try:
            j = json.loads(urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "DataLab Ec"}), timeout=60).read())
            d = j["daily"]
            for t, tx, pr in zip(d["time"], d["temperature_2m_max"], d["precipitation_sum"]):
                if tx is not None and t not in out: out[t] = (tx, pr or 0.0)
        except Exception:
            pass
    return out


def corte_medido(hoy_txt, tendencia=False):
    """MW que de verdad bajó la demanda nacional en los días con cortes, separado en laborable y fin de semana.
    Regresión con la demanda diaria del Cenace (generación + importación − exportación, generacion.json 'balance'):
    demanda = día de la semana + b·máxima de Guayaquil + c·lluvia (tope 30 mm) [+ tendencia lineal] + g_lab·corte_lab + g_fin·corte_fin.
    Días con corte = manual.cortes_registro > 0 (antes del primer registro, sin cortes). Sin feriados.
    OJO (revisor, 1 nov): los cortes empiezan el 14 oct y la demanda ya venía bajando (~−228 MW/mes antes de los cortes),
    así que "corte" se confunde con la tendencia: sin tendencia ~339 MW, con tendencia ~140 MW. Por eso hay dos
    candidatos (con y sin tendencia) y el laboratorio dirá cuál proyecta mejor. Se recalcula una vez al día (si falla,
    se reintenta en la próxima corrida). "fin" es None si hay menos de 6 días de corte en fin de semana."""
    prev = _leer(F_CORTE_MED, {})
    clave = "tendencia" if tendencia else "simple"
    if prev.get("fecha") == hoy_txt and (prev.get(clave) or {}).get("laborable") is not None: return prev[clave]
    if prev.get("fecha") != hoy_txt: prev = {"fecha": hoy_txt}
    try:
        import numpy as np
        bal = (_leer_json_lab(os.path.join("registro", "generacion.json")) or {}).get("balance") or {}
        man = (_leer_json_lab("datos.json") or {}).get("manual") or {}
        reg = man.get("cortes_registro") or {}
        fer = set((man.get("feriados") or {}).keys()) | FERIADOS_LAB
        primero = min(reg) if reg else "9999"
        dias = sorted(d for d, v in bal.items() if isinstance(v.get("total"), (int, float)) and d not in fer and d < hoy_txt)
        if len(dias) < 30: raise ValueError("pocos días")
        clima = _clima_gye(dias[0], dias[-1])
        t0 = datetime.fromisoformat(dias[0])
        X, y, info = [], [], {"lab": 0, "fin": 0, "sin": 0, "sin_clima": 0}
        for d in dias:
            if d not in clima: info["sin_clima"] += 1; continue
            v = bal[d]
            dem = v["total"] + (v.get("imp_col") or 0) + (v.get("imp_peru") or 0) - (v.get("exp_col") or 0) - (v.get("exp_peru") or 0)
            w = datetime.fromisoformat(d).weekday()   # 0 = lunes
            c = (reg.get(d) or 0) > 0 if d >= primero else False
            fin = w >= 5
            tx, pr = clima[d]
            fila = [1.0 if w == k else 0.0 for k in range(7)] + [tx, min(pr, 30.0)]
            if tendencia: fila.append((datetime.fromisoformat(d) - t0).days / 30.0)
            X.append(fila + [1.0 if (c and not fin) else 0.0, 1.0 if (c and fin) else 0.0])
            y.append(dem)
            info["lab" if (c and not fin) else "fin" if c else "sin"] += 1
        if info["lab"] < 6 or info["sin"] < 15: raise ValueError(f"pocos días con y sin cortes {info}")
        X, y = np.array(X), np.array(y)
        coef, *_ = np.linalg.lstsq(X, y, rcond=None)
        resid = y - X @ coef
        sig = float(np.sqrt((resid ** 2).sum() / max(len(y) - X.shape[1], 1)))
        cov = sig ** 2 * np.linalg.pinv(X.T @ X)
        il, ifn = X.shape[1] - 2, X.shape[1] - 1
        lab = -float(coef[il]); fin = -float(coef[ifn])
        res = {"laborable": round(max(0.0, min(700.0, lab))), "error_laborable": round(float(np.sqrt(cov[il, il]))),
               "fin": (round(max(0.0, min(700.0, fin))) if info["fin"] >= 6 else None),
               "fin_crudo": round(fin), "error_fin": round(float(np.sqrt(cov[ifn, ifn]))),
               "mw_por_grado": round(float(coef[7]), 1), "mw_por_mm_lluvia": round(float(coef[8]), 1),
               "tendencia_mw_mes": (round(float(coef[9]), 1) if tendencia else None),
               "dias": info, "desde": dias[0], "hasta": dias[-1]}
    except Exception as e:
        prev[clave + "_error"] = {"ts": datetime.now().isoformat(timespec="minutes"), "error": str(e)[:150]}
        _escribir(F_CORTE_MED, prev)
        return None   # sin resultado del día: se reintenta en la próxima corrida
    prev[clave] = res; prev.pop(clave + "_error", None)
    _escribir(F_CORTE_MED, prev)
    return res


FERIADOS_LAB = {"2026-08-10", "2026-10-09", "2026-11-02", "2026-11-03"}


def _con_corte_medido(P, ctx, mod, tendencia):
    """En los días con corte del plan (cutPlan), escala los MW por lo medido / valor de siempre (300): laborable o fin de
    semana. Feriados cuentan como fin de semana. Si el fin de semana no tiene estimación (menos de 6 días), ese día queda
    como en el titular. Fuera de los días con corte no cambia nada."""
    plan = list(ctx.get("cutPlan") or [])
    if not any(isinstance(x, (int, float)) and x > 0 for x in plan): return None
    hoy_txt = str(mod.get("_ts") or datetime.now().isoformat())[:10]
    m = corte_medido(hoy_txt, tendencia)
    if not m: return None
    cut = float(P.get("cut") or 300.0) or 300.0
    d0 = mod.get("diaSemana0", 0)   # 0 = domingo (JS), índice 0 = hoy
    fer = list(ctx.get("feriados") or mod.get("feriados") or [])
    for k, x in enumerate(plan):
        if isinstance(x, (int, float)) and x > 0:
            libre = ((d0 + k) % 7 in (0, 6)) or (k < len(fer) and bool(fer[k]))
            est = m["fin"] if libre else m["laborable"]
            if est is None: continue
            plan[k] = round(x * est / cut, 1)
    ctx["cutPlan"] = plan
    return P, ctx, {"cutPlan": plan}


def c_corte_medido(P, ctx, mod): return _con_corte_medido(P, ctx, mod, False)
def c_corte_medido_tend(P, ctx, mod): return _con_corte_medido(P, ctx, mod, True)


def _cand(cid, f, prom, nombre, hip):
    CANDIDATOS[cid] = {"f": f, "promocion": prom, "origen": ("Claude 2026-11-01 (demanda y clima)" if cid.startswith("demanda_real") else "Claude 2026-11-01 (patrón semanal)" if cid.startswith("patron_") else "Claude 2026-11-01 (cortes medidos)" if cid.startswith("corte_medido") else "Claude 2026-10-30 (tanda)"), "nombre": nombre, "hipotesis": hip}


_cand("corrige_error_3", c_corrige_error_3, "luis", "Corrige el error de las 3 últimas", "Si el titular viene fallando en la misma dirección, sumar el caudal que explica el error de las 3 últimas verificaciones a 1 día (apagándose en ~1 día) baja el error a 1 día hacia 5 cm.")
_cand("corrige_error_6", c_corrige_error_6, "luis", "Corrige el error de las 6 últimas", "Igual que la anterior pero con 6 verificaciones: más estable, reacciona más lento.")
_cand("corrige_error_6_lento", c_corrige_error_6_lento, "luis", "Corrige el error (6) y lo arrastra 3 días", "La corrección del error reciente se apaga en ~3 días: debería ayudar también a 3 y 7 días si el sesgo es persistente.")
_cand("sesgo_plazo_50", c_sesgo_plazo_50, "luis", "Quita la mitad del sesgo por plazo", "El titular es pesimista y más a más plazo (−0,13 m a 1 día, −4,2 m a 7); quitar la mitad del sesgo medido mejora 3–14 días sin sobrecorregir.")
_cand("sesgo_plazo_100", c_sesgo_plazo_100, "luis", "Quita todo el sesgo por plazo", "Igual, quitando el sesgo entero: prueba el límite (puede sobrecorregir: el sesgo mezcla verificaciones de versiones anteriores del modelo).")
_cand("autoajuste_completo", c_autoajuste_completo, "auto", "Autoajuste con el valor medido entero", "El autoajuste recortado (0,84) se queda corto frente a lo medido (0,66): usarlo entero reduce el pesimismo de la bajada.")
_cand("paute_ajuste_completo", c_paute_ajuste_completo, "auto", "Paute con el ajuste observado entero", "Llegó 135 % de lo que prometía la lluvia y el titular usa 111 %: con lo observado entero el caudal de entrada se acerca a la realidad.")
_cand("coca_mitad", c_coca_mitad, "auto", "Río Coca a medio camino", "Punto medio entre el titular y el río real: menos riesgo que cambiar todo a la serie del río.")
_cand("otros_rios_planos", c_otros_rios_planos, "auto", "Otras centrales sin su serie propia", "Comprobar si la serie de Pastaza, Zamora y Jubones ayuda o solo mete ruido.")
_cand("dia_semana_suave", c_dia_semana_suave, "auto", "Demanda por día de la semana a la mitad", "El patrón semanal de demanda pesa demasiado en épocas de cortes; a la mitad se acerca más.")
_cand("humedo_completo", c_humedo_completo, "auto", "Río Coca real + Paute observado", "Combinación de los dos cambios que apuntan contra el pesimismo del titular.")
_cand("demanda_real", c_demanda_real, "luis", "Demanda real del Cenace + calor de la Costa", "Partir de la demanda medida en las últimas 72 h, con el patrón semanal de la propia demanda (no de lo que generó Paute en 3 días ni de su patrón) y moverla con la máxima pronosticada de Guayaquil hace que el modelo note al instante las bajas por lluvia, fin de semana o feriado (el 31 oct supuso Paute ~890 MW y fue ~270).")
_cand("demanda_real_mem", c_demanda_real_mem, "luis", "Demanda real + media memoria", "Igual, conservando la mitad de la memoria de 48 h por si la memoria corrige algo más que el sesgo de Paute.")
_cand("demanda_real_lluvia", c_demanda_real_lluvia, "luis", "Demanda real + calor y lluvia en la Costa", "Igual que demanda real, y además un día con lluvia pronosticada en Guayaquil baja ~100 MW la demanda (menos aire acondicionado) frente a uno seco.")
_cand("patron_1ano", c_patron_1ano, "luis", "Patrón semanal de Paute del último año", "Un año de historial suaviza los 3 meses del titular (domingo ≈ −207 MW en vez de −308): menos sensible a una racha de cortes o lluvias.")
_cand("patron_temporada", c_patron_temporada, "luis", "Patrón semanal de la misma temporada", "Los mismos meses de los 3 años anteriores (oct–dic): el uso de Paute cambia con la época de lluvias y sequía (domingo ≈ −147 MW).")
_cand("patron_historico", c_patron_historico, "luis", "Patrón semanal de todo el historial", "Todo el historial de Celec Sur desde 2010 (domingo ≈ −141 MW): el más estable, pero de cuando Paute trabajaba distinto.")
_cand("corte_medido", c_corte_medido, "luis", "Cortes medidos (sin tendencia)", "Los 300 MW fijos por día de corte no son lo medido. Con la demanda real del Cenace, separando día de la semana, calor y lluvia de Guayaquil, el ahorro entre semana sale ~339 MW (±55); el fin de semana se usa recién con 6 días medidos. Puede exagerar si la demanda ya venía bajando por la temporada.")
_cand("corte_medido_tend", c_corte_medido_tend, "luis", "Cortes medidos (con tendencia)", "Igual, pero descontando que la demanda ya venía bajando antes de los cortes (~−228 MW/mes): el ahorro entre semana sale ~140 MW (±55). El laboratorio dirá cuál de las dos lecturas proyecta mejor a Paute.")
_cand("cortes_siguen_7d", c_cortes_siguen_7d, "luis", "Los cortes siguen 7 días", "Si el esquema de cortes a empresas continúa, la demanda baja también los próximos días y Mazar sube más de lo que dice el titular.")


def c_memoria_desde_dia3(P, ctx, mod):
    """Auditor 31 oct (versión corregida de memoria_solo_largo de Gemini, rechazada por el revisor: al poner en 0 la
    memoria de los días 0 y 1 el volumen quitado faltaba para siempre). Aquí la memoria de 48 h no actúa los días 0 y 1
    (a 1 y 2 días = sin_memoria) y ese caudal se devuelve a medias en los días 2 y 3: desde el día 4 la cota acumulada es
    la del titular. Mide si la memoria solo estorba a corto plazo."""
    mem = ctx.get("memoria")
    if not isinstance(mem, list) or not mem:
        return None
    L = len(mem)
    full = [float(mem[min(i, L - 1)] or 0) for i in range(max(L, 5))]   # el último valor se repite igual que en el robot
    quitado = full[0] + full[1]
    full[0] = full[1] = 0.0
    full[2] += quitado / 2; full[3] += quitado / 2
    nueva = [round(x, 2) for x in full]
    ctx["memoria"] = nueva
    return P, ctx, {"memoria": nueva}


def c_sin_memoria_paute_bruto(P, ctx, mod):
    """Auditor 31 oct: combina los dos candidatos que mejor van a 1 día (sin_memoria +44 %, paute_sin_ajuste +12 %,
    1 día medido): solo la corrida de ahora y el caudal del Paute como lo promete la lluvia."""
    s = mod.get("serieMazarBruta")
    if not s:
        return None
    ctx["memoria"] = None
    ctx["serieMazar"] = list(s)
    return P, ctx, {"memoria": None, "serieMazar": list(s)}


def c_memoria_mitad(P, ctx, mod):
    """Gemini 31 oct (aprobado por el auditor y el Claude independiente): la memoria de 48 h a la mitad."""
    mem = ctx.get("memoria")
    if not mem:
        return None
    nueva = [round(float(x) * 0.5, 2) for x in mem]
    ctx["memoria"] = nueva
    return P, ctx, {"memoria": nueva}


CANDIDATOS["memoria_mitad"] = {"f": c_memoria_mitad, "promocion": "luis", "origen": "Gemini 2026-10-31", "nombre": "Memoria de 48 h a la mitad",
                               "hipotesis": "Reducir a la mitad el caudal de corrección de la memoria de 48 h disminuye el error por rezago a 1 día hacia la meta de 5 cm sin perder toda la estabilidad de promediar corridas."}
CANDIDATOS["memoria_desde_dia3"] = {"f": c_memoria_desde_dia3, "promocion": "luis", "origen": "auditor 2026-10-31", "nombre": "Memoria solo desde el día 3",
    "hipotesis": "La memoria de 48 h (hoy +17 m³/s el día 0) mete el rezago que hace que el titular diga de más a 1 día (sesgo +12 cm); quitándola los días 0–1 y devolviendo ese caudal en los días 2–3, el error a 1 día baja como sin_memoria y desde el día 4 la cota es la del titular (no empeora a 7 y 14 días)."}
CANDIDATOS["sin_memoria_paute_bruto"] = {"f": c_sin_memoria_paute_bruto, "promocion": "luis", "origen": "auditor 2026-10-31", "nombre": "Sin memoria + Paute sin ajuste",
    "hipotesis": "Los dos cambios que mejor van a 1 día (sin_memoria y paute_sin_ajuste) suman: el error a 1 día baja más que con cada uno por separado."}


def c_memoria_mitad_coca_real(P, ctx, mod):
    mem = ctx.get("memoria")
    s = mod.get("serieCocaRio")
    if not mem or not s:
        return None
    nueva_mem = [round(float(x) * 0.5, 2) for x in mem]
    nueva_coca = list(s)
    ctx["memoria"] = nueva_mem
    ctx["serieCoca"] = nueva_coca
    return P, ctx, {"memoria": nueva_mem, "serieCoca": nueva_coca}


CANDIDATOS["memoria_mitad_coca_real"] = {"f": c_memoria_mitad_coca_real, "promocion": "luis", "origen": "Gemini 2026-11-04", "nombre": "Media memoria + río Coca real", "hipotesis": "Combinar la reducción a la mitad de la memoria de 48 h (que baja el error por rezago a 1 día) con la serie del río Coca real (que reduce el error a 3 y 5 días) mejora tanto el corto como el mediano plazo frente al titular."}


def c_memoria_mitad_y_sesgo50_largo(P, ctx, mod):
    mem = ctx.get("memoria")
    if not mem:
        return None
    base = [float(x) * 0.5 for x in mem]
    ph = (mod.get("aciertos") or {}).get("por_horizonte") or {}
    pts = [(0, 0.0)]
    for h, v in ph.items():
        if (v.get("n") or 0) >= 30 and v.get("sesgo_m") is not None:
            pts.append((int(h), float(v["sesgo_m"])))
    pts.sort()
    if len(pts) < 3:
        return None
    c = mod.get("curva_mazar") or {"a": 3.6595, "b": 0.12497}
    dvdz = c["a"] + c["b"] * max(0.0, float(ctx["cota"]) - 2115.0)
    k = dvdz / 0.0864
    corr = []
    for d in range(60):
        if d < 1:
            corr.append(0.0)
        else:
            t0 = d
            s0 = pts[-1][1]
            for (h0, v0), (h1, v1) in zip(pts, pts[1:]):
                if t0 <= h1:
                    s0 = v0 + (v1 - v0) * (t0 - h0) / (h1 - h0)
                    break
            t1 = d + 1
            s1 = pts[-1][1]
            for (h0, v0), (h1, v1) in zip(pts, pts[1:]):
                if t1 <= h1:
                    s1 = v0 + (v1 - v0) * (t1 - h0) / (h1 - h0)
                    break
            val = -(s1 - s0) * k * 0.5
            corr.append(max(-80.0, min(80.0, val)))
    n = max(len(base), len(corr))
    out = [round((base[i] if i < len(base) else 0.0) + (corr[i] if i < len(corr) else 0.0), 2) for i in range(n)]
    ctx["memoria"] = out
    return P, ctx, {"memoria": out}


CANDIDATOS["memoria_mitad_y_sesgo50_largo"] = {"f": c_memoria_mitad_y_sesgo50_largo, "promocion": "luis", "origen": "Gemini 2026-11-04", "nombre": "Media memoria + mitad de sesgo desde día 2", "hipotesis": "Reducir la memoria a la mitad en todos los plazos y quitar la mitad del sesgo por plazo únicamente desde el día 2 disminuye el rezago a 1 día sin sobrecorregir mañana y corrige el pesimismo de 3 a 14 días."}


# ---- Segundo auditor Gemini, lote del 4 dic (recogido 17:34; revisado por el auditor Claude el 5 dic con el revisor Claude
# independiente: APROBADO CON CAMBIOS → armados con piezas existentes para heredar el guardia de otrasRios; sin_mem_coca_mitad
# RECHAZADO: con el titular actual (serieCoca = río real) es idéntico a sin_memoria).
def c_sin_mem_otras_sin_coca(P, ctx, mod):
    return _combinar(P, ctx, mod, c_sin_memoria, c_otras_resto_sin_coca)


def c_memoria_25_otras_sin_coca(P, ctx, mod):
    return _combinar(P, ctx, mod, c_memoria_25, c_otras_resto_sin_coca)


CANDIDATOS["sin_mem_otras_sin_coca"] = {"f": c_sin_mem_otras_sin_coca, "promocion": "luis", "origen": "Gemini 2026-12-04",
    "nombre": "Sin memoria + otras sin Coca",
    "hipotesis": "Gemini 4 dic, cifras corregidas por el auditor el 5 dic (marcador 14:00, titular dia_semana_suave_coca_real): "
                 "sin_memoria empata a 1 día (−0,1 %), gana +12,7 % a 7 días y pierde −5,7 % a 14 días; otras_resto_sin_coca "
                 "pierde (−8,2 % a 1 día, −10,5 % a 7). Hipótesis: desacoplar del río Coca a las otras centrales sin serie propia "
                 "frena el optimismo de sin_memoria a 14 días sin perder su ganancia a 7. A 1 día no se espera ganancia "
                 "(espera +0 % a 1 día, +5 % a 7 días)."}
CANDIDATOS["memoria_25_otras_sin_coca"] = {"f": c_memoria_25_otras_sin_coca, "promocion": "luis", "origen": "Gemini 2026-12-04",
    "nombre": "Memoria al 25 % + otras sin Coca",
    "hipotesis": "Gemini 4 dic, corregida por el auditor el 5 dic: memoria al 25 % (pieza memoria_25) + otras centrales sin el "
                 "acople al río Coca (otras_resto_sin_coca). Llegar al 10 % a 1 día es improbable (sin_memoria hoy empata con el "
                 "titular); se mide si amortigua los días 2–3 y 14 frente a sin_mem_otras_sin_coca (espera +0 % a 1 día, +3 % a 7)."}


# Factor de memoria de los candidatos que la tocan (demanda_real*): en el laboratorio reciben ctx con la memoria de 48 h
# ya armada; como titular, aplicar_titular corre ANTES de la memoria, así que el robot la escala después con este factor.
MEMORIA_FACTOR = {"demanda_real_mem": 0.5, "demanda_real": 0.0}


def factor_memoria_titular(aplicados):
    """Producto de los factores de memoria de los promovidos que SÍ se aplicaron en esta corrida (1.0 si ninguno)."""
    f = 1.0
    for cid in aplicados or []:
        if cid in MEMORIA_FACTOR:
            f *= MEMORIA_FACTOR[cid]
    return f


def c_memoria_adaptativa_sesgo(P, ctx, mod):
    mem = ctx.get("memoria")
    if not isinstance(mem, list) or not mem:
        return None
    s1 = (mod.get("aciertos") or {}).get("semana_1d") or {}
    n = s1.get("n")
    sesgo = s1.get("sesgo_m")
    mae = s1.get("error_medio_m")
    if (not isinstance(n, (int, float)) or isinstance(n, bool) or n < 40
            or not isinstance(sesgo, (int, float)) or isinstance(sesgo, bool)
            or not isinstance(mae, (int, float)) or isinstance(mae, bool) or mae <= 0.05):
        return None
    frac_sesgo = min(1.0, abs(float(sesgo)) / float(mae))
    factor = max(0.0, 1.0 - frac_sesgo)
    if factor >= 0.99:
        return None
    if factor <= 0.01:
        ctx["memoria"] = None
        return P, ctx, {"memoria": None}
    nueva = [round(float(x or 0.0) * factor, 2) for x in mem]
    ctx["memoria"] = nueva
    return P, ctx, {"memoria": nueva}


CANDIDATOS["memoria_adaptativa_sesgo"] = {"f": c_memoria_adaptativa_sesgo, "promocion": "luis", "origen": "Gemini 2027-01-01", "nombre": "Memoria modulada por el sesgo semanal", "hipotesis": "Escalar la memoria de 48 h por max(0, 1 − |sesgo_m| / error_medio_m) de la última semana (semana_1d, n ≥ 40) reduce el error medio a 1–3 días al menos 10 % durante rachas con deriva sistemática (optimista o pesimista) sin perder estabilidad cuando el error está centrado."}


def aplicar_titular(P, ctx, mod, log=print):
    """Aplica los candidatos que ya pasaron a titular (laboratorio/titular.json). Sin promovidos no hace nada."""
    tit = _leer(F_TIT, {"promovidos": []})
    hechos = []
    for cid in tit.get("promovidos", []):
        c = CANDIDATOS.get(cid)
        if not c:
            continue
        r = c["f"](P, ctx, mod)
        if r:
            P, ctx, cambios = r
            mod.update(cambios)
            hechos.append(cid)
    if hechos:
        log(f"Laboratorio: titular con {', '.join(hechos)}")
    return P, ctx, hechos


# ---------------------------------------------------------------- corrida
def _copia(x):
    return json.loads(json.dumps(x))


def _ultimo_valor(d):
    return d[sorted(d)[-1]] if d else None


def _rasgos(P, ctx, mod, datos):
    """Variables de la corrida, para ver después cuáles se relacionan con el error."""
    paro = (mod.get("ccs_paro") or {}).get("paro")
    ll = datos.get("lluvia_paute_mm")
    return {"q_mazar": round(float(P.get("qMazar") or 0), 1), "q_coca": round(float(P.get("qCoca") or 0), 1),
            "demanda": round(float(P.get("demanda") or 0)), "corte": round(float(P.get("cut") or 0)),
            "importacion": round(float(P.get("imp") or 0)), "termica": round(float(P.get("therm") or 0)),
            "paro_coca": 1 if paro else 0, "ajuste": round(float(ctx.get("ajuste") or 1), 3),
            "lluvia_paute_mm": (round(float(ll), 1) if isinstance(ll, (int, float)) else None),
            "q_mazar_3d": round(float(P.get("qMazar") or 0) * float((ctx.get("serieMazar") or [1, 1, 1, 1])[3]), 1),
            "hora": int(str(datos.get("fecha", "T00"))[11:13] or 0),
            # escala grande (9 nov): ramal sur de la ZCIT hoy y agua en el aire sobre el Paute (si ya se bajó en esta corrida)
            "zcit_sur_activo": ((_EG.get("zcit_sur") or {}).get(datetime.now().date().isoformat()) or {}).get("activo"),
            "agua_paute": (_EG.get("agua_paute") or {}).get(datetime.now().date().isoformat()),
            "u850_81W": ((_EG.get("u850") or {}).get(datetime.now().date().isoformat()) or {}).get("81W"),
            # Colombia (10 nov): importación de las últimas 6 h y embalses de Colombia (XM), para ver si anuncian el despacho
            "importacion_6h": (lambda v: round(v) if v is not None else None)(_importacion_reciente(6)),
            "colombia_embalse_pct": _ultimo_valor(colombia().get("embalses_pct"))}


def _con_previo(mod, ts):
    """Los aciertos se calculan después del laboratorio: los candidatos que los usan leen los de la corrida anterior
    (datos.json en disco, de hace ~2 h). Devuelve una copia; no cambia el bloque que se publica."""
    m = dict(mod)
    m["_ts"] = ts
    if mod.get("aciertos"):
        return m
    try:
        prev = _leer("datos.json", {}).get("modelo", {}).get("aciertos")
        if prev:
            m["aciertos"] = prev
    except Exception:
        pass
    return m


def correr(P, ctx, par, mod, datos, simular, log=print, base=None):
    """Calcula titular y candidatos con los mismos datos y guarda sus trayectorias. Devuelve el resumen del marcador.
    base = (P, ctx) antes de aplicar los promovidos: se sigue corriendo como 'anterior' para poder revertir."""
    conf = {**CONF_DEF, **_leer(F_CONF, {})}
    if not os.path.exists(F_CONF):
        _escribir(F_CONF, conf)
    ts = datetime.fromisoformat(datos["fecha"]).isoformat(timespec="minutes")
    tray, completa = {}, {}
    d_tit, _ = simular(_copia(P), _copia(ctx), par, horizonte=HORIZ_REGION)
    tray["titular"] = [round(d_tit[h]["cota"], 3) for h in HORIZ]
    completa["titular"] = [round(x["cota"], 2) for x in d_tit]
    tit_ = _leer(F_TIT, {"promovidos": []})
    retirados = _leer(F_RET, {})
    if base and tit_.get("promovidos") and not tit_.get("ex_titular_retirado"):
        try:
            d_ant, _ = simular(_copia(base[0]), _copia(base[1]), par, horizonte=max(HORIZ))
            tray["anterior"] = [round(d_ant[h]["cota"], 3) for h in HORIZ]
        except Exception as e:
            log(f"Laboratorio: anterior falló: {e}")
    mod = _con_previo(mod, ts)
    # factor de Coca Codo de esta corrida (ccs_por_regimen) y cortes de la ventana de Paute del titular (balance_3_laborales, cerebro 11 nov)
    mod["_datos_robot"] = {"ccs_rendimiento": ((datos.get("robot") or {}).get("ccs_rendimiento")),
                           "cortes_semana_medida": ((datos.get("robot") or {}).get("cortes_semana_medida"))}   # factor de Coca Codo de esta corrida (ccs_por_regimen)
    mod["_tit_1d"] = round(d_tit[1]["cota"], 3)
    mod["_tit_qt"] = [round(float(d_tit[k]["qturb"]), 2) for k in range(3)]   # caudal turbinado de Mazar del titular, días 0–2 (base_laboral_lunes)
    mod["_tit_qt15"] = [round(float(d_tit[k]["qturb"]), 2) for k in range(min(_TIT_QT_DIAS, len(d_tit)))]   # días 0–14 (domingo_mazar_minimo, cerebro 17 nov)
    try:   # revisor 19 nov: media de los 4 pasos de 6 h de cada día (qturb de t = k es el instante, no el día); lo usa _fijar_mazar
        d_p, _ = simular(_copia(P), _copia(ctx), par, horizonte=max(_TIT_QT_DIAS, HORIZ_REGION) + 1, pasos=True)
        mod["_tit_qt15_media"] = [round(sum(float(x["qturb"]) for x in d_p if k <= x["t"] < k + 1 - 1e-9) / 4.0, 2) for k in range(_TIT_QT_DIAS)]
        mod["_tit_paute15_media"] = [round(sum(float(x["paute"]) for x in d_p if k <= x["t"] < k + 1 - 1e-9) / 4.0, 1) for k in range(_TIT_QT_DIAS)]   # Paute (MW) medio por día del titular (mazar_proporcion_amaluza_baja, cerebro 24 nov)
    except Exception as e:
        log(f"Laboratorio: turbinado medio del titular no disponible: {e}")
    try:   # auditor 31 dic (memoria_sin_inversion; revisor: try propio): entrada − turbinado medio por día del titular. La entrada no
        # depende de la memoria; el turbinado sí, un poco, por la cota (kmz). Solo pasado/presente de esta corrida.
        mod["_tit_bal_media"] = [round(sum(float(x["qin"]) - float(x["qturb"]) for x in d_p if k <= x["t"] < k + 1 - 1e-9) / 4.0, 2)
                                 for k in range(HORIZ_REGION)]
    except Exception as e:
        log(f"Laboratorio: balance medio del titular no disponible: {e}")
    mod["_tit_qin"] = [round((float(d_tit[k]["qin"]) + float(d_tit[k + 1]["qin"])) / 2, 2) for k in range(3)]   # caudal de entrada medio del titular sin memoria, días 0–2 (entrada_noche_mazar0; revisor: media, no el instante)
    mod["_cota_obs"] = float(ctx["cota"])   # cota observada de la corrida (una pieza previa puede cambiar ctx["cota"], p. ej. embalse_combinado)
    mod["_tit_paute0"] = round(d_tit[0]["paute"], 1)   # Paute del titular en el día 0 (paute_guardian_dia0; revisor: sin mezclar el día 1)
    try: _registrar_desglose(ts, P, ctx, par, d_tit)   # cerebro 13 nov: qué supone el titular día por día (solo registro)
    except Exception as e: log(f"Laboratorio: desglose_7d no se guardó: {e}")
    try: _registrar_entradas(ts, P, ctx, d_tit, mod)   # retador de Mazar 13 dic: entradas de cada corrida (solo registro)
    except Exception as e: log(f"Laboratorio: entradas_por_corrida no se guardó: {e}")
    try: _registrar_domingos(ts)   # cerebro 16 nov: domingos y feriados de Mazar (solo registro)
    except Exception as e: log(f"Laboratorio: domingo_mazar no se guardó: {e}")
    mod["_par"] = par; mod["_fisica"] = datos.get("fisica") or {}   # reparto_reciente: parámetros y balance real de Celec   # cota a 1 día del titular de ESTA corrida (la usan entrada_por_pendiente*)
    for cid, c in CANDIDATOS.items():
        if cid in (tit_.get("promovidos") or []) or cid in retirados:
            continue
        try:
            r = c["f"](_copia(P), _copia(ctx), _copia(mod))
            if not r:
                continue
            par_c = r[1].pop("_par", None) or par          # un candidato puede cambiar un parámetro calibrado (solo en su copia)
            sin_piso = bool(r[1].pop("_usar_cotaV", False))   # sin_piso_2115 (cerebro 26 nov): cota virtual, piso 2.106,66 m
            di, _ = simular(r[0], r[1], par_c, horizonte=HORIZ_REGION)
            cot = (lambda x: max(2106.66, float(x["cotaV"]))) if sin_piso else (lambda x: x["cota"])
            tray[cid] = [round(cot(di[h]), 3) for h in HORIZ]
            completa[cid] = [round(cot(x), 2) for x in di]
        except Exception as e:
            log(f"Laboratorio: {cid} falló: {e}")
    try: _registrar_piso_censurado(ts, tray, log)   # cerebro 26 nov: verificaciones censuradas por el piso de 2.115 m (solo registro)
    except Exception as e: log(f"Laboratorio: piso_censurado no se guardó: {e}")
    try: _registrar_fecha_critica(ts, completa)   # cerebro 17 nov: días a 2.116/2.115 m por candidato del Coca (solo registro)
    except Exception as e: log(f"Laboratorio: fecha_critica no se guardó: {e}")
    try: _registrar_escenarios_bloque(ts, P, ctx, par, log)   # cerebro 27 nov: fecha de 2.116/2.115 con 8,5/12,5/18 h de bloque (solo registro)
    except Exception as e: log(f"Laboratorio: escenarios_bloque no se guardó: {e}")
    try: _registrar_escenarios_bloque(ts, P, ctx, par, log, archivo=F_ESC_BLOQUE_V2, horas_esc=_ESC_HORAS_V2, v2=True)   # cerebro 28 nov: + 0 y 5 h
    except Exception as e: log(f"Laboratorio: escenarios_bloque_v2 no se guardó: {e}")
    try: _registrar_freno_rezago(log)   # cerebro 29 nov: subida prometida vs llegada con 0/1/2 días de rezago (solo registro)
    except Exception as e: log(f"Laboratorio: freno_rezago no se guardó: {e}")
    try: _registrar_amaluza_area(par, log)   # cerebro 29 nov: área implícita diaria de Amaluza (solo registro)
    except Exception as e: log(f"Laboratorio: amaluza_area no se guardó: {e}")
    try: _registrar_hueco_piso(ts, d_tit, mod, log)   # cerebro 30 nov: Paute que el titular deja de generar en el piso de 2.115 m (solo registro)
    except Exception as e: log(f"Laboratorio: hueco_al_piso no se guardó: {e}")
    try: _registrar_operacion_bajo_2116(ts, log)   # cerebro 1 dic: ficha de operación bajo 2.116 m (solo registro)
    except Exception as e: log(f"Laboratorio: operacion_bajo_2116 no se guardó: {e}")
    try: _registrar_desglose_real(ts, log)   # cerebro 2 dic: desglose del titular a 1/3/7 días vs lo medido (solo registro)
    except Exception as e: log(f"Laboratorio: desglose_vs_real no se guardó: {e}")
    try: _registrar_region_proyeccion(ts, d_tit, mod, ctx["cota"], log, par)   # Luis 2 dic (luis_20261202): región de proyección (solo registro)
    except Exception as e: log(f"Laboratorio: region_proyeccion no se guardó: {e}")
    try: _registrar_balance_crecida(ts, par, log)   # cerebro 3 dic: residuo del balance de Celec con la conversión del modelo (solo registro)
    except Exception as e: log(f"Laboratorio: balance_crecida no se guardó: {e}")
    try: _registrar_lluvia_hasta_corrida(ts, log)   # cerebro e investigador 6 dic: lluvia de las 6/12 h ya cerradas en el Paute (solo registro)
    except Exception as e: log(f"Laboratorio: lluvia_hasta_corrida no se guardó: {e}")
    try: _registrar_ciclo_noche_dia(ts, log)   # cerebro 8 dic: exceso de la madrugada frente al caudal diario (solo registro)
    except Exception as e: log(f"Laboratorio: ciclo_noche_dia no se guardó: {e}")
    try: _registrar_reparto_amaluza_dia(ts, par, log)   # cerebro 17 dic: salida de Mazar por balance − modelo, junto a Amaluza (solo registro)
    except Exception as e: log(f"Laboratorio: reparto_amaluza_dia no se guardó: {e}")
    try: _registrar_molino_vivo_24h(ts, log)   # investigador 18 dic: Molino+Sopladora de 24 h vs su mediana, y Mazar del día siguiente (solo registro)
    except Exception as e: log(f"Laboratorio: molino_vivo_24h no se guardó: {e}")
    try: _registrar_promesa_lluvia_moderada(ts, log)   # cerebro 19 dic: lluvia moderada prometida tras una recesión (solo registro)
    except Exception as e: log(f"Laboratorio: promesa_lluvia_moderada no se guardó: {e}")
    try: _registrar_coca_desplaza_paute(ts, log)   # cerebro 20 dic: crecida del Coca que desplaza al Paute (solo registro)
    except Exception as e: log(f"Laboratorio: coca_desplaza_paute no se guardó: {e}")
    try: _registrar_lluvia_coca_pron(ts, log)   # investigador 20 dic: archivo del pronóstico de lluvia del Coca (solo registro)
    except Exception as e: log(f"Laboratorio: lluvia_coca_pron no se guardó: {e}")
    try: _registrar_feriado_mazar(ts, log)   # cerebro 22 dic: Mazar y complejo Paute del titular en Navidad y Año Nuevo vs Celec (solo registro)
    except Exception as e: log(f"Laboratorio: feriado_mazar no se guardó: {e}")
    try: _registrar_feriado_3d(ts, par, log)   # cerebro 27 dic: víspera, feriado y día siguiente, titular vs Celec (solo registro)
    except Exception as e: log(f"Laboratorio: feriado_3d no se guardó: {e}")
    try: _registrar_amaluza_llenado(ts, par, log)   # cerebro 26 dic: Amaluza que se llena con Molino parado y Mazar del titular (solo registro)
    except Exception as e: log(f"Laboratorio: amaluza_llenado no se guardó: {e}")
    try: _registrar_paro_ccs_paute(ts, mod, log)   # cerebro 23 dic: días con paro de Coca Codo, cuánto cubrió el Paute y Mazar Celec (solo registro)
    except Exception as e: log(f"Laboratorio: paro_ccs_paute no se guardó: {e}")
    try: _registrar_promesa_lluvia_fuerte(ts, log)   # cerebro 25 dic: lluvia fuerte prometida en los días 3–5 (solo registro)
    except Exception as e: log(f"Laboratorio: promesa_lluvia_fuerte_d3a5 no se guardó: {e}")
    try: _registrar_sin_lluvia_salida_24h(ts, ctx, par, mod, log, d_tit)   # cerebro 25 dic: días a 2.116 sin lluvia con la salida de 24 h (solo registro)
    except Exception as e: log(f"Laboratorio: sin_lluvia_salida_24h no se guardó: {e}")
    reg = _leer(F_PRED, {"corridas": []})
    reg["corridas"] = [x for x in reg["corridas"] if x["ts"] != ts] + [
        {"ts": ts, "cota": datos["cota"], "tray": tray, "rasgos": _rasgos(P, ctx, mod, datos)}]
    lim = (datetime.fromisoformat(ts) - timedelta(days=40)).isoformat()
    reg["corridas"] = sorted([x for x in reg["corridas"] if x["ts"] >= lim], key=lambda x: x["ts"])
    _escribir(F_PRED, reg, compacto=True)
    try: _registrar_bloque_fijo_lectura(ts, reg, log)   # cerebro 25 dic: lectura condicionada de mazar_bloque_fijo (solo registro)
    except Exception as e: log(f"Laboratorio: bloque_fijo_lectura no se guardó: {e}")
    marc = marcador(reg, conf, ts)
    _retirar(marc, ts, log)
    try: _registrar_por_regimen(reg, conf, ts, log)   # cerebro 7 dic: mejora de cada candidato en días con y sin cambio de caudal (solo registro)
    except Exception as e: log(f"Laboratorio: marcador_por_regimen no se guardó: {e}")
    marc["ultima_corrida"] = {"ts": ts, "cota": datos["cota"], "trayectorias": completa}   # para la región de proyección de los mejores
    _escribir(F_MARC, marc)
    return marc


def _reales(reg):
    """Cota real de Celec en cada corrida (la del laboratorio y, para los primeros días, registro/predicciones.json)."""
    real = {}
    for x in _leer(os.path.join("registro", "predicciones.json"), []):
        if x.get("ts") and isinstance(x.get("cota"), (int, float)):
            real[x["ts"]] = float(x["cota"])
    for x in reg["corridas"]:
        real[x["ts"]] = float(x["cota"])
    return real


def _spearman(xs, ys):
    n = len(xs)
    if n < 8:
        return None
    def rango(v):
        o = sorted(range(n), key=lambda i: v[i]); r = [0.0] * n; i = 0
        while i < n:
            j = i
            while j + 1 < n and v[o[j + 1]] == v[o[i]]:
                j += 1
            for k in range(i, j + 1):
                r[o[k]] = (i + j) / 2.0
            i = j + 1
        return r
    rx, ry = rango(xs), rango(ys)
    mx, my = sum(rx) / n, sum(ry) / n
    sxy = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    sx = math.sqrt(sum((a - mx) ** 2 for a in rx)); sy = math.sqrt(sum((b - my) ** 2 for b in ry))
    return round(sxy / (sx * sy), 2) if sx > 0 and sy > 0 else None


def marcador(reg, conf, ts_ahora):
    real = _reales(reg)
    t_ahora = datetime.fromisoformat(ts_ahora)
    desde_corto = t_ahora - timedelta(days=conf["ventana_dias"])                     # 1 a 5 días
    desde_largo = t_ahora - timedelta(days=conf.get("ventana_largo_dias", 14))       # 7, 10 y 14 días
    err = {}            # err[modelo][h] = [(fecha_objetivo, |error|, error)]
    mov = {}            # mov[modelo][h] = [(movimiento real, movimiento predicho)] desde la cota de la corrida (análisis)
    pares = {}          # pares[modelo][h] = [(|error modelo|, |error titular|)] en las MISMAS corridas
    casos_imp = []      # (rasgos, error del titular a 1 día)
    for x in reg["corridas"]:
        t0 = datetime.fromisoformat(x["ts"])
        for i, h in enumerate(HORIZ):
            obj = (t0 + timedelta(days=h)).isoformat(timespec="minutes")
            if obj not in real or datetime.fromisoformat(obj) < (desde_largo if h >= 7 else desde_corto):
                continue
            et = x["tray"]["titular"][i] - real[obj] if "titular" in x["tray"] else None
            for m, tr in x["tray"].items():
                e = tr[i] - real[obj]
                err.setdefault(m, {}).setdefault(h, []).append((obj[:10], abs(e), e))
                if x.get("cota") is not None:
                    mov.setdefault(m, {}).setdefault(h, []).append((real[obj] - x["cota"], tr[i] - x["cota"]))
                if m != "titular" and et is not None:
                    pares.setdefault(m, {}).setdefault(h, []).append((abs(e), abs(et)))
            if h == 1 and "titular" in x["tray"]:
                casos_imp.append((x.get("rasgos") or {}, x["tray"]["titular"][i] - real[obj]))
    res = {"actualizado": ts_ahora, "ventana_dias": conf["ventana_dias"], "modelos": {}}
    for m, porh in err.items():
        res["modelos"][m] = {str(h): {"n": len(v), "dias": len({d for d, _, _ in v}),
                                      "error_medio_m": round(sum(a for _, a, _ in v) / len(v), 3),
                                      "sesgo_m": round(sum(e for _, _, e in v) / len(v), 3),
                                      "mediana_m": round(sorted(a for _, a, _ in v)[len(v) // 2], 3)} for h, v in sorted(porh.items())}
        for h, v in porh.items():   # análisis de aciertos (Luis, 31 oct): tramos acumulados, p90, dirección, eficiencia
            ab = sorted(round(a, 2) for _, a, _ in v); mv = (mov.get(m) or {}).get(h) or []
            st_h = res["modelos"][m][str(h)]
            st_h["hasta"] = {str(c): sum(1 for a in ab if a <= c / 100 + 1e-9) for c in (5, 10, 15, 20, 30, 40)}
            st_h["p90_m"] = ab[min(len(ab) - 1, int(0.9 * len(ab)))]
            if mv:
                # dirección: solo días en que Mazar de verdad se movió (≥ 1 cm); un pronóstico de "queda igual" (< 1 cm) no acierta
                dv = [(r_, p_) for r_, p_ in mv if abs(r_) >= 0.01 - 1e-9]
                if dv: st_h["direccion"] = round(sum(1 for r_, p_ in dv if abs(p_) >= 0.01 - 1e-9 and (r_ > 0) == (p_ > 0)) / len(dv), 3)
                st_h["persistencia_m"] = round(sum(abs(r_) for r_, _ in mv) / len(mv), 3)
        if m in CANDIDATOS:
            res["modelos"][m]["_info"] = {k: CANDIDATOS[m][k] for k in ("hipotesis", "origen", "promocion")}
    # veredicto de cada candidato frente al titular, comparando SOLO las corridas en que corrieron los dos
    primera = {}
    for x in reg["corridas"]:
        for m in x["tray"]:
            primera.setdefault(m, x["ts"])
    ver = {}
    def rel(m, h):
        pp = (pares.get(m) or {}).get(h) or []
        if not pp: return None
        sm, st_ = sum(a for a, _ in pp), sum(b for _, b in pp)
        return 1 - sm / st_ if st_ > 0 else 0.0
    for m, v in res["modelos"].items():
        if m == "titular":
            continue
        a1 = v.get("1")
        mejora = rel(m, 1)
        if not a1 or mejora is None:
            ver[m] = {"estado": "sin datos"}; continue
        def peor(h, tol):
            r = rel(m, int(h))
            return bool(r is not None and r < -tol)
        def dias_h(h):
            return (v.get(str(h)) or {}).get("dias", 0)
        suficiente = a1["dias"] >= conf["dias_min"] and a1["n"] >= conf["casos_min"]
        # Luis, 1 ene 2027: la entrada pide mejorar también a 3, 7 y 14 días; el ex titular ("anterior") vuelve con la regla de antes
        entra = m != "anterior"
        e_min, e_dias = conf.get("entrada_min") or CONF_DEF["entrada_min"], conf.get("entrada_dias_min") or CONF_DEF["entrada_dias_min"]
        if entra:
            largo_ok = all(dias_h(h) >= d and rel(m, int(h)) is not None for h, d in e_dias.items())
        else:
            largo_ok = dias_h(7) >= conf.get("dias_min_7d", 5) and dias_h(14) >= conf.get("dias_min_14d", 5)
        if mejora <= -conf["mejora_min"] and suficiente:
            estado = "pierde"
        elif not suficiente:
            estado = "midiendo"
        elif mejora < conf["mejora_min"]:
            estado = "empate"
        elif peor("3", conf["tolerancia_3d"]) or peor("7", conf["tolerancia_7d"]) or peor("14", conf.get("tolerancia_14d", 0.05)):
            estado = "empeora a largo plazo"
        elif not largo_ok:
            estado = "esperando 7 y 14 días"
        elif entra and any((rel(m, int(h)) if rel(m, int(h)) is not None else -1) < x for h, x in e_min.items()):
            estado = "mejora poco a largo plazo"
        else:
            estado = "listo"
        med = a1.get("mediana_m")
        nivel = None if med is None else ("objetivo" if med * 100 <= conf.get("objetivo_cm", 5) else "posible" if med * 100 <= conf.get("posible_cm", 7) else "lejos")
        ver[m] = {"estado": estado, "mejora_1d": round(mejora, 3), "dias": a1["dias"], "casos": a1["n"],
                  "falta_dias": max(0, conf["dias_min"] - a1["dias"]), "mediana_1d_m": med, "nivel": nivel,
                  "mejora_7d": None if rel(m, 7) is None else round(rel(m, 7), 3), "mejora_14d": None if rel(m, 14) is None else round(rel(m, 14), 3),
                  "dias_7d": dias_h(7), "dias_14d": dias_h(14)}
        # permanencia (Luis, 8 nov): ≥ 1 % mejor que el titular en algún plazo
        mejor_en = [h for h in HORIZ if len((pares.get(m) or {}).get(h) or []) >= conf.get("retiro_casos_plazo", 5)
                    and (rel(m, h) or 0) >= conf.get("retiro_mejora_min", 0.01)]
        edad = (t_ahora - datetime.fromisoformat(primera[m])).total_seconds() / 86400 if m in primera else 0
        ver[m]["mejor_en"] = mejor_en
        ver[m]["edad_dias"] = round(edad, 1)
        ver[m]["retiro"] = bool(edad >= conf.get("retiro_edad_dias", 14) and a1["dias"] >= conf.get("retiro_dias_min", 7) and not mejor_en)
    res["veredicto"] = ver
    t1 = (res["modelos"].get("titular") or {}).get("1") or {}
    if t1.get("mediana_m") is not None:
        mt = t1["mediana_m"] * 100
        res["titular_nivel"] = {"mediana_1d_cm": round(mt, 1), "nivel": "objetivo" if mt <= conf.get("objetivo_cm", 5) else "posible" if mt <= conf.get("posible_cm", 7) else "lejos"}
    # importancia de variables: qué tanto se relaciona cada una con el error del titular a 1 día
    imp = {}
    if len(casos_imp) >= 8:
        claves = sorted({k for r, _ in casos_imp for k, v in r.items() if isinstance(v, (int, float))})
        for k in claves:
            par_ = [(r[k], e) for r, e in casos_imp if isinstance(r.get(k), (int, float))]
            if len(par_) < 8 or len({a for a, _ in par_}) < 3:
                continue
            xs = [a for a, _ in par_]
            imp[k] = {"con_error": _spearman(xs, [e for _, e in par_]),
                      "con_error_abs": _spearman(xs, [abs(e) for _, e in par_]), "n": len(par_)}
        imp = dict(sorted(imp.items(), key=lambda kv: -abs(kv[1]["con_error_abs"] or 0)))
    res["importancia_1d"] = imp
    res["config"] = conf
    res["candidatos"] = {k: {kk: c[kk] for kk in ("hipotesis", "origen", "promocion", "nombre") if kk in c} for k, c in CANDIDATOS.items()}
    res["corridas_registradas"] = len(reg["corridas"])
    return res


def _retirar(marc, ts, log=print):
    """Regla de permanencia (Luis, 8 nov): retira los candidatos marcados `retiro` en el veredicto (y el ex titular)."""
    ret = _leer(F_RET, {})
    nuevos = []
    for m, v in (marc.get("veredicto") or {}).items():
        if not v.get("retiro"):
            continue
        info = {"fecha": ts, "edad_dias": v.get("edad_dias"), "mejora_1d": v.get("mejora_1d"), "mejora_7d": v.get("mejora_7d"),
                "mejora_14d": v.get("mejora_14d"), "motivo": "14 días en sombra sin ningún plazo ≥ 1 % mejor que el titular"}
        if m == "anterior":
            tit = _leer(F_TIT, {"promovidos": []})
            if not tit.get("ex_titular_retirado"):
                tit["ex_titular_retirado"] = ts; _escribir(F_TIT, tit); nuevos.append("ex titular")
        elif m in CANDIDATOS and m not in ret:
            ret[m] = dict(info, nombre=CANDIDATOS[m].get("nombre"), origen=CANDIDATOS[m].get("origen")); nuevos.append(m)
    if nuevos:
        _escribir(F_RET, ret)
        hist = _leer(F_HIST, [])
        hist.append({"ts": ts, "accion": "retirados", "modelos": nuevos})
        _escribir(F_HIST, hist)
        log("Laboratorio: retirados por la regla de permanencia: " + ", ".join(nuevos))
    marc["retirados"] = sorted(ret)
    # Auditor 14 nov (detector de Gemini): los retirados ya no corren, pero el marcador los sigue calificando con sus
    # corridas viejas y salían como "empate" en el robot. Se marcan "retirado" (así tampoco puede promoverlos promover()).
    for m in ret:
        if m in (marc.get("veredicto") or {}):
            marc["veredicto"][m]["estado"] = "retirado"


def promover(marc, conf, log=print):
    """Reemplazo automático (solo si config.promocion_automatica = true). Devuelve el aviso para Luis o None.
    También revierte: si el titular anterior vuelve a ganar (con la regla de antes, sin las mejoras de `entrada_min`) durante `revertir_dias`, se deshace el
    último reemplazo."""
    if not conf.get("promocion_automatica") or marc["actualizado"][:10] < conf.get("activar_desde", ""):
        return None
    tit = _leer(F_TIT, {"promovidos": []})
    va = (marc.get("veredicto") or {}).get("anterior")
    rv = tit.get("revertido_ts")
    reciente = bool(rv) and (datetime.fromisoformat(marc["actualizado"]) - datetime.fromisoformat(rv)).days < 14
    if tit.get("promovidos") and va and va.get("estado") == "listo" and not reciente:   # Luis 1 ene 2027: el ex titular vuelve con la regla de antes, no con la de entrada
        m = tit["promovidos"].pop()
        tit["revertido_ts"] = marc["actualizado"]   # revisor 7 dic: 'anterior' es el modelo sin NINGÚN promovido; no deshacer dos seguidos
        _escribir(F_TIT, tit)
        hist = _leer(F_HIST, [])
        hist.append({"ts": marc["actualizado"], "accion": "revertido", "modelo": m, "mejora_anterior_1d": va["mejora_1d"]})
        _escribir(F_HIST, hist)
        aviso = f"Laboratorio: se revierte {m}; el modelo anterior acierta {round(va['mejora_1d'] * 100)} % más a 1 día"
        log(aviso)
        return aviso
    listos = [(m, v) for m, v in (marc.get("veredicto") or {}).items()
              if v.get("estado") == "listo" and m in CANDIDATOS and CANDIDATOS[m]["promocion"] == "auto"]
    if not listos:
        return None
    m, v = max(listos, key=lambda kv: kv[1]["mejora_1d"])
    if m in tit["promovidos"]:
        return None
    tit["promovidos"].append(m)
    tit["desde"] = marc["actualizado"]
    tit.pop("ex_titular_retirado", None)   # el titular reemplazado queda como ex titular en sombra (14 días + permanencia)
    _escribir(F_TIT, tit)
    hist = _leer(F_HIST, [])
    hist.append({"ts": marc["actualizado"], "accion": "promovido", "modelo": m, "mejora_1d": v["mejora_1d"],
                 "dias": v["dias"], "casos": v["casos"]})
    _escribir(F_HIST, hist)
    aviso = f"Laboratorio: {m} pasa a titular (acierta {round(v['mejora_1d'] * 100)} % más a 1 día en {v['dias']} días)"
    log(aviso)
    return aviso


# ---------------------------------------------------------------- auditor Claude 30 oct (14:36): combinaciones
# Lo que se ve en aciertos al 30 oct: a 1 día el titular viene diciendo de menos varias corridas seguidas (−0,74 … −0,26 m)
# y a 5–10 días es mucho peor que "la cota no cambia" (semana: 2,41 m vs 1,22 a 5 días; 4,39 vs 1,14 a 7 días). Dos
# mecanismos de la tanda atacan cada cosa por separado; aquí se prueban juntos, sin contar dos veces el primer día.

def c_corrige_y_sesgo(P, ctx, mod):
    """Corrección del error de las 3 últimas verificaciones (día 0, se apaga en ~1 día) + media corrección del sesgo
    por plazo solo desde el día 1 (así el primer día no se corrige dos veces). Estricta: si falta una de las dos, no corre."""
    r = _corr_error(P, ctx, mod, 3, 1.0)
    if not r:
        return None
    P, ctx, _ = r
    r2 = _sesgo_plazo(P, ctx, mod, 0.5, desde=1)
    if not r2:
        return None
    P, ctx, _ = r2
    return P, ctx, {"memoria": ctx["memoria"]}


def c_ajustes_completos(P, ctx, mod):
    """Autoajuste con el valor medido entero + Paute con el ajuste observado entero (los dos ajustes que el robot ya
    calcula y publica, sin recortar). Estricta: si falta uno, no corre."""
    r = c_autoajuste_completo(P, ctx, mod)
    if not r:
        return None
    P, ctx, _ = r
    r2 = _paute_fuerza(P, ctx, mod, "observado")
    if not r2:
        return None
    P, ctx, _ = r2
    return P, ctx, {"ajuste": ctx["ajuste"], "serieMazar": ctx["serieMazar"]}


def _cand_auditor(cid, f, prom, nombre, hip):
    CANDIDATOS[cid] = {"f": f, "promocion": prom, "origen": "auditor 2026-10-30", "nombre": nombre, "hipotesis": hip}


_cand_auditor("corrige_y_sesgo", c_corrige_y_sesgo, "luis", "Corrige el error reciente y el sesgo largo",
              "Corregir el error de las 3 últimas verificaciones en el primer día y la mitad del sesgo por plazo desde el día 1 "
              "baja el error a 1 día hacia 5 cm y además mejora 7 y 14 días (cada mecanismo solo arregla una de las dos cosas).")
_cand_auditor("ajustes_completos", c_ajustes_completos, "auto", "Autoajuste y Paute sin recortar",
              "Usar enteros los dos ajustes medidos (autoajuste 0,66 en vez de 0,84 y Paute 135 % en vez de 111 %) quita el "
              "pesimismo de la bajada y de la entrada a la vez; si solo uno ayuda, se verá contra autoajuste_completo y paute_ajuste_completo.")


# ---------------------------------------------------------------- auditor Claude 1 nov (14:36): el sesgo por plazo
# Marcador al 1 nov (2 días medidos a 1 día): el titular vuelve a decir DE MENOS (sesgo −0,35 m; la cota subió 1,33 m
# en 24 h y predijo +0,38) y el mejor es sesgo_plazo_100 (+20 %), luego sesgo_plazo_50 (+11 %). El sesgo que usan mezcla
# verificaciones de versiones viejas del modelo (−0,15 m a 1 día con todo; −0,31 solo desde el modelo corregido del
# 28 oct 20:00). Tres variantes del mecanismo que va ganando, distintas entre sí:

VER_DESDE = "2026-10-28T20:00"   # verificaciones solo de corridas con el modelo corregido (CONTEXTO §4)


def _sesgo_reciente(mod, n_min=10):
    """Sesgo medio (predicho − real, m) por plazo, solo con verificaciones de corridas desde VER_DESDE cuyo objetivo
    ya pasó (obj_ts ≤ hora de esta corrida): sin datos del futuro. Devuelve {h: sesgo} con plazos de ≥ n_min casos."""
    ver = _leer_json_lab(os.path.join("registro", "verificacion.json"))
    if not isinstance(ver, list):
        return {}
    if not mod.get("_ts"):
        return {}            # sin la hora de la corrida no se puede asegurar que no hay datos del futuro (revisor)
    ahora = str(mod["_ts"])[:16]
    por, dias = {}, {}
    for x in ver:
        try:
            if str(x["pred_ts"])[:16] >= VER_DESDE and str(x["obj_ts"])[:16] <= ahora and isinstance(x.get("err"), (int, float)):
                por.setdefault(int(x["h"]), []).append(float(x["err"]))
                dias.setdefault(int(x["h"]), set()).add(str(x["pred_ts"])[:10])
        except Exception:
            continue
    return {h: sum(v) / len(v) for h, v in por.items() if len(v) >= n_min and len(dias.get(h, ())) >= 2}


def c_sesgo_plazo_reciente(P, ctx, mod):
    """Como sesgo_plazo_100, pero con el sesgo medido solo desde el modelo corregido (plazos con ≥ 10 casos; más allá
    del último plazo medido no se corrige nada más: la corrección acumulada se queda donde está)."""
    s_h = _sesgo_reciente(mod)
    if len(s_h) < 2:
        return None
    m2 = dict(mod)
    m2["aciertos"] = {"por_horizonte": {str(h): {"n": 30, "sesgo_m": v} for h, v in s_h.items()}}
    return _sesgo_plazo(P, ctx, m2, 1.0)


def c_sesgo_y_error6(P, ctx, mod):
    """Error de las 6 últimas verificaciones a 1 día en el día 0 (se apaga en ~1 día) + sesgo por plazo ENTERO desde
    el día 1 (sin corregir dos veces el primer día). Estricta: si falta una de las dos, no corre."""
    r = _corr_error(P, ctx, mod, 6, 1.0)
    if not r:
        return None
    P, ctx, _ = r
    r2 = _sesgo_plazo(P, ctx, mod, 1.0, desde=1)
    if not r2:
        return None
    P, ctx, _ = r2
    return P, ctx, {"memoria": ctx["memoria"]}


def c_ajustes_y_sesgo50(P, ctx, mod):
    """ajustes_completos (autoajuste y Paute sin recortar: atacan la causa física) + la mitad del sesgo por plazo
    (lo que quede). Estricta: si falta una pieza, no corre."""
    r = c_ajustes_completos(P, ctx, mod)
    if not r:
        return None
    P, ctx, cm = r
    r2 = _sesgo_plazo(P, ctx, mod, 0.5)
    if not r2:
        return None
    P, ctx, _ = r2
    return P, ctx, {**cm, "memoria": ctx["memoria"]}


def _cand_1nov(cid, f, nombre, hip, origen="auditor 2026-11-01"):
    CANDIDATOS[cid] = {"f": f, "promocion": "luis", "origen": origen, "nombre": nombre, "hipotesis": hip}


_cand_1nov("sesgo_plazo_reciente", c_sesgo_plazo_reciente, "Sesgo por plazo solo del modelo corregido",
           "El sesgo por plazo con todas las verificaciones mezcla versiones viejas del modelo (−0,15 m a 1 día); medido solo "
           "desde el modelo corregido del 28 oct es −0,31 m a 1 día y −1,24 a 3. Quitar ese sesgo reciente entero baja el "
           "error a 1 y 3 días más que sesgo_plazo_100 y, como no extrapola más allá de lo medido, no sobrecorrige a 7–14 días. "
           "Ojo: la ventana crece desde el 28 oct, así que los plazos de 5–14 días se irán sumando a medida que lleguen a 10 casos de ≥ 2 días.")
_cand_1nov("sesgo_y_error6", c_sesgo_y_error6, "Error de las 6 últimas + sesgo entero",
           "Las dos correcciones que van mejor por separado (sesgo_plazo_100 +20 % y corrige_error_6 +1 % a 1 día) juntas, sin "
           "contar dos veces el primer día (el sesgo empieza el día 1; la cola del error aún suma ~13 m³/s ese día): el error reciente arregla mañana y el sesgo entero los días 2–14.",
           origen="idea de Gemini 2026-11-01 (respuesta cortada), armada por el auditor")
_cand_1nov("ajustes_y_sesgo50", c_ajustes_y_sesgo50, "Ajustes sin recortar + mitad del sesgo",
           "Si parte del pesimismo es físico (autoajuste y Paute recortados), corregirlo en la causa (ajustes_completos) y "
           "quitar además la mitad del sesgo medido del titular acierta como sesgo_plazo_100 a 1 día sin sobrecorregir a 7 y 14 días.")


# ---------- Auditor 2 nov: 3 propuestas de Gemini (frenadas por la validación automática solo por usar una función
# interna o lambda, no por riesgo; armadas aquí con los mismos ayudantes) + 2 hipótesis del auditor. Todas "luis":
# cambian la metodología (memoria/corrección por error o sesgo, o la demanda).
# Marcador al 2 nov 13:00 (3 días, 27 casos a 1 día): titular mediana 44 cm ("lejos"), sesgo −0,45 m a 1 día; la cota
# subió +1,09 m en 24 h y el error a 1 día se fue cerrando (−0,70 → −0,05 → +0,06 m en las últimas corridas).

def _corr_error_pesos(P, ctx, mod, pesos, tau):
    """Como _corr_error, pero promedio PONDERADO de las últimas len(pesos) verificaciones a 1 día (la última pesa
    pesos[-1]): sigue antes el giro del error cuando la racha ya se está cerrando."""
    ac = mod.get("aciertos") or {}
    rec = [x for x in (ac.get("recientes_1d") or []) if isinstance(x.get("err"), (int, float)) and x.get("obj_ts")]
    k = len(pesos)
    if len(rec) < k:
        return None
    rec = sorted(rec, key=_obj_ts)[-k:]
    try:
        hoy = datetime.fromisoformat(str(mod.get("_ts") or rec[-1]["obj_ts"]))
        dif = (hoy - datetime.fromisoformat(rec[-1]["obj_ts"])).total_seconds()
        if dif > 12 * 3600 or dif < 0:
            return None           # verificaciones viejas (o posteriores a la corrida): no corrige
    except Exception:
        pass
    e = sum(x["err"] * w for x, w in zip(rec, pesos)) / float(sum(pesos))
    q0 = max(-60.0, min(60.0, -e * _dvdz(ctx, mod) / 0.0864))
    corr = [q0 * math.exp(-d / tau) for d in range(60)]
    m = _sumar_memoria(ctx, corr)
    return P, ctx, {"memoria": m}


def _obj_ts(x):
    return str(x.get("obj_ts"))


def c_sesgo_plazo_75(P, ctx, mod):
    return _sesgo_plazo(P, ctx, mod, 0.75)


def c_coca_real_y_sesgo50(P, ctx, mod):
    """coca_rio_real + la mitad del sesgo por plazo. Estricta: si falta una pieza, no corre."""
    r = c_coca_rio_real(P, ctx, mod)
    if not r:
        return None
    P, ctx, cm = r
    r2 = _sesgo_plazo(P, ctx, mod, 0.5)
    if not r2:
        return None
    P, ctx, _ = r2
    return P, ctx, {**cm, "memoria": ctx["memoria"]}


def c_corrige_tendencia_3(P, ctx, mod):
    return _corr_error_pesos(P, ctx, mod, (1.0, 2.0, 3.0), 1.0)


def _sesgo_ventana(mod, dias=7, n_min=10):
    """Sesgo medio (predicho − real, m) por plazo con verificaciones de corridas de los últimos `dias` días (y desde el
    modelo corregido, VER_DESDE) cuyo objetivo ya pasó: sin datos del futuro."""
    ver = _leer_json_lab(os.path.join("registro", "verificacion.json"))
    if not isinstance(ver, list) or not mod.get("_ts"):
        return {}
    ahora = str(mod["_ts"])[:16]
    try:
        desde = max(VER_DESDE, (datetime.fromisoformat(ahora) - timedelta(days=dias)).isoformat(timespec="minutes")[:16])
    except Exception:
        return {}
    por, dd = {}, {}
    for x in ver:
        try:
            if str(x["pred_ts"])[:16] >= desde and str(x["obj_ts"])[:16] <= ahora and isinstance(x.get("err"), (int, float)):
                por.setdefault(int(x["h"]), []).append(float(x["err"]))
                dd.setdefault(int(x["h"]), set()).add(str(x["pred_ts"])[:10])
        except Exception:
            continue
    return {h: sum(v) / len(v) for h, v in por.items() if len(v) >= n_min and len(dd.get(h, ())) >= 2}


def c_sesgo_reciente_7d(P, ctx, mod):
    """Como sesgo_plazo_reciente, con ventana móvil de 7 días (sugerencia del revisor independiente, 1 nov): olvida
    los regímenes viejos (sequía de fines de octubre) cuando cambia el tiempo."""
    s_h = _sesgo_ventana(mod, 7)
    if len(s_h) < 2:
        return None
    m2 = dict(mod)
    m2["aciertos"] = {"por_horizonte": {str(h): {"n": 30, "sesgo_m": v} for h, v in s_h.items()}}
    return _sesgo_plazo(P, ctx, m2, 1.0)


def c_demanda_real_y_sesgo50(P, ctx, mod):
    """demanda_real (demanda medida del Cenace, sin memoria) + la mitad del sesgo por plazo. Estricta."""
    r = _demanda_real(P, ctx, mod)
    if not r:
        return None
    P, ctx, cm = r
    r2 = _sesgo_plazo(P, ctx, mod, 0.5)
    if not r2:
        return None
    P, ctx, _ = r2
    return P, ctx, {**cm, "memoria": ctx["memoria"]}


def _cand_2nov(cid, f, nombre, hip, origen="auditor 2026-11-02"):
    CANDIDATOS[cid] = {"f": f, "promocion": "luis", "origen": origen, "nombre": nombre, "hipotesis": hip}


_cand_2nov("sesgo_plazo_75", c_sesgo_plazo_75, "Quita 75 % del sesgo por plazo",
           "Punto intermedio entre sesgo_plazo_50 (+9 % a 1 día) y sesgo_plazo_100 (+18 %): casi toda la ganancia a 1 día con "
           "menos riesgo de sobrecorregir a 7 y 14 días si cambia el régimen.",
           origen="Gemini 2026-11-02 (frenada por la validación por una función interna; armada por el auditor)")
_cand_2nov("coca_real_y_sesgo50", c_coca_real_y_sesgo50, "Río Coca real + mitad del sesgo",
           "El río Coca con su pronóstico real (menos pesimista a 2–3 días) más la mitad del sesgo por plazo (mejor a 1 día): "
           "juntos bajan el error a 1 día sin el pesimismo del titular a 3–14 días.",
           origen="Gemini 2026-11-02 (frenada por la validación por una función interna; armada por el auditor)")
_cand_2nov("corrige_tendencia_3", c_corrige_tendencia_3, "Corrige el error reciente (la última pesa más)",
           "Como corrige_error_3, pero con pesos 1-2-3 (la verificación más nueva pesa la mitad): cuando el error ya se está "
           "cerrando (−0,70 → −0,05 m el 2 nov) no arrastra tanto los errores viejos.",
           origen="Gemini 2026-11-02 (frenada por la validación por usar lambda; armada por el auditor)")
_cand_2nov("sesgo_reciente_7d", c_sesgo_reciente_7d, "Sesgo por plazo de los últimos 7 días",
           "El sesgo cambia con el régimen (31 oct +12 cm, 1–2 nov −35 a −45 cm a 1 día). Medirlo solo con la última semana "
           "(plazos con ≥ 10 casos de ≥ 2 días) sigue el cambio de sequía a lluvias y baja el error a 1–3 días; como no "
           "extrapola más allá de lo medido, no sobrecorrige a 7–14 días. Hasta el 4 nov es igual a sesgo_plazo_reciente "
           "(la ventana empieza en el modelo corregido del 28 oct 20:00); se separan desde el 4 nov a las 20:00.")
_cand_2nov("demanda_real_y_sesgo50", c_demanda_real_y_sesgo50, "Demanda real + mitad del sesgo",
           "Las dos mejores ideas por separado (demanda_real +39 % a 1 día con 5 casos; sesgo_plazo_50 +9 % con 21) atacan "
           "causas distintas (cuánto genera Paute y el pesimismo que crece con el plazo): juntas deberían sumar. Ojo: como "
           "demanda_real, va SIN la memoria de 48 h (la memoria es solo la corrección del sesgo) y el sesgo restado es el del titular.")


# ---------------------------------------------------------------- 3 nov: el caudal de hoy desde la pendiente de la cota
def _ts_dt(x):
    return datetime.fromisoformat(str(x)[:16])


def _entrada_por_pendiente(P, ctx, mod, horas):
    """Investigador (Fable) y Luis, 3 nov. Con Mazar en 0 MWh la subida de la cota ES el caudal de entrada, pero el titular
    usa el caudal del Celec de las 08:00 (del día anterior) más la memoria de 48 h: va ~1,5 días atrasado y dice de menos
    cuando la lluvia arrecia y de más cuando afloja. Cambia UNA pieza: el caudal de los días 0 y 1, que se acerca al que
    muestra la pendiente observada de la cota en las últimas `horas` horas. Del día 2 en adelante el caudal es igual al
    del titular (la cota queda desplazada ~2·corrección a 3, 7 y 14 días, lo que también se mide).
    Freno por desaceleración (revisor, 3 nov): no corrige hacia arriba si la pendiente de 6 h es menor que la de 12 h
    (el río ya está bajando), ni hacia abajo si es mayor.
    Freno antinervios: solo corrige si la diferencia entre la pendiente observada y la del titular pasa de 0,25 m/día, con
    el mismo signo, en esta corrida y en la anterior; peso 0,6 si llovió >10 mm en el Paute en 2 de los 3 días previos
    (si no, 0,3); la corrección tope es ±0,3 m/día. Si no corresponde corregir, devuelve el titular sin cambios (así se
    compara en todas las corridas). Solo usa datos anteriores a la corrida (sin datos del futuro)."""
    sin_cambio = (P, ctx, {"memoria": list(ctx.get("memoria") or [])})
    if not mod.get("_ts"):
        return None
    ahora = _ts_dt(mod["_ts"]); hoy = ahora.date().isoformat()
    cel = _leer_json_lab(os.path.join("historial", "celec_diario.json")) or {}
    dias_cel = [d for d in sorted(cel) if d < hoy]
    if not dias_cel or float(cel[dias_cel[-1]].get("maz") or 0) > 0:
        return sin_cambio                      # Mazar turbinando: la pendiente ya no es solo el caudal
    runs = []
    for x in _leer(os.path.join("registro", "predicciones.json"), []) or []:
        try:
            if isinstance(x.get("cota"), (int, float)) and _ts_dt(x["ts"]) < ahora:
                runs.append((_ts_dt(x["ts"]), float(x["cota"]), (x.get("cota_pred") or {}).get("1")))
        except Exception:
            continue
    runs.sort(key=lambda r: r[0])
    if len(runs) < 3 or (ahora - runs[-1][0]).total_seconds() > 5 * 3600:
        return sin_cambio
    def pendiente(t_fin, c_fin, h=horas):
        tol = 3 if h >= 12 else 2
        obj = t_fin - timedelta(hours=h)
        cand = [r for r in runs if r[0] < t_fin and abs((r[0] - obj).total_seconds()) <= tol * 3600]
        if not cand:
            return None
        r0 = min(cand, key=lambda r: abs((r[0] - obj).total_seconds()))
        dt_d = (t_fin - r0[0]).total_seconds() / 86400
        return (c_fin - r0[1]) / dt_d if dt_d > 0.1 else None

    def dif(t_fin, c_fin, previa):      # pendiente observada − pendiente a 1 día del titular de la corrida previa
        s = pendiente(t_fin, c_fin)
        if s is None or not isinstance(previa[2], (int, float)):
            return None
        return s - (float(previa[2]) - previa[1])

    s_hoy = pendiente(ahora, float(ctx["cota"]))
    tit1 = mod.get("_tit_1d")
    d_hoy = (s_hoy - (float(tit1) - float(ctx["cota"]))) if (s_hoy is not None and isinstance(tit1, (int, float))) else dif(ahora, float(ctx["cota"]), runs[-1])
    d_ant = dif(runs[-1][0], runs[-1][1], runs[-2])
    if d_hoy is None or d_ant is None or abs(d_hoy) < 0.25 or abs(d_ant) < 0.25 or d_hoy * d_ant < 0:
        return sin_cambio
    g = _leer(os.path.join("registro", "generacion.json"), {}) or {}
    ll = g.get("lluvia") or {}
    previos = [v for d, v in zip(ll.get("dias") or [], ll.get("paute") or []) if d < hoy][-3:]
    peso = 0.6 if sum(1 for v in previos if isinstance(v, (int, float)) and v > 10) >= 2 else 0.3
    corr_m = max(-0.3, min(0.3, peso * d_hoy))          # m/día
    s6, s12 = pendiente(ahora, float(ctx["cota"]), 6), pendiente(ahora, float(ctx["cota"]), 12)
    if s6 is not None and s12 is not None and ((corr_m > 0 and s6 < s12) or (corr_m < 0 and s6 > s12)):
        return sin_cambio                                # ya cambió el ritmo: seguir la pendiente vieja sería otro retraso
    q = corr_m * _dvdz(ctx, mod) / 0.0864               # m³/s que explican esa pendiente
    m = _sumar_memoria(ctx, [q, q] + [0.0] * 58)        # ceros: simular repite el último valor de la memoria
    _anotar_activacion(mod["_ts"], horas, corr_m)
    return P, ctx, {"memoria": m}


def _anotar_activacion(ts, horas, corr_m):
    """Registro de cuándo se activó (laboratorio/activaciones_pendiente.json): antes de promover se exige ver varios
    episodios, no solo días de empate con el titular."""
    try:
        f = os.path.join(DIR, "activaciones_pendiente.json")
        reg = _leer(f, []) or []
        cid = "entrada_por_pendiente" + ("" if horas >= 12 else "_6h")
        reg = [x for x in reg if not (x.get("ts") == str(ts)[:16] and x.get("cid") == cid)]
        reg.append({"ts": str(ts)[:16], "cid": cid, "corr_m": round(corr_m, 3)})
        _escribir(f, reg[-500:])
    except Exception:
        pass


def c_entrada_por_pendiente(P, ctx, mod):
    return _entrada_por_pendiente(P, ctx, mod, 12)


def c_entrada_por_pendiente_6h(P, ctx, mod):
    return _entrada_por_pendiente(P, ctx, mod, 6)


def _cand_3nov(cid, f, nombre, hip, origen="Investigador (Fable) 2026-11-03, encargo de Luis"):
    CANDIDATOS[cid] = {"f": f, "promocion": "luis", "origen": origen, "nombre": nombre, "hipotesis": hip}


_cand_3nov("entrada_por_pendiente", c_entrada_por_pendiente, "Caudal de hoy según la subida de la cota (12 h)",
           "Con Mazar en 0 MWh el error a 1 día ≈ (caudal de hace ~1,5 días − caudal de hoy)/60 m: el titular reacciona tarde "
           "(1 nov −0,70 m, 2 nov +0,33 m). Si la pendiente de la cota de las últimas 12 h se aparta más de 0,25 m/día de la "
           "del titular en dos corridas seguidas, los días 0 y 1 usan un caudal más cercano al observado (peso 0,6 con "
           "lluvia sostenida en el Paute, 0,3 si no; tope ±0,3 m/día). Del día 2 en adelante, igual al titular.")
_cand_3nov("entrada_por_pendiente_6h", c_entrada_por_pendiente_6h, "Caudal de hoy según la subida de la cota (6 h)",
           "Igual que entrada_por_pendiente con ventana de 6 h: reacciona antes al cambio de ritmo; sirve para medir cuánto "
           "nerviosismo agrega frente a la ventana de 12 h.")


# ---------- Auditor 3 nov: tendencia de 24 h + propuestas de Gemini corregidas ----------
# Marcador al 3 nov (4 días, 35 casos a 1 día): titular mediana 32,5 cm, error medio 0,45 m, sesgo −0,28 m; a 3 días
# sesgo −0,97 m. La familia "corrige con el error reciente" pierde 42 % a 1 día (el error cambia de signo de un día a otro:
# corregir con el de ayer lo amplifica) y el sesgo por plazo completo pierde a 1 día cuando cambia el régimen
# (sesgo_plazo_reciente −135 %, 8 casos), pero sesgo_plazo_50 gana ~38 % a 3 días. Prueba fuera de línea con las
# corridas guardadas (31 casos a 1 día): mover la cota a 1 día la mitad de la distancia entre lo que predice el titular
# y lo que la cota se movió de verdad en las últimas 24 h baja el error medio 0,425 → 0,383 m (−10 %), a 2 días −3 % y a
# 3 días −2 %.

def _cota_hace(mod, horas, tol_h=3):
    """Cota real de la corrida guardada más cercana a `horas` antes de esta (registro/predicciones.json, solo corridas
    ANTERIORES a esta: sin datos del futuro). None si no hay una a ±tol_h horas."""
    if not mod.get("_ts"):
        return None
    try:
        ahora = _ts_dt(mod["_ts"])
    except Exception:
        return None
    obj = ahora - timedelta(hours=horas)
    mejor = None
    for x in _leer(os.path.join("registro", "predicciones.json"), []) or []:
        try:
            if not isinstance(x.get("cota"), (int, float)):
                continue
            t = _ts_dt(x["ts"])
            if t >= ahora:
                continue
            dt = abs((t - obj).total_seconds())
            if dt <= tol_h * 3600 and (mejor is None or dt < mejor[0]):
                mejor = (dt, float(x["cota"]))
        except Exception:
            continue
    return mejor[1] if mejor else None


def _tendencia_24h(P, ctx, mod, peso=0.5, tope=0.5):
    """El día 0 suma el caudal que mueve la cota a 1 día `peso` × (movimiento real de las últimas 24 h − movimiento a
    1 día del titular de ESTA corrida), con tope ±`tope` m. Desde el día 1 el caudal es el del titular (la cota queda
    desplazada esa cantidad a 3, 7 y 14 días). Sin dato de hace 24 h: devuelve el titular sin cambios (se compara en
    todas las corridas)."""
    sin_cambio = (P, ctx, {"memoria": list(ctx.get("memoria") or [])})
    c24 = _cota_hace(mod, 24)
    tit1 = mod.get("_tit_1d")
    if c24 is None or not isinstance(tit1, (int, float)):
        return sin_cambio
    cota = float(ctx["cota"])
    mov_real, mov_tit = cota - c24, float(tit1) - cota
    if abs(mov_real) > 3.0:          # dato raro (más de 3 m en 24 h): no corrige
        return sin_cambio
    delta = max(-tope, min(tope, peso * (mov_real - mov_tit)))
    q = delta * _dvdz(ctx, mod) / 0.0864
    m = _sumar_memoria(ctx, [q] + [0.0] * 59)    # ceros: desde el día 1 la memoria del titular
    return P, ctx, {"memoria": m}


def c_tendencia_24h_mitad(P, ctx, mod):
    return _tendencia_24h(P, ctx, mod, 0.5)


def c_tendencia_y_sesgo50_largo(P, ctx, mod):
    """tendencia_24h_mitad en el día 0 + la mitad del sesgo por plazo desde el día 1 (el sesgo ayuda a 3 días y estorba
    a 1). Estricta: si falta el sesgo por plazo, no corre."""
    r = _tendencia_24h(P, ctx, mod, 0.5)
    P, ctx, _ = r
    r2 = _sesgo_plazo(P, ctx, mod, 0.5, desde=1)
    if not r2:
        return None
    P, ctx, _ = r2
    return P, ctx, {"memoria": list(ctx.get("memoria") or [])}


def c_sesgo_semana(P, ctx, mod):
    """Propuesto por Gemini (3 nov), corregido por el auditor según el revisor independiente: como sesgo_plazo_100, pero
    el punto de 1 día usa el sesgo de la última semana (aciertos.semana_1d, con ≥ 30 casos); desde el día 2, el histórico."""
    ac = mod.get("aciertos") or {}
    s1 = ac.get("semana_1d") or {}
    if not isinstance(s1.get("sesgo_m"), (int, float)) or (s1.get("n") or 0) < 30:
        return None
    ph = dict(ac.get("por_horizonte") or {})
    if "1" not in ph:
        return None
    ph["1"] = {**ph["1"], "sesgo_m": float(s1["sesgo_m"]), "n": max(30, ph["1"].get("n") or 0)}
    m2 = dict(mod)
    m2["aciertos"] = {**ac, "por_horizonte": ph}
    return _sesgo_plazo(P, ctx, m2, 1.0)


def c_coca_real_cortes_7d(P, ctx, mod):
    """Propuesto por Gemini (3 nov), corregido por el auditor según el revisor independiente: coca_rio_real +
    cortes_siguen_7d. Estricta: si falta el pronóstico del río o no hay corte hoy, no corre. A 1 día no cambia nada."""
    r = c_coca_rio_real(P, ctx, mod)
    if not r:
        return None
    P, ctx, c1 = r
    r2 = c_cortes_siguen_7d(P, ctx, mod)
    if not r2:
        return None
    P, ctx, c2 = r2
    return P, ctx, {**c1, **c2}


def _cand_aud3(cid, f, nombre, hip, origen="auditor 2026-11-03"):
    CANDIDATOS[cid] = {"f": f, "promocion": "luis", "origen": origen, "nombre": nombre, "hipotesis": hip}


_cand_aud3("tendencia_24h_mitad", c_tendencia_24h_mitad, "Cota de mañana a medio camino de la tendencia de 24 h",
           "El titular va atrasado respecto al ritmo real de la cota. Mover la cota a 1 día la mitad de la distancia entre lo "
           "que predice el titular y lo que la cota se movió de verdad en las últimas 24 h (tope ±0,5 m) baja el error medio "
           "a 1 día ~10 % (prueba con 31 corridas: 0,425 → 0,383 m) sin empeorar a 2–3 días (−3 % y −2 %).")
_cand_aud3("tendencia_y_sesgo50_largo", c_tendencia_y_sesgo50_largo, "Tendencia de 24 h + medio sesgo desde el día 2",
           "tendencia_24h_mitad para el día 1 y la mitad del sesgo por plazo solo desde el día 2: a 1 día igual a "
           "tendencia_24h_mitad, y a 3–14 días corrige el pesimismo (sesgo −0,97 m a 3 días; sesgo_plazo_50 −38 % de error "
           "a 3 días en las mismas corridas).")
_cand_aud3("sesgo_semana", c_sesgo_semana, "Sesgo por plazo con el de la última semana a 1 día",
           "Como sesgo_plazo_100, pero a 1 día usa el sesgo de la última semana (semana_1d, ≥30 casos; hoy −0,135 m) en vez "
           "del acumulado: sigue antes los cambios de régimen. Desde el día 2, igual a sesgo_plazo_100.",
           origen="Gemini 2026-11-03 (corregido por el auditor)")
_cand_aud3("coca_real_cortes_7d", c_coca_real_cortes_7d, "Río Coca real + cortes siguen 7 días",
           "Suma dos fuentes independientes de pesimismo a 3–14 días: el pronóstico real del río Coca (coca_rio_real) y que "
           "los cortes de hoy sigan 7 días (cortes_siguen_7d). A 1 día no cambia nada; se mide a 3, 7 y 14 días.",
           origen="Gemini 2026-11-03 (corregido por el auditor)")


# ---------- Auditor 4 nov: reversión del caudal de Mazar hacia su promedio de 72 h ----------
# El error a 1 día del titular sube con el caudal de Mazar del día (Spearman +0,84 en importancia_1d): tras el pico del
# 1–2 nov (82 m³/s) el titular dijo de más. Hipótesis (revisada por el Claude independiente): NO quita rezago (el
# promedio de 72 h de corridas que ya usan el promedio de 24 h de Celec es MÁS lento que el titular); prueba una
# reversión a la media / suavizado tras picos. Se suma como caudal en la memoria: día 0 entero, día 1 a la mitad.
# PARA PROMOVER (requiere a Luis): memoria_corridas sobrescribe ctx["memoria"] después de aplicar_titular (robot.py),
# así que la corrección se perdería: habría que aplicarla después de la memoria; y conviene calcular el promedio con la
# serie cruda de Celec en vez de los rasgos de las corridas (repiten el valor viejo si Celec falla).

def _q_mazar_previo(mod, horas=72, n_min=6):
    """Promedio del caudal de Mazar (rasgo q_mazar) de las corridas del laboratorio de las últimas `horas`, solo
    ANTERIORES a esta corrida (sin datos del futuro). None si hay menos de n_min corridas."""
    if not mod.get("_ts"):
        return None
    try:
        ahora = _ts_dt(mod["_ts"])
    except Exception:
        return None
    vals = []
    for x in (_leer(F_PRED, {"corridas": []}).get("corridas") or []):
        try:
            t = _ts_dt(x["ts"])
            q = (x.get("rasgos") or {}).get("q_mazar")
            if ahora - timedelta(hours=horas) <= t < ahora and isinstance(q, (int, float)) and q > 0:
                vals.append(float(q))
        except Exception:
            continue
    return sum(vals) / len(vals) if len(vals) >= n_min else None


def _caudal_hacia_72h(P, ctx, mod, beta=0.5, tope=30.0):
    """Día 0: suma beta × (promedio 72 h − caudal de hoy), con tope ±tope m³/s; día 1: la mitad; después, nada.
    Estricta: sin promedio de 72 h no corre."""
    qb = _q_mazar_previo(mod)
    q0 = P.get("qMazar")
    if qb is None or not isinstance(q0, (int, float)):
        return None
    dq = max(-tope, min(tope, beta * (qb - float(q0))))
    m = _sumar_memoria(ctx, [dq, dq / 2.0] + [0.0] * 58)
    return P, ctx, {"memoria": m}


def c_caudal_72h_mitad(P, ctx, mod):
    return _caudal_hacia_72h(P, ctx, mod, 0.5)


def c_patron_hist_y_caudal72(P, ctx, mod):
    """patron_historico (deltaDia de todo el historial de Paute) + caudal_72h_mitad. Estricta: si falta uno, no corre."""
    r = c_patron_historico(P, ctx, mod)
    if not r:
        return None
    P, ctx, c1 = r
    r2 = _caudal_hacia_72h(P, ctx, mod, 0.5)
    if not r2:
        return None
    P, ctx, c2 = r2
    return P, ctx, {**c1, **c2}


def _cand_aud4(cid, f, nombre, hip, origen="auditor 2026-11-04"):
    CANDIDATOS[cid] = {"f": f, "promocion": "luis", "origen": origen, "nombre": nombre, "hipotesis": hip}


_cand_aud4("caudal_72h_mitad", c_caudal_72h_mitad, "Caudal de Mazar a medio camino de su promedio de 72 h",
           "Reversión a la media tras picos: el error a 1 día del titular sube con el caudal de Mazar del día. Llevar el "
           "caudal de los días 0–1 la mitad del camino hacia su promedio de las 72 h anteriores (día 1 a la mitad, tope ±30 "
           "m³/s) baja el error. Prueba aproximada con 41 corridas (30 oct–3 nov, la misma crecida de la que salió la idea): "
           "−7 % a 1 día, −19 % a 2 días, −9 % a 3 días; el revisor midió −5 % a 1 día en 58 corridas y vio que empeora en "
           "la bajada lenta del 3 nov. En subidas desde la base empuja en contra.")
_cand_aud4("patron_hist_y_caudal72", c_patron_hist_y_caudal72, "Patrón histórico + caudal hacia 72 h",
           "Combina el mejor a 1 día (patron_historico, −15 % en 21 casos) con caudal_72h_mitad (reversión del caudal a su "
           "media de 72 h): actúan sobre piezas distintas (día de la semana y caudal de entrada) y prueba si los efectos se "
           "suman. Prueba aproximada (21 casos de la misma muestra, 1–3 nov): −22 % a 1 día, casi todo de patron_historico; "
           "a 2–3 días muy pocos casos (13 y 3). Si caudal_72h_mitad no mejora solo en ~7 días, retirar también este.")


# ---------------------------------------------------------------- 5 nov: noviembre lluvioso en la Costa (Luis)
AC_MW_POR_C = 50.0         # el mismo coeficiente del aire acondicionado que usa el modelo (demanda = dBase + 50·(T − 32))
UMBRAL_LLUVIA_MM = 10.0


def _costa_lluviosa(P, ctx, mod, mw_dia_lluvioso):
    """Luis, 5 nov: "si las lluvias persisten en la Costa durante noviembre baja la demanda y por momentos habrá cortes
    por tormentas; lo demás se mantiene igual".
    OJO (revisor, 5 nov): el titular NO usa la temperatura de hoy para todo el mes; usa la demanda MEDIDA de la ventana
    reciente de Paute (robot.py: dBase = demanda medida + cortes − 50·(tCosta − 32), que se cancela), y esa ventana fue
    lluviosa. Por eso "si las lluvias persisten igual" ya es el titular. Este candidato agrega lo que el titular no sabe:
    los días con PRONÓSTICO en Guayaquil (registro/gye_pronostico.json, Open-Meteo; los días pasados de ese archivo son la
    serie del modelo, no mediciones) que sean más secos o más calurosos, o más lluviosos o frescos, que la ventana:
        Δ demanda = −50 MW por °C bajo la máxima media de la ventana − mw_dia_lluvioso × (lluvioso − fracción lluviosa)
    El efecto de un "día lluvioso" (nubes = menos aire acondicionado más allá de la máxima, y cortes de distribución por
    tormentas) es un SUPUESTO que el marcador calibra (dos variantes). Días sin pronóstico hasta el 30 nov: persistencia
    (Δ ≈ 0). Desde el 1 dic, nada. Solo cambia la demanda; en el modelo, todo MW menos de demanda sale de Paute.
    NO SE PUEDE PROMOVER ASÍ: va por cutPlan, que en la página es el plan de cortes anunciados (rompe el control de cortes
    y los escenarios) y la memoria de 48 h lo trataría como "corte conocido". Para promoverlo hace falta un campo de demanda
    propio (p. ej. ctx.demAjuste) con paridad en modelo.js."""
    if not mod.get("_ts"):
        return None
    ahora = datetime.fromisoformat(str(mod["_ts"])[:16]); hoy = ahora.date()
    if hoy.month != 11:
        return None
    g = _leer(os.path.join("registro", "gye_pronostico.json"), {}) or {}
    if str(g.get("generado") or "")[:10] != hoy.isoformat():
        return None                                   # pronóstico viejo: no se inventa nada
    dias, tmax, llu = g.get("dias") or [], g.get("tmax") or [], g.get("lluvia_mm") or []
    if not dias or len(dias) != len(tmax) or len(dias) != len(llu):
        return None
    serie = {d: (t, l) for d, t, l in zip(dias, tmax, llu) if t is not None and l is not None}
    ven = ((_leer("datos.json", {}) or {}).get("robot") or {}).get("cortes_semana_medida") or {}
    v0 = ven.get("desde") or (hoy - timedelta(days=7)).isoformat(); v1 = ven.get("hasta") or (hoy - timedelta(days=1)).isoformat()
    ref = [(t, l) for d, (t, l) in serie.items() if v0 <= d <= v1 and d < hoy.isoformat()]
    if len(ref) < 3:
        return None
    t_ref = sum(t for t, _ in ref) / len(ref)
    f_ref = sum(1 for _, l in ref if l >= UMBRAL_LLUVIA_MM) / len(ref)
    fin = datetime(hoy.year, 11, 30).date()
    plan = list(ctx.get("cutPlan") or []); n = 61
    plan += [None] * (n - len(plan))
    cambio = False
    for k in range(n):
        d = hoy + timedelta(days=k)
        if d > fin: break
        if d.isoformat() not in serie: continue      # sin pronóstico: persistencia = titular
        t, l = serie[d.isoformat()]
        menos = AC_MW_POR_C * (t_ref - t) + mw_dia_lluvioso * ((1.0 if l >= UMBRAL_LLUVIA_MM else 0.0) - f_ref)
        dia = (int(ctx.get("diaSemana0") or 0) + k) % 7
        base = plan[k] if isinstance(plan[k], (int, float)) and not isinstance(plan[k], bool) else \
            (P.get("cut", 0) if (not ctx.get("cutDias") or ctx["cutDias"][dia]) else 0)
        plan[k] = round(float(base) + menos, 1)       # negativo = más demanda (día seco o caluroso)
        cambio = True
    if not cambio:
        return None
    ctx["cutPlan"] = plan
    return P, ctx, {"cutPlan": plan}


def _nov_mas_lluvioso(P, ctx, mod, menos_c, mw_dia_lluvioso):
    """Luis, 5 nov: "¿qué tal si llueve MÁS de lo usual este noviembre?" (con 5 días ya casi iguala noviembre de 1997).
    Escenario, no pronóstico: hasta el 30 de noviembre TODOS los días en la Costa son lluviosos y `menos_c` °C más frescos
    que la semana medida (la que ya usa el titular). Δ demanda = −50 MW/°C × menos_c − mw_dia_lluvioso × (1 − fracción
    de días lluviosos de esa semana). Solo cambia la demanda de la Costa; el caudal del Paute, Coca Codo, térmicas y
    Colombia quedan como en el titular. Mismas salvedades que _costa_lluviosa (no se promueve vía cutPlan)."""
    if not mod.get("_ts"):
        return None
    hoy = datetime.fromisoformat(str(mod["_ts"])[:16]).date()
    if hoy.month != 11:
        return None
    g = _leer(os.path.join("registro", "gye_pronostico.json"), {}) or {}
    serie = {d: l for d, l in zip(g.get("dias") or [], g.get("lluvia_mm") or []) if l is not None}
    ven = ((_leer("datos.json", {}) or {}).get("robot") or {}).get("cortes_semana_medida") or {}
    v0 = ven.get("desde") or (hoy - timedelta(days=7)).isoformat(); v1 = ven.get("hasta") or (hoy - timedelta(days=1)).isoformat()
    ref = [l for d, l in serie.items() if v0 <= d <= v1 and d < hoy.isoformat()]
    f_ref = (sum(1 for l in ref if l >= UMBRAL_LLUVIA_MM) / len(ref)) if len(ref) >= 3 else 0.5
    menos = AC_MW_POR_C * menos_c + mw_dia_lluvioso * (1.0 - f_ref)
    fin = datetime(hoy.year, 11, 30).date()
    plan = list(ctx.get("cutPlan") or []); n = 61
    plan += [None] * (n - len(plan))
    for k in range(n):
        d = hoy + timedelta(days=k)
        if d > fin: break
        dia = (int(ctx.get("diaSemana0") or 0) + k) % 7
        base = plan[k] if isinstance(plan[k], (int, float)) and not isinstance(plan[k], bool) else \
            (P.get("cut", 0) if (not ctx.get("cutDias") or ctx["cutDias"][dia]) else 0)
        plan[k] = round(float(base) + menos, 1)
    ctx["cutPlan"] = plan
    return P, ctx, {"cutPlan": plan}


def c_nov_mas_lluvioso(P, ctx, mod): return _nov_mas_lluvioso(P, ctx, mod, 1.0, 40.0)
def c_nov_mucho_mas_lluvioso(P, ctx, mod): return _nov_mas_lluvioso(P, ctx, mod, 2.0, 100.0)


_HIP_NOV = ("Escenario de Luis (5 nov): noviembre más lluvioso que lo usual en la Costa (va camino al récord de 1997). Hasta el 30 nov "
            "todos los días lluviosos y {c} °C más frescos que la semana medida (que ya usa el titular); día lluvioso = {mw} MW menos "
            "de demanda. Solo cambia la demanda de la Costa: el caudal del Paute y lo demás, igual que el titular.")
CANDIDATOS["nov_mas_lluvioso"] = {"f": c_nov_mas_lluvioso, "promocion": "luis", "origen": "Luis 2026-11-05",
    "nombre": "Noviembre más lluvioso en la Costa (−1 °C, 40 MW)", "hipotesis": _HIP_NOV.format(c=1, mw=40)}
CANDIDATOS["nov_mucho_mas_lluvioso"] = {"f": c_nov_mucho_mas_lluvioso, "promocion": "luis", "origen": "Luis 2026-11-05",
    "nombre": "Noviembre mucho más lluvioso en la Costa (−2 °C, 100 MW)", "hipotesis": _HIP_NOV.format(c=2, mw=100)}


# ---------------------------------------------------------------- 5 nov (auditor): corrección del error reciente a media fuerza
def _corr_tendencia_fuerza(P, ctx, mod, fuerza=0.5):
    """corrige_tendencia_3 (pesos 1-2-3, tau 1 día) con el caudal de corrección multiplicado por `fuerza`.
    Usa solo verificaciones a 1 día anteriores a la corrida (las mismas guardas de _corr_error_pesos)."""
    base = list(ctx.get("memoria") or [])
    r = _corr_error_pesos(P, ctx, mod, (1.0, 2.0, 3.0), 1.0)
    if not r:
        return None
    P, ctx, _ = r
    nueva = list(ctx.get("memoria") or [])
    out = [round((base[i] if i < len(base) else 0.0) + fuerza * (nueva[i] - (base[i] if i < len(base) else 0.0)), 2)
           for i in range(len(nueva))]
    ctx["memoria"] = out
    return P, ctx, {"memoria": out}


def c_corrige_tendencia_mitad(P, ctx, mod):
    return _corr_tendencia_fuerza(P, ctx, mod, 0.5)


def c_patron_hist_y_tendencia_mitad(P, ctx, mod):
    """patron_historico + corrige_tendencia_mitad. Estricta: si falta una pieza, no corre."""
    r = c_patron_historico(P, ctx, mod)
    if not r:
        return None
    P, ctx, c1 = r
    r2 = _corr_tendencia_fuerza(P, ctx, mod, 0.5)
    if not r2:
        return None
    P, ctx, c2 = r2
    return P, ctx, {**c1, **c2}


def c_patron_tend_mitad_sesgo50_largo(P, ctx, mod):
    """patron_hist_y_tendencia_mitad + la mitad del sesgo por plazo desde el día 3 (no toca los días 0–2).
    Estricta: si falta una pieza, no corre."""
    r = c_patron_hist_y_tendencia_mitad(P, ctx, mod)
    if not r:
        return None
    P, ctx, c1 = r
    r2 = _sesgo_plazo(P, ctx, mod, 0.5, desde=3)
    if not r2:
        return None
    P, ctx, _ = r2
    return P, ctx, {**c1, "memoria": list(ctx.get("memoria") or [])}


def _cand_aud5(cid, f, nombre, hip, origen="auditor 2026-11-05"):
    CANDIDATOS[cid] = {"f": f, "promocion": "luis", "origen": origen, "nombre": nombre, "hipotesis": hip}


_cand_aud5("corrige_tendencia_mitad", c_corrige_tendencia_mitad, "Corrige el error reciente a media fuerza",
           "corrige_tendencia_3 es el mejor a 1 día (+18 % en 20 casos) pero a 2 días pierde (−22 % en 12 casos a ±1 h; "
           "−47 % en 9 a hora exacta): corrige de más. A la mitad de fuerza baja el error a 1 día sin empeorar a 2. Prueba aproximada "
           "(mitad de la diferencia guardada con el titular, 2–5 nov, cota real a ±1 h): 1 día 0,095 vs 0,148 m del titular "
           "(+36 %, 24 casos), 2 días +6 % (12). Con hora exacta, como el marcador: 1 día +38 % (20 casos) pero 2 días −17 % (9). "
           "Ojo: la fuerza se eligió con las mismas corridas y solo corre cuando hay verificación de < 12 h.")
_cand_aud5("patron_hist_y_tendencia_mitad", c_patron_hist_y_tendencia_mitad, "Patrón histórico + error reciente a media fuerza",
           "Combina las dos mejores piezas, que tocan cosas distintas: patron_historico (día de la semana de toda la historia "
           "de Paute; +7 % a 1 día, +32 % a 2, +15 % a 3) y corrige_tendencia_mitad (caudal de los días 0–2 según el error "
           "reciente). Prueba aproximada (suma de diferencias guardadas, 24 corridas pareadas): 1 día 0,090 vs 0,148 m (+39 %), "
           "2 días 0,128 vs 0,245 m (+48 %, 12 casos), con cota real a ±1 h; con hora exacta +41 % (20) y +43 % (9). Pocos casos y "
           "misma muestra: puede ir peor en vivo.")
_cand_aud5("patron_tend_mitad_sesgo50_largo", c_patron_tend_mitad_sesgo50_largo, "Patrón histórico + error reciente + mitad del sesgo desde día 3",
           "patron_hist_y_tendencia_mitad no corrige el pesimismo de largo plazo del titular (sesgo −0,35 m a 3 días y −1,48 "
           "a 5); sesgo_plazo_50 lo baja mucho a 5 días (+74 % en 15 casos) pero estorba a 1–2 días (−6 % y −3 %). Aplicar la "
           "mitad del sesgo por plazo solo desde el día 3 debería conservar lo de 1–3 días (idénticos a patron_hist_y_tendencia_mitad) y "
           "mejorar 5–14 días. Es parcial: quita la mitad de s(h) − s(3) (hoy ~60 % del efecto de sesgo_plazo_50 a 5 días). Sin prueba "
           "previa (ninguna corrida con la corrección del error tiene aún real a ≥ 3 días); el +74 % de sesgo_plazo_50 a 5 días es de 9–15 "
           "casos del 30–31 oct (régimen seco).")


# ---------------------------------------------------------------- 5 nov: propuesto por Gemini (segundo auditor), aprobado por Claude independiente
def c_dia_semana_suave_coca_real(P, ctx, mod):
    dd = ctx.get("deltaDia")
    s = mod.get("serieCocaRio")
    if not dd or not s:
        return None
    v = [round(float(x) * 0.5, 1) for x in dd]
    sc = list(s)
    ctx["deltaDia"] = v
    ctx["serieCoca"] = sc
    return P, ctx, {"deltaDia": v, "serieCoca": sc}


CANDIDATOS["dia_semana_suave_coca_real"] = {"f": c_dia_semana_suave_coca_real, "promocion": "auto", "origen": "Gemini 2026-11-05", "nombre": "Día de semana a la mitad + río Coca real", "hipotesis": "Combinar el patrón semanal a la mitad (que suaviza los saltos de corto plazo) con la serie del río Coca real (que hoy baja el error a 5 días de 1,48 a 0,80 m en el marcador) mejora tanto el corto como el mediano plazo con promoción automática. Estimación del revisor con trayectorias guardadas: +2 % a 1 día, +8 % a 2, −8 % a 3 y +18 % a 5 días (9 casos)."}


# ---------------------------------------------------------------- Luis 5 nov: rendimiento de Coca Codo separado (río normal / crecido)
# Prueba con 17–31 oct: río normal rinde ~99 % (factor con freno 0,988); crecido (≥250 m³/s o subida >30 % de un día
# a otro) 72–91 % (0,939 con solo 3 días). El titular mezcla ambos en un factor único (0,958 al 5 nov).
CCS_CRECIDO_M3S, CCS_SUBIDA = 250.0, 1.30


def _ccs_crecido(q, q_ant):
    return q >= CCS_CRECIDO_M3S or (q_ant is not None and q_ant > 0 and q > q_ant * CCS_SUBIDA)


def _ccs_factor_regimen(reg, hoy_d, crecido):
    """Mismo cálculo que rendimiento_ccs() de robot.py, pero solo con los días del mismo régimen del río."""
    ks, usa, ant = sorted(reg), [], None
    for k in ks:
        v = reg[k]
        q = float(v.get("rio_m3s") or 0)
        if _ccs_crecido(q, ant) == crecido and k >= (hoy_d - timedelta(days=21)).isoformat() and float(v.get("rendimiento") or 0) >= 0.5:
            usa.append((k, float(v["rendimiento"])))
        ant = q
    if len(usa) < 3:
        return None, len(usa)
    w = [0.5 ** ((hoy_d - datetime.strptime(k, "%Y-%m-%d").date()).days / 3.0) for k, _ in usa]
    m = sum(wi * math.log(max(0.3, min(1.3, r))) for wi, (_, r) in zip(w, usa)) / sum(w)
    n = len(usa)
    return max(0.6, min(1.0, math.exp(m * n / (n + 10)))), n


def c_ccs_por_regimen(P, ctx, mod):
    datos_r = (mod.get("_datos_robot") or {}).get("ccs_rendimiento") or {}
    f_tit = datos_r.get("factor")
    if not isinstance(f_tit, (int, float)) or f_tit <= 0 or not P.get("qCoca"):
        return None
    rio = _leer(os.path.join("registro", "coca_rio.json"), {}) or {}
    hs = sorted(rio)
    if len(hs) < 36:
        return None
    q24 = sum(rio[h] for h in hs[-24:]) / 24.0
    q_ant = sum(rio[h] for h in hs[-48:-24]) / max(1, len(hs[-48:-24]))
    crecido = _ccs_crecido(q24, q_ant)
    hoy_d = datetime.strptime(hs[-1][:10], "%Y-%m-%d").date()
    f_new, n = _ccs_factor_regimen(_leer(os.path.join("registro", "ccs_rendimiento.json"), {}) or {}, hoy_d, crecido)
    if f_new is None or abs(f_new - f_tit) < 0.002:
        return None
    P["qCoca"] = int(max(80, min(450, round(float(P["qCoca"]) / f_tit * f_new))))
    return P, ctx, {"qCoca": P["qCoca"], "regimen": "crecido" if crecido else "normal", "factor": round(f_new, 3), "dias": n}


_cand_3nov("ccs_por_regimen", c_ccs_por_regimen, "Coca Codo: rendimiento separado para río normal y crecido",
           "El titular descuenta a Coca Codo con un factor único (0,958 al 5 nov) que mezcla días de río normal (~99 %) y "
           "crecido (72–91 %, sedimentos). Con el río normal subestima ~20–25 MW. Este modelo usa el factor del régimen de "
           "hoy (crecido: ≥250 m³/s o subida >30 % frente al día anterior) para todo el horizonte; mismo promedio ponderado "
           "y freno n/(n+10) que el titular.", origen="Revisión programada de Luis, aprobada como sombra el 5 nov")


# ---------------------------------------------------------------- 6 nov (auditor): río Coca real solo desde el día 2
# Prueba con las trayectorias guardadas (pares exactos titular/candidato, cota real a ±1 h, 30 oct–6 nov):
# coca_rio_real a 1 día −5 % (88 casos), 2 días +2 % (74), 3 días +10 % (61), 5 días +30 % (37), 7 días +82 % (10).
# Gana a largo plazo pero estorba mañana; las piezas que mejor van a 1–3 días (patron_historico, corrección del error
# reciente a media fuerza) no tocan el largo plazo. Idea de Gemini del 6 nov (coca_real_y_tendencia_mitad, frenada por
# la validación automática solo por usar `str`) armada con los ayudantes existentes y con el río real desde el día 2.
def _coca_real_desde_dia2(P, ctx, mod):
    """serieCoca: días 0–1 = la del titular (o la que dejó la pieza anterior), día 2 = promedio, días 3+ = río real."""
    a, b = ctx.get("serieCoca"), mod.get("serieCocaRio")
    if not a or not b:
        return None
    s = []
    for i in range(min(len(a), len(b))):
        x, y = float(a[i]), float(b[i])
        s.append(round(x if i < 2 else ((x + y) / 2 if i == 2 else y), 4))
    ctx["serieCoca"] = s
    return P, ctx, {"serieCoca": s}


def _combinar(P, ctx, mod, *piezas):
    """Aplica las piezas en orden sobre las mismas copias. Estricta: si una pieza no corre, el candidato no corre."""
    cambios = {}
    for f in piezas:
        r = f(P, ctx, mod)
        if not r:
            return None
        P, ctx, c = r
        cambios.update(c)
    return P, ctx, cambios


def c_tend_mitad_coca_dia2(P, ctx, mod):
    return _combinar(P, ctx, mod, c_corrige_tendencia_mitad, _coca_real_desde_dia2)


def c_patron_hist_coca_dia2(P, ctx, mod):
    return _combinar(P, ctx, mod, c_patron_historico, _coca_real_desde_dia2)


def c_pht_mitad_coca_dia2(P, ctx, mod):
    return _combinar(P, ctx, mod, c_patron_hist_y_tendencia_mitad, _coca_real_desde_dia2)


def _cand_aud6(cid, f, nombre, hip, origen="auditor 2026-11-06", prom="luis"):
    CANDIDATOS[cid] = {"f": f, "promocion": prom, "origen": origen, "nombre": nombre, "hipotesis": hip}


_HIP_D2 = ("Ojo: hoy el río real (GloFAS sin la bajada por historia) promete MENOS que la serie del titular (día 3: 0,87 vs 0,95), "
           "así que hoy sería más pesimista. La ganancia de coca_rio_real a 2–7 días viene entera del 30 oct–1 nov (33 corridas: "
           "+12 %, +27 % y +31 % a 2, 3 y 5 días); desde el 1 nov 07:00 pierde (−23 % a 2 días en 41 casos, −39 % a 3 en 28, "
           "−70 % a 5 en 4). Con hora exacta, a 3 días el total es −1 % (49), no +10 %.")
_cand_aud6("tend_mitad_coca_dia2", c_tend_mitad_coca_dia2, "Error reciente a media fuerza + río Coca real desde el día 2",
           "corrige_tendencia_mitad ataca el error a 1 día (caudal de los días 0–2 según el error reciente); coca_rio_real "
           "gana a 3–7 días (+10 %, +30 %, +82 %) pero pierde 5 % a 1 día. Usar el río real solo desde el día 2 (día 2 a medio "
           "camino) debería dejar el 1 día igual a corrige_tendencia_mitad y bajar el pesimismo a 7 y 14 días. " + _HIP_D2,
           origen="Gemini 2026-11-06 (coca_real_y_tendencia_mitad), armado por el auditor 2026-11-06")
_cand_aud6("patron_hist_coca_dia2", c_patron_hist_coca_dia2, "Patrón histórico + río Coca real desde el día 2",
           "patron_historico mejora a 2 y 3 días (+19 % y +14 % en 42 y 29 casos, −2 % a 1 día) y corre en todas las corridas; "
           "sumarle el río real desde el día 2 debería conservar eso y corregir el largo plazo (sumar el río real entero dio "
           "solo +10 % a 2 días en una prueba aproximada por suma de diferencias, 41 casos; con el empalme desde el día 2 la misma "
           "aproximación da +19 % a 2 días pero solo +7 % a 3). " + _HIP_D2)
_cand_aud6("pht_mitad_coca_dia2", c_pht_mitad_coca_dia2, "Patrón histórico + error reciente + río Coca real desde el día 2",
           "patron_hist_y_tendencia_mitad (las dos mejores piezas de 1–2 días) + río real desde el día 2 para 5–14 días, en vez "
           "de restar la mitad del sesgo por plazo (patron_tend_mitad_sesgo50_largo): compara una corrección física (el río) "
           "con una estadística (el sesgo) sobre la misma base. " + _HIP_D2)


# ---------------------------------------------------------------- Luis 6 nov: las demás hidroeléctricas siguen a su río
# El titular deja fijas (salvo el factor de lluvia amazónica) a Daule-Peripa, Toachi-Pilatón, Baba, Manduriacu, Ocaña y
# Pucará, que el Cenace suma en "otras hidro" sin detalle. Aquí cada una sigue el cambio que pronostica GloFAS en su río
# (relativo a hoy, como Agoyán o Minas San Francisco en el titular), con su producción típica como punto de partida.
# Factor de planta típico (producción anual pública ÷ 8.760 h × potencia) y cuánto del cambio del río llega a la
# generación: las de embalse grande (Daule-Peripa, Pucará/Pisayambo) dependen más de lo que decide Celec que del río.
OH_CENTRALES = {   # clave GloFAS: (MW instalados, factor de planta típico, respuesta al río)
    "daule": (213, 0.32, 0.15), "toachi": (254, 0.45, 0.5), "baba": (42, 0.43, 0.5),
    "guayllabamba": (65, 0.62, 0.5), "canar": (26, 0.80, 0.5), "pisayambo": (73, 0.34, 0.15)}
_OH_CACHE = {}


def _oh_serie(dias=61):
    if "s" in _OH_CACHE:
        return _OH_CACHE["s"]
    import urllib.request
    try:
        from generacion import RIOS_EXTRA
    except Exception:
        _OH_CACHE["s"] = None; return None
    rios = [r for r in RIOS_EXTRA if r[0] in OH_CENTRALES]
    url = ("https://flood-api.open-meteo.com/v1/flood?latitude=" + ",".join(str(r[4]) for r in rios) + "&longitude=" +
           ",".join(str(r[5]) for r in rios) + f"&daily=river_discharge&past_days=1&forecast_days={dias}")
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "simulador-mazar (laboratorio)"}), timeout=40) as r:
            f = json.load(r)
    except Exception:
        _OH_CACHE["s"] = None; return None
    f = f if isinstance(f, list) else [f]
    mw0_t, mw_t, info = 0.0, [0.0] * dias, {}
    for r, x in zip(rios, f):
        cap, fp, resp = OH_CENTRALES[r[0]]
        v = ((x.get("daily") or {}).get("river_discharge") or [])[1:1 + dias]
        if not v or not v[0]:
            continue
        mw0 = cap * fp
        mw0_t += mw0
        for j in range(dias):
            rel = min(3.0, max(0.3, (v[j] if j < len(v) and v[j] else v[0]) / v[0]))
            w = 1.0 if j <= 10 else max(0.3, 1 - (j - 10) / 20)        # después de 10 días se atenúa
            mw_t[j] += min(cap, mw0 * (1 + (rel - 1) * resp * w))
        info[r[0]] = {"mw_tipico": round(mw0), "rel_7d": round(min(3.0, max(0.3, (v[min(7, len(v) - 1)] or v[0]) / v[0])), 3)}
    _OH_CACHE["s"] = (mw0_t, [m / mw0_t for m in mw_t], info) if mw0_t > 0 else None
    return _OH_CACHE["s"]


def c_otras_hidro_rios(P, ctx, mod):
    s = _oh_serie()
    other = float(P.get("other") or 0)
    if not s or other <= 0:
        return None
    mw0, serie, info = s
    fe = max(0.0, min(0.5, mw0 / other))                    # parte de "otras" que pasan a seguir a sus ríos
    otr = ctx.get("otrasRios") or {}
    f1, s1 = float(otr.get("frac") or 0), otr.get("serie") or []
    if f1 + fe > 0.95:
        return None
    n = max(len(s1), len(serie))
    s1x = lambda j: (s1[j] if j < len(s1) else (s1[-1] if s1 else 1.0))
    s2x = lambda j: (serie[j] if j < len(serie) else serie[-1])
    ftot = f1 + fe
    ctx["otrasRios"] = {"frac": round(ftot, 4), "serie": [round((f1 * s1x(j) + fe * s2x(j)) / ftot, 4) for j in range(n)]}
    return P, ctx, {"frac_extra": round(fe, 3), "mw_tipicos": round(mw0), "cambio_7d": round(s2x(7), 3), "rios": info}


_cand_3nov("otras_hidro_rios", c_otras_hidro_rios, "Las demás hidroeléctricas siguen a su río (Daule-Peripa, Toachi, Baba…)",
           "El titular deja casi fijas a Daule-Peripa, Toachi-Pilatón, Baba, Manduriacu, Ocaña y Pucará "
           "(dentro de 'otras hidroeléctricas', unos 290 MW típicos). Con El Niño sus ríos vienen de 1,7 a 38 veces lo normal para la fecha. Este "
           "modelo hace que cada una siga el cambio que pronostica GloFAS en su río desde hoy, con su factor de planta típico, "
           "respuesta 0,5 (0,15 en las de embalse grande) y tope en su potencia; atenúa después de 10 días como el titular.",
           origen="Luis, 6 nov (aprobado por Luis)")



# ---------------------------------------------------------------- Cerebro 7 nov (aprobado por Luis): reparto reciente
# Mazar volvió a turbinar fuerte (1.814 MWh el 6 nov, y de noche) y el titular dijo de más a 1 día (+30 a +47 cm).
# El modelo calcula cuánta agua sale de Mazar con el aporte entre presas calibrado en el historial (beta = 0,47 del
# caudal de entrada llega a Molino/Sopladora sin pasar por Mazar). Con el balance real de Celec de los 2 últimos días
# completos (Paute MW, caudal, variación de la cota → agua que salió) se despeja el beta que esos días cuadra y se usa
# en vez del calibrado. Si Mazar carga más del complejo, ese beta baja y sale más agua de Mazar por cada MW.
def c_reparto_reciente(P, ctx, mod):
    par, fis = mod.get("_par"), mod.get("_fisica") or {}
    det = [x for x in (fis.get("detalle") or []) if isinstance(x.get("salida"), (int, float)) and x.get("caudal")]
    if not par or len(det) < 2:
        return None
    kms, eta = par["k_molino_sopladora"], par["eficiencia_mazar"]
    amC = ctx.get("amaluzaCota") or 1975.0
    betas = []
    for x in det[-2:]:
        if x["salida"] <= 2:       # día que Mazar casi no soltó agua: el balance no informa del reparto
            continue
        kmz = 0.00981 * eta * max(20.0, x["cota"] - amC)
        betas.append((x["paute_mw"] - x["salida"] * (kmz + kms)) / (kms * x["caudal"]))
    if not betas:
        return None
    b0 = par["beta_cuenca_intermedia"]
    b = max(0.0, min(1.0, sum(betas) / len(betas)))
    if abs(b - b0) < 0.02:
        return None
    par2 = dict(par); par2["beta_cuenca_intermedia"] = round(b, 4)
    ctx["_par"] = par2
    return P, ctx, {"beta_calibrado": round(b0, 3), "beta_reciente": round(b, 3), "betas_dias": [round(v, 3) for v in betas]}


def c_reparto_reciente_y_tendencia_mitad(P, ctx, mod):
    return _combinar(P, ctx, mod, c_reparto_reciente, c_corrige_tendencia_mitad)


_cand_3nov("reparto_reciente", c_reparto_reciente, "Reparto de Paute con el balance real de los 2 últimos días",
           "El titular supone que 0,47 del caudal de entrada llega a Molino/Sopladora sin pasar por Mazar (calibrado en el "
           "historial). Con Mazar turbinando fuerte y de noche (6–7 nov) eso subestima el agua que sale de Mazar: a 1 día dijo "
           "de más +30 a +47 cm. Aquí ese aporte se despeja del balance real de Celec (Paute MW, caudal y cambio de cota) de los "
           "2 últimos días completos; el 6 nov da ~0 y el 5 nov ~0,44. Idea del cerebro de Mazar del 7 nov (el retador pidió que "
           "no se usara solo la parte diaria de Mazar porque de noche fue el doble: el balance del día ya la incluye).",
           origen="cerebro 2026-11-07 (aprobado por Luis)")
_cand_3nov("reparto_reciente_y_tendencia_mitad", c_reparto_reciente_y_tendencia_mitad,
           "Reparto reciente + error reciente a media fuerza",
           "Combinación propuesta por el cerebro de Mazar el 7 nov: corrige_tendencia_mitad lidera a 1 día (+2,5 %) pero corrige "
           "de más a 2 días; el reparto reciente cubre lo que la tendencia no ve cuando Mazar turbina de noche.",
           origen="cerebro 2026-11-07 (aprobado por Luis)")


# ---------------------------------------------------------------- Gemini 7 nov (revisados por el Claude independiente)
# sin_autoajuste_coca_real y sin_autoajuste_sesgo50_largo, armados con las piezas que ya existen (mismo resultado que el
# código de la rama candidato/gemini-2026-11-07; el revisor lo comprobó) y con las cifras corregidas al marcador del 7 nov.
# corrige_reciente_rapido fue RECHAZADO (la memoria se aplica por día entero: a 1 día es casi igual a corrige_tendencia_mitad).
def c_sin_autoajuste_coca_real(P, ctx, mod):
    return _combinar(P, ctx, mod, c_sin_autoajuste, c_coca_rio_real)


def c_sin_autoajuste_sesgo50_largo(P, ctx, mod):
    return _combinar(P, ctx, mod, c_sin_autoajuste, lambda P_, c_, m_: _sesgo_plazo(P_, c_, m_, 0.5, desde=1))


CANDIDATOS["sin_autoajuste_coca_real"] = {
    "f": c_sin_autoajuste_coca_real, "promocion": "auto", "origen": "Gemini 2026-11-07", "nombre": "Sin autoajuste + río Coca real",
    "hipotesis": "Sin el autoajuste (marcador 7 nov, 72 casos: 0,299 vs 0,306 m del titular a 1 día y 0,407 vs 0,422 a 2) y con el "
                 "río Coca real (0,721 vs 0,884 m a 5 días y 1,011 vs 1,684 a 7, solo 2 días a 7) el error baja a 5–7 días sin "
                 "empeorar a 1–3. Estimado con las trayectorias guardadas: +2,8 % a 1 día (lejos del 10 % que pide el reemplazo), "
                 "+5 % a 2, +4 % a 3, +23 % a 5, +30 % a 7. Ojo: la ganancia del río real vino sobre todo del 30 oct–1 nov."}
CANDIDATOS["sin_autoajuste_sesgo50_largo"] = {
    "f": c_sin_autoajuste_sesgo50_largo, "promocion": "luis", "origen": "Gemini 2026-11-07",
    "nombre": "Sin autoajuste + mitad de sesgo desde día 2",
    "hipotesis": "Sin el autoajuste y quitando la mitad del sesgo por plazo solo desde el día 2: a 1 día es igual a sin_autoajuste "
                 "(+2,2 %, 72 casos) y debe corregir el pesimismo de 5 a 14 días (sesgo del titular a 7 días −1,68 m) sin "
                 "empeorar más de 5 % a 3 días (estimado −4,5 %, al borde; +18 % a 5 y +77 % a 7 con 12 casos). Si se promueve, "
                 "la memoria del robot se calcula después de aplicar_titular y pisaría la corrección."}


# ---------------------------------------------------------------- Cerebro 7 nov (aprobado por Luis): recesión y calor
# Recesión del Paute: Celec 1–6 nov 82 → 54 → 48 → 39 → 38 → 29 m³/s con 1–5 mm de lluvia. El cerebro: el caudal cae
# ~25 % por día seco y tiende a 20–32 m³/s (los datos de Celec dan ~19 %/día: se usa 0,81). El titular sigue la serie relativa de GloFAS/lluvia (hoy baja a ~0,79 de lo
# de hoy al día 5 y sube con la lluvia del 15–16 nov). Aquí, mientras la serie del titular no sube (día "seco"), el
# caudal baja 19 % por día pero no por debajo de un piso de 26 m³/s (mitad del rango 20–32); si ya está debajo, queda
# plano. Cuando la serie sube (lluvia), se aplica la misma subida relativa del titular.
_REC_PISO, _REC_CAIDA = 26.0, 0.81     # 0,81 = (29/82)^(1/5): Celec 1–6 nov (revisor)


def c_recesion_paute_piso(P, ctx, mod):
    s = ctx.get("serieMazar")
    q0 = float(P.get("qMazar") or 0)
    if not s or len(s) < 3 or q0 <= 0 or not s[0]:
        return None
    q = [q0 * float(s[0])]
    for d in range(1, len(s)):
        a, b = float(s[d - 1] or 0), float(s[d] or 0)
        if a <= 0 or b >= a * 0.98:                   # la serie no baja de verdad (lluvia o plana): mismo cambio que el titular
            q.append(q[-1] * (b / a if a > 0 else 1.0))
        elif q[-1] > _REC_PISO:                       # día seco (la serie baja > 2 %): recesión hacia el piso
            q.append(max(_REC_PISO, q[-1] * _REC_CAIDA))
        else:
            q.append(q[-1])
    nueva = [round(x / q0, 4) for x in q]
    if max(abs(x - float(y or 0)) for x, y in zip(nueva, s)) < 0.01:
        return None
    ctx["serieMazar"] = nueva
    return P, ctx, {"serieMazar": nueva}


# Calor de la Costa: el titular usa la máxima de Guayaquil de HOY (tCosta) para toda la proyección, a 50 MW/°C (la misma
# elasticidad del robot). Aquí cada día usa la máxima pronosticada de ese día (registro/gye_pronostico.json, Open-Meteo,
# lo escribe el robot antes del laboratorio): demanda extra = 50 × (máx. del día − máx. de hoy), como corte equivalente.
# Solo la pieza de temperatura (la de lluvia de la Costa ya está dentro de demanda_real_lluvia; su elasticidad no se conoce).
def c_demanda_tmax_dia(P, ctx, mod):
    try:
        from datetime import date as _d
        ts = str(mod.get("_ts") or "")
        if len(ts) < 10:
            return None
        f0 = _d.fromisoformat(ts[:10])
        man = (_leer_json_lab("datos.json") or {}).get("manual") or {}
        hasta = man.get("tCosta_hasta")
        if man.get("tCosta") not in (None, "", False) and not (hasta and f0.isoformat() > str(hasta)):
            return None                               # Luis fijó la temperatura a mano (vigente): no se toca
        g = _leer_json_lab("registro/gye_pronostico.json") or {}
        por = {t: float(mx) for t, mx in zip(g.get("dias") or [], g.get("tmax") or []) if isinstance(mx, (int, float))}
        gen = str(g.get("generado") or "")
        if len(gen) < 13:
            return None
        # misma regla que el robot (pronostico()): desde las 18 h tCosta es la máxima de MAÑANA (revisor)
        f_t = _d.fromisoformat(gen[:10]) + timedelta(days=1 if int(gen[11:13]) >= 18 else 0)
        t_hoy = por.get(f_t.isoformat())
        if t_hoy is None:
            return None
        t_ref = max(28.0, min(36.0, round(t_hoy * 2) / 2))   # como el robot (tCosta)
        plan = list(ctx.get("cutPlan") or []); plan += [None] * max(0, 61 - len(plan))
        cambio = False
        for k in range(61):
            f = f0 + timedelta(days=k); dia = (ctx["diaSemana0"] + k) % 7
            v = plan[k] if isinstance(plan[k], (int, float)) and not isinstance(plan[k], bool) else (P["cut"] if (not ctx.get("cutDias") or ctx["cutDias"][dia]) else 0)
            x = por.get(f.isoformat())
            extra = 50.0 * (max(28.0, min(36.0, x)) - t_ref) if (x is not None and f > f_t) else 0.0
            cambio = cambio or abs(extra) > 0.5
            plan[k] = round(v - extra, 1)
        if not cambio:
            return None
        ctx["cutPlan"] = plan
        return P, ctx, {"cutPlan": plan[:15], "t_ref": t_ref}
    except Exception:
        return None


_cand_3nov("recesion_paute_piso", c_recesion_paute_piso, "Recesión del Paute con piso de 26 m³/s",
           "Los días en que la serie del titular baja más de 2 % (secos), el caudal que entra a Mazar baja 19 % por día hasta un piso de 26 m³/s "
           "(Celec 1–6 nov: 82 → 29 m³/s con 1–5 mm) en vez de seguir la serie relativa del titular, que hoy lo lleva a ~21 m³/s "
           "al día 5. Los demás días, el mismo cambio relativo que el titular. Mide si la recesión real tiene piso (a 3–7 días). "
           "Idea del cerebro de Mazar del 7 nov (pieza 'recesión' sola; el retador objetó la combinación con el Coca real, que "
           "hoy promete menos y no más).",
           origen="cerebro 2026-11-07 (aprobado por Luis)")
_cand_3nov("demanda_tmax_dia", c_demanda_tmax_dia, "Demanda con la máxima de Guayaquil de cada día",
           "El titular usa la máxima de Guayaquil de hoy (desde las 18 h, la de mañana) para toda la proyección; aquí cada día 1–6 (lo que trae Open-Meteo; después, sin ajuste) usa su máxima pronosticada (hoy 30,9 "
           "→ 31,2–32,9 °C los próximos días) a 50 MW/°C, la elasticidad del robot. Más calor = más demanda = más Paute: debe "
           "bajar el sesgo a 3–7 días si el calor pronosticado se cumple. Pieza de temperatura de la idea 'demanda_costa' del "
           "cerebro de Mazar del 7 nov (la de lluvia y la demanda medida ya están en demanda_real_lluvia; feriado del 20 nov y "
           "patrón semanal ya están en el titular).",
           origen="cerebro 2026-11-07 (aprobado por Luis)")


# ---------------------------------------------------------------- Cerebro 8 nov (aprobado por Luis): reparto, recesión y lluvia de la Costa
# El líder de Mazar propuso "paute_completo_real" = reparto_reciente + recesion_paute_piso + río Coca real desde el día 2.
# El retador objetó la pieza del Coca (ayer ya se descartó: hoy el río real promete MENOS y la haría más pesimista), así que
# entra sin ella: reparto del balance real de los 2 últimos días (1 día) + recesión con piso de 26 m³/s (1–7 días).
def c_reparto_y_recesion(P, ctx, mod):
    return _combinar(P, ctx, mod, c_reparto_reciente, c_recesion_paute_piso)


# "memoria_mitad_coca_real_reparto" (combinación del líder): memoria_mitad_coca_real es el mejor a 1 día del marcador
# (+8,9 %, 34 casos, 4 días) y no ve el reparto dentro de Paute, que fue el error nuevo del 6–8 nov (Mazar 1.814 → 1.240 MWh).
# La otra pieza que propuso (patron_semanal_mitad, domingo −153 en vez de −306 MW) ya está en sombra: dia_semana_suave.
def c_memoria_mitad_coca_real_reparto(P, ctx, mod):
    return _combinar(P, ctx, mod, c_memoria_mitad_coca_real, c_reparto_reciente)


# Lluvia fuerte en Guayaquil (idea "demanda_clima_calendario" del líder): los días con ≥ 30 mm pronosticados en Guayaquil
# (registro/gye_pronostico.json, Open-Meteo) la demanda baja 100 MW (menos aire acondicionado); hipótesis a medir, la
# elasticidad no se conoce. Se compara con la fracción de días ≥ 30 mm de los 7 días anteriores (la demanda base
# sale de días medidos que ya traen sus aguaceros: revisor), o con el día de referencia del titular si faltan datos. Distinta de demanda_real_lluvia (umbral 2 mm sobre la demanda medida).
# El 20 nov (Decreto 507) ya va como domingo en el titular (manual.feriados): esa pieza no se repite.
def _lluvia_gye30(P, ctx, mod, mw=100.0, umbral=30.0, ref_ventana=None):
    try:
        from datetime import date as _d
        ts = str(mod.get("_ts") or "")
        if len(ts) < 10:
            return None
        f0 = _d.fromisoformat(ts[:10])
        g = _leer_json_lab("registro/gye_pronostico.json") or {}
        por = {t: float(ll) for t, ll in zip(g.get("dias") or [], g.get("lluvia_mm") or []) if isinstance(ll, (int, float))}
        gen = str(g.get("generado") or "")
        if len(gen) < 13:
            return None
        if abs((_d.fromisoformat(gen[:10]) - f0).days) > 1:
            return None                               # pronóstico viejo (revisor)
        f_t = _d.fromisoformat(gen[:10]) + timedelta(days=1 if int(gen[11:13]) >= 18 else 0)
        # referencia (revisor): la demanda base sale de los días medidos recientes, que ya traen sus aguaceros → fracción
        # de días ≥ umbral en los 7 días anteriores a la corrida (si hay ≥ 5 con dato); si no, el día de referencia
        rng = range(0, ref_ventana + 1) if ref_ventana else range(1, 8)   # ref_ventana: días de la ventana medida de la demanda (revisor 9 nov)
        prev = [por[(f0 - timedelta(days=i)).isoformat()] for i in rng if (f0 - timedelta(days=i)).isoformat() in por]
        if len(prev) >= (min(4, ref_ventana + 1) if ref_ventana else 5):
            ref = sum(1 for x in prev if x >= umbral) / len(prev)
        elif f_t.isoformat() in por:
            ref = float(por[f_t.isoformat()] >= umbral)
        else:
            return None
        plan = list(ctx.get("cutPlan") or []); plan += [None] * max(0, 61 - len(plan))
        cambio = False
        for k in range(61):
            f = f0 + timedelta(days=k); dia = (ctx["diaSemana0"] + k) % 7
            v = plan[k] if isinstance(plan[k], (int, float)) and not isinstance(plan[k], bool) else (P["cut"] if (not ctx.get("cutDias") or ctx["cutDias"][dia]) else 0)
            x = por.get(f.isoformat())
            baja = mw * (int(x >= umbral) - ref) if (x is not None and f > f_t) else 0.0
            cambio = cambio or abs(baja) > 0.5
            plan[k] = round(v + baja, 1)              # corte equivalente: más corte = menos demanda
        if not cambio:
            return None
        ctx["cutPlan"] = plan
        return P, ctx, {"cutPlan": plan[:15], "lluvia_umbral_mm": umbral, "lluvia_ref": round(ref, 3)}
    except Exception:
        return None


def c_lluvia_gye30(P, ctx, mod):
    return _lluvia_gye30(P, ctx, mod)


def c_demanda_tmax_lluvia30(P, ctx, mod):
    return _combinar(P, ctx, mod, c_demanda_tmax_dia, c_lluvia_gye30)


_cand_3nov("reparto_y_recesion", c_reparto_y_recesion, "Reparto reciente + recesión del Paute con piso",
           "Idea 'paute_completo_real' del cerebro de Mazar del 8 nov SIN la pieza del río Coca (el retador: hoy el río real "
           "promete menos y la haría más pesimista). El reparto entre presas despejado del balance real de Celec de los 2 últimos "
           "días ataca el error a 1 día (6 nov: +0,64 m con Mazar a 1.814 MWh); la recesión hacia 26 m³/s ataca 1–7 días si la "
           "cuenca sigue seca hasta el 14 nov. Deben sumar sin pisarse: una cambia el agua que sale de Mazar, la otra la que entra "
           "(hoy a 7 días: reparto −0,38 m, recesión +0,06, juntas −0,32). Ojo: la pieza de reparto sola va −34,5 % a 1 día (3 casos).",
           origen="cerebro 2026-11-08 (aprobado por Luis)")
_cand_3nov("memoria_mitad_coca_real_reparto", c_memoria_mitad_coca_real_reparto, "Media memoria + río Coca real + reparto reciente",
           "Combinación del líder de Mazar del 8 nov: memoria_mitad_coca_real (mejor a 1 día del marcador: +8,9 %, 34 casos, 4 días) "
           "más el reparto entre presas del balance real de Celec (reparto_reciente). La memoria y el Coca no ven cuánto turbina "
           "Mazar dentro de Paute, que fue el error nuevo del 6–8 nov. Si el reparto suma, debe bajar el error a 1 día sin perder a 7. "
           "Ojo: la pieza de reparto sola va mal hasta ahora (−34,5 % a 1 día, 3 casos, 1 día).",
           origen="cerebro 2026-11-08 (aprobado por Luis)")
_cand_3nov("lluvia_gye30", c_lluvia_gye30, "Demanda −100 MW los días de aguacero en Guayaquil",
           "Pieza de lluvia de la idea 'demanda_clima_calendario' del cerebro de Mazar del 8 nov: los días con ≥ 30 mm pronosticados "
           "en Guayaquil (Open-Meteo, 7 días hacia adelante; hoy solo el 12 nov: 39 mm) la demanda baja 100 MW (menos aire "
           "acondicionado), contra la fracción de días ≥ 30 mm de la semana anterior (1–7 nov: 2 de 7, ≈ −29 MW los días secos), "
           "que ya está en la demanda base. Si no hay días ≥ 30 mm en el pronóstico, no corre. Hipótesis a medir: la elasticidad no se conoce (el retador). Distinta de demanda_real_lluvia "
           "(umbral 2 mm sobre la demanda medida). Debe bajar el pesimismo a 3–7 días si las lluvias se cumplen.",
           origen="cerebro 2026-11-08 (aprobado por Luis)")
_cand_3nov("demanda_tmax_lluvia30", c_demanda_tmax_lluvia30, "Máxima de Guayaquil por día + aguaceros −100 MW",
           "Idea 'demanda_clima_calendario' del cerebro de Mazar del 8 nov: demanda_tmax_dia (máxima de Guayaquil de cada día a "
           "50 MW/°C) + lluvia_gye30 (−100 MW los días con ≥ 30 mm). El 20 nov (Decreto 507) ya va como domingo en el titular: no "
           "se repite. Hoy: Tmáx 30,7–32,2 °C los próximos días frente a 33,0 de referencia y solo el 12 nov ≥ 30 mm (39 mm): menos "
           "demanda = menos Paute a 7–14 días. Ojo: puede contar dos veces el mismo efecto (el día lluvioso ya es más fresco): "
           "medirlo junto a lluvia_gye30 y demanda_tmax_dia solos.",
           origen="cerebro 2026-11-08 (aprobado por Luis)")


# ── Amaluza y el reparto dentro de Paute (Luis, 9 nov: "aplícalo, sin ninguna aprobación") ─────────────────────────
# Domingo 8 nov: Mazar soltó 0,07 hm³ (25 MWh) y Molino+Sopladora usaron 5,28 hm³: 1,66 hm³ salieron de Amaluza
# (1.976,05 → 1.972,64 m, a 1,3 m del piso) y ~3,5 de los ríos entre las presas. Mazar subió +54 cm; los 62 modelos
# dijeron que bajaba (−37 a −175 cm). Mismo patrón el 22 oct, 25 oct, 31 oct–3 nov.
F_CELEC_DIA = os.path.join("historial", "celec_diario.json")


def _vol_am(h, par):
    am = par["amaluza"]; piso = am["piso"]; a, b = am["area"]
    return 0.0 if h <= piso else a * (h - piso) + b * ((h - 1971) ** 2 - (piso - 1971) ** 2) / 2


def _celec_dias(n=14):
    H = _leer(F_CELEC_DIA, {}) or {}
    return [(k, H[k]) for k in sorted(H)[-n:]]


def _amaluza_ref(par):
    """Cota 'normal' de Amaluza: mediana de los últimos 7 días completos de Celec."""
    xs = sorted(v["am"] for _, v in _celec_dias(7) if isinstance(v.get("am"), (int, float)))
    return xs[len(xs) // 2] if xs else None


def _deficit_amaluza(ctx, par):
    """hm³ que le faltan a Amaluza frente a su nivel normal (negativo = tiene de más)."""
    ref = _amaluza_ref(par); am = ctx.get("amaluzaCota")
    if ref is None or not isinstance(am, (int, float)):
        return None, ref
    return _vol_am(ref, par) - _vol_am(am, par), ref


def c_embalse_combinado(P, ctx, mod):
    par = mod.get("_par")
    if not par:
        return None
    d, ref = _deficit_amaluza(ctx, par)
    if d is None or abs(d) < 0.05:
        return None
    a, b = par["curva_mazar"]["a"], par["curva_mazar"]["b"]
    vol = lambda x: a * x + b * x * x / 2
    xo = lambda v: 0.0 if v <= 0 else (-a + math.sqrt(a * a + 2 * b * v)) / b
    c0 = ctx["cota"]; ctx["cota"] = round(2115 + xo(max(0.0, vol(c0 - 2115) - d)), 3)
    ctx["amaluzaCota"] = ref
    return P, ctx, {"amaluza_normal": ref, "deficit_hm3": round(d, 3),
                    "cota_mazar": c0, "cota_combinada": ctx["cota"]}


def _inter_reciente(par, n=14):
    """Aporte de los ríos entre Mazar y Amaluza (m³/s), mediana del balance diario de Celec de los últimos n días."""
    kms, eta = par["k_molino_sopladora"], par["eficiencia_mazar"]
    dias = _celec_dias(n + 1); out = []
    for (k0, p), (k, x) in zip(dias, dias[1:]):
        try:
            kmz = 0.00981 * eta * max(20.0, x["c"] - x["am"])
            suelta = x["maz"] / kmz * 3600 / 1e6
            molino = (x["mol"] + x["sop"]) / kms * 3600 / 1e6
            out.append((molino - suelta + _vol_am(x["am"], par) - _vol_am(p["am"], par)) / 0.0864)
        except Exception:
            continue
    out = sorted(v for v in out if v > 0)
    return out[len(out) // 2] if len(out) >= 5 else None


def c_intermedia_fija(P, ctx, mod):
    par = mod.get("_par")
    if not par:
        return None
    q = _inter_reciente(par)
    if q is None:
        return None
    ctx["interFijo"] = round(q, 2)
    return P, ctx, {"intermedia_m3s": round(q, 2), "titular_supone": f"{par['beta_cuenca_intermedia']:.2f} × caudal de Mazar"}


def c_mazar_domingo_parado(P, ctx, mod):
    par = mod.get("_par")
    if not par:
        return None
    ayer_dom = (ctx.get("diaSemana0", 1) % 7) == 1        # hoy lunes: lo que Amaluza prestó el domingo se repone hoy
    d, ref = _deficit_amaluza(ctx, par)
    deuda0 = max(0.0, d) if (ayer_dom and d is not None) else 0.0
    ctx["domingoParado"] = {"deuda0": round(deuda0, 3)}
    if deuda0 > 0:
        ctx["amaluzaRitmo"] = 0.0
    return P, ctx, {"deuda_amaluza_hm3": round(deuda0, 3), "amaluza_normal": ref}


def c_combinado_domingo_intermedia(P, ctx, mod):
    return _combinar(P, ctx, mod, c_embalse_combinado, c_intermedia_fija, c_mazar_domingo_parado)


_OR9 = "Claude 2026-11-09 (análisis del domingo 8 nov; Luis: aplicar sin aprobación)"
_cand_3nov("embalse_combinado", c_embalse_combinado, "Mazar + Amaluza como un solo embalse",
           "Celec pasa agua entre Mazar y Amaluza de un día a otro (8 nov: Amaluza puso 1,66 hm³ y Mazar subió 54 cm). Aquí el agua "
           "que le falta a Amaluza frente a su nivel normal (mediana de 7 días de Celec) se descuenta de Mazar desde ya (y la que "
           "le sobra se suma): Mazar tendrá que reponerla. Debe bajar el error a 1–3 días después de los traspasos.", origen=_OR9)
_cand_3nov("intermedia_fija", c_intermedia_fija, "Ríos entre las presas: aporte fijo del balance real",
           "El titular supone que los ríos entre Mazar y Amaluza aportan 0,47 × el caudal de Mazar. El balance diario de Celec "
           "(20 oct–8 nov) muestra ~1,8 hm³/día (~21 m³/s) casi sin relación con lo que entra a Mazar (0,16–1,24 × el caudal). "
           "Aquí se usa la mediana de los últimos 14 días en m³/s, fija.", origen=_OR9)
_cand_3nov("mazar_domingo_parado", c_mazar_domingo_parado, "Mazar cerrado domingos y feriados; el lunes repone Amaluza",
           "Mazar soltó ~0 los domingos 4 y 25 oct y 8 nov y en el feriado 31 oct–3 nov: Molino trabaja con Amaluza y los ríos de "
           "abajo. Aquí los domingos/feriados Molino usa primero Amaluza (hasta su piso) y Mazar solo lo que falte; el día siguiente "
           "Mazar repone lo prestado. Un lunes, empieza debiendo lo que a Amaluza le falta frente a su nivel normal. Es la versión "
           "extrema de la idea 'mazar_calendario' de los cerebros (8 nov).", origen=_OR9)
_cand_3nov("combinado_domingo_intermedia", c_combinado_domingo_intermedia, "Embalse combinado + domingo parado + ríos fijos",
           "Las tres piezas del análisis del 8 nov juntas.", origen=_OR9)


# ---------- Escala grande: ZCIT (ramal sur) y humedad del Paute (Luis, 9 nov) ----------
# "Cosas como las de hoy, tormentas que nadie vio venir, debemos verlas desde antes: este tipo de variables son claves".
# El titular toma la lluvia del ECMWF en el Paute con un descuento fijo (× 0,72, porque en promedio pronostica de más).
# Hipótesis: en los regímenes húmedos de escala grande ese descuento sobra (los modelos se quedan cortos con la
# convección). Las señales son PRONÓSTICOS (Open-Meteo, mejor modelo) de hoy a 7 días: no usan datos del futuro.
_EG = {}


def _om(url):
    import urllib.request
    for i in range(3):
        try:
            return json.loads(urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "DataLab Ec"}), timeout=60).read())
        except Exception:
            import time; time.sleep(10 * (i + 1))
    return None


def escala_grande():
    """Una vez por corrida. Devuelve {"zcit_sur": {día: {lat, lluvia, convergencia, activo}} (85° y 81° O),
    "agua_paute": {día: kg/m²}, "agua_paute_p75_30d": ...}. Ramal sur = pico de lluvia entre 0 y 8° S separado del
    ramal norte (2–10° N), con ≥ 3 mm/día y vientos a 10 m que chocan (−dv/dy > 0). Misma regla que clima/convectivo."""
    if _EG: return _EG
    # Luis 10 nov: el pronóstico de los modelos globales cambia ~4 veces al día (corridas cada 6 h); si lo guardado tiene
    # menos de 6 horas, se reutiliza en vez de volver a consultar Open-Meteo en cada corrida del robot.
    try:
        prev = json.load(open(os.path.join(DIR, "escala_grande.json"), encoding="utf-8"))
        edad = (datetime.now() - datetime.fromisoformat(prev.get("generado", "2000-01-01T00:00"))).total_seconds() / 3600
        if 0 <= edad < 6 and prev.get("zcit_sur") and prev.get("u850") and prev.get("agua_paute") \
                and any("agua_kgm2" in (x or {}) for x in (prev.get("viento850_amazonia") or {}).values()):   # 13 nov: con el agua de la Amazonía
            _EG.update({k: v for k, v in prev.items() if k != "generado"})
            return _EG
    except Exception:
        pass
    lats = [10 - i for i in range(19)]
    pts = [(la, lo) for lo in (-81.0, -85.0) for la in lats]
    j = _om("https://api.open-meteo.com/v1/forecast?latitude=" + ",".join(str(p[0]) for p in pts) + "&longitude="
            + ",".join(str(p[1]) for p in pts) + "&daily=precipitation_sum&hourly=wind_speed_10m,wind_direction_10m"
            "&wind_speed_unit=ms&past_days=2&forecast_days=8&timezone=America%2FGuayaquil")
    zs = {}
    if j:
        j = j if isinstance(j, list) else [j]
        for lo in (-81.0, -85.0):
            fil = {p[0]: loc for p, loc in zip(pts, j) if p[1] == lo}
            for dia in (fil[10].get("daily") or {}).get("time") or []:
                ll, vv = {}, {}
                for la, loc in fil.items():
                    d, h = loc.get("daily") or {}, loc.get("hourly") or {}
                    x = d["precipitation_sum"][d["time"].index(dia)]
                    if x is not None: ll[la] = x
                    vs = [-s * math.cos(math.radians(w)) for t, s, w in zip(h.get("time") or [], h.get("wind_speed_10m") or [], h.get("wind_direction_10m") or [])
                          if t[:10] == dia and s is not None and w is not None]
                    if vs: vv[la] = sum(vs) / len(vs)
                sur = [(ll[la], la) for la in range(-8, 1) if la in ll]; nor = [(ll[la], la) for la in range(2, 11) if la in ll]
                if not sur: continue
                mx, la = max(sur); ln = max(nor)[1] if nor else 10
                conv = (-(vv[la + 1] - vv[la - 1]) / (2 * 111e3) * 1e6) if (la + 1 in vv and la - 1 in vv) else None
                entre = [ll[x] for x in range(la + 1, ln) if x in ll]
                act = int(mx >= 3 and (conv or 0) > 0 and bool(entre) and min(entre) < 0.6 * mx)
                z = zs.setdefault(dia, {"activo": 0})
                z[f"lat_{int(-lo)}W"] = la; z[f"lluvia_{int(-lo)}W"] = round(mx, 1)
                if conv is not None: z[f"conv_{int(-lo)}W"] = round(conv, 2)
                z["activo"] = max(z["activo"], act)
    # 10 nov (retador Argón): en la crecida real (31 oct–2 nov) el ramal sur coincidió con viento del OESTE a 850 hPa
    # en 81° O (+8 a +13 km/h); el 10 nov había ramal sur pero viento del este. Pronóstico de u850 en (0°, 81° O) y (0°, 95° O).
    u = _om("https://api.open-meteo.com/v1/forecast?latitude=0,0&longitude=-81,-95&hourly=wind_speed_850hPa,wind_direction_850hPa"
            "&past_days=2&forecast_days=8&timezone=America%2FGuayaquil")
    u850 = {}
    if u:
        for tag, loc in zip(("81W", "95W"), u if isinstance(u, list) else [u]):
            h = loc.get("hourly") or {}
            por = {}
            for t, v, d in zip(h.get("time") or [], h.get("wind_speed_850hPa") or [], h.get("wind_direction_850hPa") or []):
                if v is not None and d is not None: por.setdefault(t[:10], []).append(-v * math.sin(math.radians(d)))
            for dia, us in por.items():
                if len(us) >= 12: u850.setdefault(dia, {})[tag] = round(sum(us) / len(us), 1)
    # Registro (cerebro de Mazar 10 nov, idea agua_paute_con_viento): viento a 850 hPa pronosticado en la Amazonía
    # (-1,5°, -76,5°: el punto amazonia_ecuador de clima/convectivo.py), rapidez media (km/h) y dirección vectorial por día.
    # Solo se guarda; ningún candidato lo usa todavía.
    v = _om("https://api.open-meteo.com/v1/forecast?latitude=-1.5&longitude=-76.5&hourly=wind_speed_850hPa,wind_direction_850hPa,"
            "total_column_integrated_water_vapour&past_days=2&forecast_days=8&timezone=America%2FGuayaquil")
    v850 = {}
    if v:
        loc = v[0] if isinstance(v, list) else v
        h = loc.get("hourly") or {}
        por = {}
        for t, sp, dr in zip(h.get("time") or [], h.get("wind_speed_850hPa") or [], h.get("wind_direction_850hPa") or []):
            if sp is not None and dr is not None: por.setdefault(t[:10], []).append((sp, dr))
        for dia, xs in por.items():
            if len(xs) < 12: continue
            uu = sum(-a_ * math.sin(math.radians(b_)) for a_, b_ in xs) / len(xs); vv_ = sum(-a_ * math.cos(math.radians(b_)) for a_, b_ in xs) / len(xs)
            v850[dia] = {"rapidez_kmh": round(sum(a_ for a_, _ in xs) / len(xs), 1),
                         "desde_grados": round((math.degrees(math.atan2(-uu, -vv_)) + 360) % 360)}
        # Auditor 13 nov (cerebro: agua_paute_con_viento): agua precipitable media del día en el mismo punto (kg/m² = mm).
        ag = {}
        for t, x in zip(h.get("time") or [], h.get("total_column_integrated_water_vapour") or []):
            if isinstance(x, (int, float)): ag.setdefault(t[:10], []).append(x)
        for dia, xs in ag.items():
            if len(xs) >= 12 and dia in v850: v850[dia]["agua_kgm2"] = round(sum(xs) / len(xs), 1)
    a = _om("https://api.open-meteo.com/v1/forecast?latitude=-2.75,-2.55&longitude=-78.85,-78.60"
            "&hourly=total_column_integrated_water_vapour&past_days=30&forecast_days=8&timezone=America%2FGuayaquil")
    agua = {}
    if a:
        for loc in (a if isinstance(a, list) else [a]):
            h = loc.get("hourly") or {}
            for t, x in zip(h.get("time") or [], h.get("total_column_integrated_water_vapour") or []):
                if x is not None: agua.setdefault(t[:10], []).append(x)
    agua = {d: round(sum(v) / len(v), 1) for d, v in agua.items()}
    hoy = datetime.now().date().isoformat()
    pasado = sorted(v for d, v in agua.items() if d < hoy)[-30:] if agua else []
    pasado = sorted(pasado)
    _EG.update({"zcit_sur": zs, "agua_paute": agua, "u850": u850, "viento850_amazonia": v850,
                "agua_paute_p75_30d": pasado[int(0.75 * (len(pasado) - 1))] if len(pasado) >= 10 else None})
    try:
        _escribir(os.path.join(DIR, "escala_grande.json"), dict(_EG, generado=datetime.now().isoformat(timespec="minutes")))
    except Exception:
        pass
    return _EG


def _dias_futuros(n):
    from datetime import date
    h = date.today()
    return [(h + timedelta(days=k)).isoformat() for k in range(n)]


def _sin_descuento(ctx, dias_humedos, fuerza=1.0, mod=None):
    """En los días húmedos (índice 1..7 de la serie) el aporte de la lluvia pronosticada se toma sin el descuento del
    0,72 (× 1/0,72 ≈ 1,39; fuerza 0,5 = la mitad). Aporte de la lluvia = serie del titular − serie "semana seca" del
    robot (la misma cuenca con la mitad de la lluvia normal): así también cuenta cuando la lluvia solo frena la bajada
    del caudal (9 nov: en recesión la versión que solo agrandaba subidas no cambiaba nada). Sin la serie seca, solo
    agranda las subidas sobre 1. El agua extra de un día húmedo se va desvaneciendo en los días siguientes (mitad por día)."""
    s = list(ctx.get("serieMazar") or [])
    if len(s) < 9 or not dias_humedos: return None
    seca = list((mod or {}).get("serieMazarSeca") or [])
    f = 1 + (1 / 0.72 - 1) * fuerza
    base = s[:]
    aporte = [max(0.0, base[j] - seca[j]) if j < len(seca) else max(0.0, base[j] - 1) for j in range(len(base))]
    for k in range(1, len(s)):
        extra = 0.0
        for j in range(1, min(k, 7) + 1):
            if j in dias_humedos and aporte[j] > 0:
                extra = max(extra, aporte[j] * (f - 1) * (0.5 ** (k - j)))
        s[k] = round(base[k] + extra, 4)
    ctx["serieMazar"] = s
    return s


def _humedos_zcit(eg):
    fut = _dias_futuros(8)
    return {k for k, d in enumerate(fut) if k >= 1 and ((eg.get("zcit_sur") or {}).get(d) or {}).get("activo")
            or (k >= 1 and k <= 2 and ((eg.get("zcit_sur") or {}).get(fut[0]) or {}).get("activo"))}


def _humedos_agua(eg):
    p75 = eg.get("agua_paute_p75_30d")
    if p75 is None: return set()
    fut = _dias_futuros(8)
    return {k for k, d in enumerate(fut) if k >= 1 and (eg.get("agua_paute") or {}).get(d, 0) >= p75}


def c_zcit_sur_lluvia_paute(P, ctx, mod):
    eg = escala_grande(); hum = _humedos_zcit(eg)
    s = _sin_descuento(ctx, hum, mod=mod)
    return (P, ctx, {"dias_humedos": sorted(hum), "serieMazar": s}) if s else None


def c_agua_paute_alta(P, ctx, mod):
    eg = escala_grande(); hum = _humedos_agua(eg)
    s = _sin_descuento(ctx, hum, mod=mod)
    return (P, ctx, {"dias_humedos": sorted(hum), "agua_p75": eg.get("agua_paute_p75_30d"), "serieMazar": s}) if s else None


def c_escala_grande_ambas(P, ctx, mod):
    eg = escala_grande(); hum = _humedos_zcit(eg) & _humedos_agua(eg)
    s = _sin_descuento(ctx, hum, mod=mod)
    return (P, ctx, {"dias_humedos": sorted(hum), "serieMazar": s}) if s else None


def c_escala_grande_alguna_media(P, ctx, mod):
    eg = escala_grande(); hum = _humedos_zcit(eg) | _humedos_agua(eg)
    s = _sin_descuento(ctx, hum, fuerza=0.5, mod=mod)
    return (P, ctx, {"dias_humedos": sorted(hum), "serieMazar": s}) if s else None


def _factor_estacional(cual, E):
    """Cuánto cambia el caudal esperado en los meses de la temporada pronosticada: 1 − peso·(P(bajo lo normal) − P(sobre lo normal))."""
    x = (E or {}).get(cual) or {}
    if not isinstance(x.get("bajo"), (int, float)) or not isinstance(x.get("sobre"), (int, float)): return None
    return max(0.7, min(1.3, 1 - float(E.get("peso", 0.3)) * (x["bajo"] - x["sobre"])))


def c_temporada_amazonia_seca(P, ctx, mod):
    """Pronóstico estacional (OMM): diciembre–febrero con lluvias bajo lo normal en la Amazonía y mixtas en los Andes.
    Los días del pronóstico que caen en esos meses se multiplican por el factor de cada cuenca (Paute y Coca)."""
    E = _leer(os.path.join(DIR, "estacional.json"), {})
    meses = set(E.get("meses") or [])
    fp, fc = _factor_estacional("paute", E), _factor_estacional("coca", E)
    sm, sc = ctx.get("serieMazar"), ctx.get("serieCoca")
    if not meses or fp is None or fc is None or not sm: return None
    fut = _dias_futuros(max(len(sm), len(sc or [])))
    dentro = [k for k, d in enumerate(fut) if int(d[5:7]) in meses]
    if not dentro: return None   # todavía ningún día del pronóstico cae en la temporada: igual al titular
    sm2 = [round(v * fp, 4) if k in dentro else v for k, v in enumerate(sm)]
    ctx["serieMazar"] = sm2; out = {"serieMazar": sm2, "factor_paute": round(fp, 3), "dias_temporada": len(dentro)}
    if sc:
        sc2 = [round(v * fc, 4) if k in dentro else v for k, v in enumerate(sc)]
        ctx["serieCoca"] = sc2; out.update({"serieCoca": sc2, "factor_coca": round(fc, 3)})
    return P, ctx, out


_cand_3nov("temporada_amazonia_seca", c_temporada_amazonia_seca, "Temporada dic–feb: Amazonía más seca (OMM)",
           "El pronóstico estacional multimodelo de la OMM para diciembre–febrero da 40–70 % de probabilidad de lluvias bajo "
           "lo normal en la Amazonía (Coca Codo) e influencia mixta en los Andes (Paute). Bajar el caudal esperado de esos "
           "meses (Paute ×0,955, Coca ×0,88) debe reducir el error a 14+ días cuando el pronóstico llega a diciembre. "
           "Los datos se leen de laboratorio/estacional.json (luego, Copernicus C3S cada mes).",
           origen="Claude 2026-11-11 (Luis: pronóstico estacional OMM/ClimaTTic)")


def _estacional_c3s():
    """Pronóstico de temporada de Copernicus C3S (multimodelo) que publica DataLab Ec cada mes: {"meses": {"AAAA-MM":
    {"paute": {"bajo", "sobre"}, "coca": {...}}}}. None si no está disponible."""
    try:   # el robot es solo biblioteca estándar (sin requests); el servidor pide un User-Agent propio
        import urllib.request
        req = urllib.request.Request("https://datalabecuador.com/d/c/estacional.json", headers={"User-Agent": "DataLab Ec"})
        E = json.loads(urllib.request.urlopen(req, timeout=30).read())
        return E if isinstance(E, dict) and isinstance(E.get("meses"), dict) and E["meses"] else None
    except Exception:
        return None


def c_temporada_c3s(P, ctx, mod):
    """Cada día del pronóstico cuyo mes tenga pronóstico C3S cambia su caudal esperado: × (1 − 0,3·(P bajo − P sobre)),
    entre 0,7 y 1,3, por separado para el Paute (Mazar) y el Coca."""
    E = _estacional_c3s()
    sm, sc = ctx.get("serieMazar"), ctx.get("serieCoca")
    if not E or not sm: return None
    def fac(cual, dia):
        x = (E["meses"].get(dia[:7]) or {}).get(cual) or {}
        if not isinstance(x.get("bajo"), (int, float)) or not isinstance(x.get("sobre"), (int, float)): return None
        return max(0.7, min(1.3, 1 - 0.3 * (x["bajo"] - x["sobre"])))
    fut = _dias_futuros(max(len(sm), len(sc or [])))
    fp = [fac("paute", d) for d in fut]; fc = [fac("coca", d) for d in fut]
    if not any(f is not None for f in fp + fc): return None
    sm2 = [round(v * fp[k], 4) if k < len(fp) and fp[k] is not None else v for k, v in enumerate(sm)]
    ctx["serieMazar"] = sm2; out = {"serieMazar": sm2, "dias_con_c3s": sum(f is not None for f in fp),
                                    "sistemas": len(E.get("sistemas") or [])}
    if sc:
        sc2 = [round(v * fc[k], 4) if k < len(fc) and fc[k] is not None else v for k, v in enumerate(sc)]
        ctx["serieCoca"] = sc2; out["serieCoca"] = sc2
    return P, ctx, out


def c_temporada_nino_coca(P, ctx, mod):
    """Con el mar de El Niño 1+2 en su tercio más cálido en oct–nov (este año: el más cálido desde 1981), el río Coca de
    diciembre a febrero se toma ×0,85; el Paute no cambia (en Mazar la historia no muestra la señal). Solo para la
    temporada dic 2026–feb 2027: otro año habría que volver a mirar el mar."""
    sc = ctx.get("serieCoca")
    if not sc: return None
    fut = _dias_futuros(len(sc))
    dentro = [k for k, d in enumerate(fut) if "2026-12-01" <= d <= "2027-02-28"]
    if not dentro: return None
    sc2 = [round(v * 0.85, 4) if k in dentro else v for k, v in enumerate(sc)]
    ctx["serieCoca"] = sc2
    return P, ctx, {"serieCoca": sc2, "dias_temporada": len(dentro)}


_OR11 = "Claude 2026-11-11 (Luis: probar todo con la historia de Copernicus)"
_cand_3nov("temporada_c3s", c_temporada_c3s, "Temporada mes a mes según Copernicus C3S (multimodelo)",
           "El pronóstico de temporada de Copernicus C3S (hasta 9 sistemas, publicado por DataLab Ec cada mes) da para cada "
           "mes la probabilidad de lluvia bajo / sobre lo normal en las cuencas del Paute y del Coca. Multiplicar el caudal "
           "esperado de cada día por 1 − 0,3·(P bajo − P sobre) debe bajar el error a 14+ días. Con 3 sistemas (11 nov) "
           "el Paute sale más lluvioso de lo normal (al revés de lo que muestra la historia en años de mar cálido) y el Coca "
           "más seco en nov–dic (como la historia); este candidato mide quién tiene razón en el Paute.", origen=_OR11)
_cand_3nov("temporada_nino_coca", c_temporada_nino_coca, "El Niño costero: río Coca ×0,85 en dic–feb",
           "Prueba con 44 temporadas de ERA5 (dic 1981–feb 2025): con el mar de El Niño 1+2 en su tercio más cálido en oct–nov, la lluvia "
           "de dic–feb en la cuenca del Coca fue 9,1 mm/día contra 11,0 en los años fríos (r −0,42); en el Paute 7,6 contra "
           "8,7 (r −0,35), pero el caudal de Mazar 2010–2025 no muestra la señal (r 0,04), así que solo se toca el Coca. "
           "Octubre y lo que va de noviembre de 2026 es lo más cálido desde 1981: el caudal del Coca de dic–feb debe venir ~15 % bajo el titular.",
           origen=_OR11)


def c_temporada_nino_paute(P, ctx, mod):
    """Luis 27 nov 2026 (en sombra): El Niño costero seca la cuenca del Paute. Desde mañana hasta el 28 feb 2027 el
    caudal esperado de Mazar se toma ×0,8. CONGELADO 2026-11-27 (el factor no se reajusta)."""
    sm = ctx.get("serieMazar")
    if not sm: return None
    fut = _dias_futuros(len(sm))
    dentro = [k for k, d in enumerate(fut) if k >= 1 and d <= "2027-02-28"]
    if not dentro: return None
    sm2 = [round(v * 0.8, 4) if k in dentro else v for k, v in enumerate(sm)]
    ctx["serieMazar"] = sm2
    return P, ctx, {"serieMazar": sm2, "dias_temporada": len(dentro)}


_cand_3nov("temporada_nino_paute", c_temporada_nino_paute, "El Niño costero: caudal de Mazar ×0,8 hasta feb",
           "Backtest 11 nov (ERA5 1981–2025): con el mar de El Niño 1+2 en su tercio cálido en oct–nov, la lluvia de dic–feb en "
           "el Paute fue 7,6 mm/día contra 8,7 en años fríos (r −0,35); en 1997–98 6,6 y en 2015–16 6,0. Oct–nov 2026 es lo más "
           "cálido desde 1981. Ojo: el caudal de Mazar 2010–2025 no mostró la señal (r 0,04); el motivo real es la verificación del 27 nov: en noviembre el caudal que predice el titular para Mazar sale 1,22× el real "
           "a 1 día, 1,32× a 3 y 1,28× a 7 (mediana; IC90 a 3 días 0,90–1,68 incluye 1, solo ~3 semanas; puede tener otra causa). Si el exceso sigue, "
           "tomar el caudal futuro ×0,8 hasta feb 2027 debe bajar el error de cota a 3–14 días. CONGELADO 2026-11-27.",
           origen="Claude 2026-11-27 (Luis: probar en sombra el ajuste de El Niño para el Paute)")


def c_temporada_nino_coca_dic(P, ctx, mod):
    """Luis 27 nov 2026 (en sombra): reactivación de temporada_nino_coca, que la regla de permanencia retiró el 25–26 nov
    antes de que empezara su temporada. Ahora solo corre desde el 1 dic (día de la corrida), así su edad para la regla de
    14 días empieza cuando de verdad actúa. Mismo factor ×0,85 del Coca dic 2026–feb 2027. CONGELADO 2026-11-27."""
    if _dias_futuros(1)[0] < "2026-12-01": return None
    return c_temporada_nino_coca(P, ctx, mod)


_cand_3nov("temporada_nino_coca_dic", c_temporada_nino_coca_dic, "El Niño costero: río Coca ×0,85 en dic–feb (desde el 1 dic)",
           "Igual que temporada_nino_coca (ERA5 1981–2025: con Niño 1+2 cálido en oct–nov la lluvia dic–feb del Coca baja de 11,0 "
           "a 9,1 mm/día, r −0,42), que se retiró sin medirse. Verificación 27 nov: en noviembre el titular acierta el Coca a 1–7 "
           "días (predicho/real 1,00–1,03) y exagera ~7 % a 14 días; el ×0,85 solo se justifica si en diciembre aparece la sequía "
           "de los años de El Niño. Corre desde el 1 dic. CONGELADO 2026-11-27.",
           origen="Claude 2026-11-27 (Luis: reactivar en sombra el ajuste del Coca)")


def c_temporada_nino_ambos(P, ctx, mod):
    """Luis 27 nov 2026 (en sombra): los dos ajustes de El Niño juntos. Paute ×0,8 desde el día 1 hasta el 28 feb 2027
    (temporada_nino_paute) y Coca ×0,85 en los días de dic 2026–feb 2027 (temporada_nino_coca). CONGELADO 2026-11-27."""
    out = {}
    r = c_temporada_nino_paute(P, ctx, mod)
    if r: P, ctx, o = r; out.update(o)
    r = c_temporada_nino_coca(P, ctx, mod)
    if r: P, ctx, o = r; out["serieCoca"] = o["serieCoca"]; out["dias_coca"] = o["dias_temporada"]
    return (P, ctx, out) if out else None


_cand_3nov("temporada_nino_ambos", c_temporada_nino_ambos, "El Niño costero: Paute ×0,8 y Coca ×0,85 juntos",
           "Combina temporada_nino_paute (caudal de Mazar ×0,8 desde mañana hasta feb; en noviembre el titular exagera el caudal "
           "de Mazar 1,2–1,35×) y temporada_nino_coca (Coca ×0,85 en dic–feb; historia ERA5 de años con Niño 1+2 cálido). Mide "
           "si secar las dos cuencas a la vez mejora la cota de Mazar a 3–14 días más que cada ajuste por separado. "
           "CONGELADO 2026-11-27.", origen="Claude 2026-11-27 (Luis: un candidato con el ajuste en ambos ríos)")


def c_temporada_nino_paute_70(P, ctx, mod):
    """Luis 29 nov 2026 (en sombra): El Niño de 2026 es más fuerte que los de 2015 y 2023 del backtest, así que la
    sequía del Paute puede ser mayor que el −20 % de temporada_nino_paute. Caudal esperado de Mazar ×0,7 desde mañana
    hasta el 28 feb 2027. CONGELADO 2026-11-29 (el factor no se reajusta)."""
    sm = ctx.get("serieMazar")
    if not sm: return None
    fut = _dias_futuros(len(sm))
    dentro = [k for k, d in enumerate(fut) if k >= 1 and d <= "2027-02-28"]
    if not dentro: return None
    sm2 = [round(v * 0.7, 4) if k in dentro else v for k, v in enumerate(sm)]
    ctx["serieMazar"] = sm2
    return P, ctx, {"serieMazar": sm2, "dias_temporada": len(dentro)}


_cand_3nov("temporada_nino_paute_70", c_temporada_nino_paute_70, "El Niño costero: caudal de Mazar ×0,7 hasta feb",
           "Variante más seca de temporada_nino_paute. Verificación 29 nov (paute_predicciones, nov): el caudal que predice "
           "el titular sale 1,15× el real a 1 día (28 días), 1,45× a 3 (26) y 1,45× a 7 (22); son ~4 semanas, no días "
           "independientes. Inamhi: lluvia de la Amazonía −20 a −40 %. Ojo: el 0,7 se eligió mirando noviembre (sesgo de "
           "selección); solo cuentan los días desde el 30 nov. CONGELADO 2026-11-29.",
           origen="Claude 2026-11-29 (Luis: probar en sombra un Niño más fuerte que 2015/2023 en el Paute)")


# ---------- Luis 27 nov: "armalo en base a como ha operado el Cenace esta semana" ----------
def _veces_filo(par, n):
    """Paute real (Celec, MW medio del día) ÷ lo que daría a filo de agua ese día (caudal de entrada de Mazar + cuenca
    intermedia, con las mismas constantes del titular). Últimos n días completos de Celec."""
    kms, b, eta = par["k_molino_sopladora"], par["beta_cuenca_intermedia"], par["eficiencia_mazar"]
    out = []
    for _, v in _celec_dias(n):
        try:
            real = (v["maz"] + v["mol"] + v["sop"]) / 24
            filo = v["q"] * (0.00981 * eta * max(20.0, v["c"] - v["am"]) + kms) + kms * b * v["q"]
            if filo > 50 and real > 0: out.append(real / filo)
        except Exception:
            continue
    return out


def _con_filo(P, ctx, mod, n):
    par = mod.get("_par")
    if not par: return None
    dias = _celec_dias(1)
    try:   # revisor 27 nov: si calibrar dejó de completar Celec, no se mide con días viejos
        if not dias or (datetime.fromisoformat(str(mod.get("_ts"))[:10]).date() - datetime.fromisoformat(dias[-1][0]).date()).days > 2: return None
    except Exception:
        return None
    xs = _veces_filo(par, n)
    if len(xs) < max(1, n - 1): return None
    v = sorted(xs)[len(xs) // 2]
    v = round(max(0.8, min(3.0, v)), 3)
    ctx["pauteFilo"] = v
    return P, ctx, {"pauteFilo": v, "veces_dias": [round(x, 2) for x in xs]}


def c_cenace_filo_semana(P, ctx, mod): return _con_filo(P, ctx, mod, 5)
def c_cenace_filo_ultimo(P, ctx, mod): return _con_filo(P, ctx, mod, 1)


_OR27 = "Claude 2026-11-27 (Luis: 'armalo en base a como ha operado el Cenace esta semana')"
_cand_3nov("cenace_filo_semana", c_cenace_filo_semana, "Paute como lo opera el Cenace: mediana de la semana × filo de agua",
           "Desde el 23 nov el Cenace no da al Paute lo que pide la demanda: lo tiene parado de madrugada y lo prende en la tarde y la "
           "noche. Medido con Celec, el Paute generó 2,05 / 1,70 / 1,53 / 1,63 veces lo que permitía el agua que entra (23–26 nov) y "
           "~1,0 el 27. El titular supuso 782 MW el 26 (real 593) y 737 el 27 (real ~370), y a 1 día dijo −85 cm cuando Mazar subió 7. "
           "Aquí el Paute queda topado en (mediana de los últimos 5 días de Celec) × filo de agua. Método CONGELADO 2026-11-27 "
           "(el múltiplo se mide cada día, la regla no cambia).", origen=_OR27)
_cand_3nov("cenace_filo_ultimo", c_cenace_filo_ultimo, "Paute como lo opera el Cenace: el múltiplo del último día × filo de agua",
           "Igual que cenace_filo_semana pero con el múltiplo del último día completo de Celec (más rápido para seguir un cambio de "
           "operación, como el paso de ~1,6 a ~1,0 del 27 nov; más ruidoso). CONGELADO 2026-11-27.", origen=_OR27)


_OR9B = "Claude 2026-11-09 (escala grande: ZCIT y humedad; Luis: aplicar al laboratorio de Mazar)"
_cand_3nov("zcit_sur_lluvia_paute", c_zcit_sur_lluvia_paute, "Ramal sur de la ZCIT activo: lluvia del Paute sin descuento",
           "El 9 nov hubo tormentas que ningún modelo anticipó, con el ramal sur de la ZCIT activo frente a la costa. Si el "
           "pronóstico marca ramal sur activo (81° u 85° O) un día de los próximos 7 (o hoy, para los días 1–2), la subida de "
           "caudal que promete la lluvia del ECMWF en el Paute se toma sin el descuento de 0,72. Debe bajar el error a 3–7 días "
           "en los episodios húmedos.", origen=_OR9B)
_cand_3nov("agua_paute_alta", c_agua_paute_alta, "Mucha agua en el aire sobre el Paute: lluvia sin descuento",
           "Si el agua precipitable pronosticada sobre la cuenca del Paute está por encima de su percentil 75 de los últimos "
           "30 días, ese día la lluvia del ECMWF se toma sin el descuento de 0,72 (los modelos se quedan cortos cuando el aire "
           "está muy cargado).", origen=_OR9B)
_cand_3nov("escala_grande_ambas", c_escala_grande_ambas, "Ramal sur Y aire cargado: lluvia sin descuento",
           "Más exigente: solo los días con las dos señales a la vez (menos falsas alarmas).", origen=_OR9B)
_cand_3nov("escala_grande_alguna_media", c_escala_grande_alguna_media, "Ramal sur O aire cargado: medio descuento",
           "Más suave: con cualquiera de las dos señales, la mitad del efecto (descuento de ~0,84 en vez de 0,72).", origen=_OR9B)
# ---------------------------------------------------------------- Cerebro 9 nov (aprobado por Luis, 7 nov: "que ellos propongan y el laboratorio ejecute")
# Mazar 9 nov: lidera memoria_mitad_coca_real (+5,3 %, 42 casos, 5 días); coca_rio_real gana a 7 días (+35 %); el domingo
# Mazar casi no turbinó y Amaluza prestó 1,66 hm³ (embalse_combinado lo descuenta). Hoy el guardián ve Paute en 299 MW de
# 00:00 a 06:00 frente a 676 del modelo (el domingo 642 frente a 353): el total de Paute falla ±300 MW el mismo día.
_OR_C9 = "cerebro 2026-11-09 (aprobado por Luis)"


def c_combinado_coca_real(P, ctx, mod):
    """embalse_combinado (déficit de Amaluza) + memoria de 48 h a la mitad + río Coca real desde el día 2."""
    return _combinar(P, ctx, mod, c_embalse_combinado, c_memoria_mitad, _coca_real_desde_dia2)


def c_semana_costa_lluviosa(P, ctx, mod):
    """demanda medida (con media memoria) + aguaceros de Guayaquil −100 MW + embalse combinado."""
    # revisor (9 nov): la demanda base de demanda_real_mem sale de las últimas 72 h, así que la referencia de aguaceros es
    # la fracción de días ≥ 30 mm de esa ventana (f0−3 … f0), no la de la semana anterior
    return _combinar(P, ctx, mod, c_demanda_real_mem, lambda P_, c_, m_: _lluvia_gye30(P_, c_, m_, ref_ventana=3), c_embalse_combinado)


def _paute_medido_hoy(ts):
    """Complejo Paute (Paute + Sopladora + Mazar) medido por Cenace hoy desde las 00:00 (MW medios) y las horas cubiertas.
    Solo datos ya publicados antes de la corrida (serie_cenace.json, la guarda el robot en esta misma corrida)."""
    pl = ((_leer_json_lab("serie_cenace.json") or {}).get("plantas") or {}).get(str(ts)[:10]) or {}
    h = float(pl.get("horas") or 0)
    # Auditor 10 nov: Cenace no lista a Mazar cuando está en 0 MW (10 nov: 14,5 h sin la clave) y el candidato no corría
    # desde el 9 nov 17:00. Con Paute y Sopladora presentes (la fuente respondió), Mazar ausente = 0.
    if h < 4 or not all(isinstance(pl.get(k), (int, float)) for k in ("Paute", "Sopladora")):
        return None, h
    mz = pl.get("Mazar") if isinstance(pl.get("Mazar"), (int, float)) else 0.0
    return (pl["Paute"] + pl["Sopladora"] + mz) / h, h


def _forma_dia(ts, horas):
    """Cociente (promedio del día completo) ÷ (promedio de 00:00 a 00:00 + horas) de la generación hidráulica total de
    Cenace en los días completos anteriores guardados (≤ 3). Aproxima la forma del día de Paute (Cenace no da la curva
    por central). Mediana; None si no hay ningún día anterior con ≥ 44 medias horas."""
    pts = (_leer_json_lab("serie_cenace.json") or {}).get("puntos") or {}
    hoy = str(ts)[:10]
    lim = f"{int(horas):02d}:{'30' if horas - int(horas) >= 0.5 else '00'}"
    por = {}
    for k, v in pts.items():
        if k[:10] < hoy and isinstance(v.get("h"), (int, float)):
            por.setdefault(k[:10], []).append((k[11:16], v["h"]))
    rs, Hs = [], []
    for d, xs in por.items():
        if len(xs) < 44:
            continue
        Hs.append(len(xs) / 2.0)
        tot = sum(x for _, x in xs) / len(xs)
        par_ = [x for t, x in xs if t < lim]
        if len(par_) >= 4 and sum(par_) > 0:
            rs.append(tot / (sum(par_) / len(par_)))
    if not rs:
        return None, None
    rs.sort(); Hs.sort()
    return rs[len(rs) // 2], Hs[len(Hs) // 2]


def c_paute_guardian_dia0(P, ctx, mod):
    """Día 0: el total del complejo Paute = lo medido hoy por Cenace desde las 00:00 × la forma del día (cociente día
    completo / tramo medido, mediana de los días anteriores, acotado a 0,8–1,25). La diferencia con lo que el titular
    pone hoy entra como corte equivalente del día 0 (más corte = menos demanda para Paute). Días 1+ = titular."""
    try:
        med, h = _paute_medido_hoy(mod.get("_ts"))
        if med is None:
            return None
        forma, H = _forma_dia(mod.get("_ts"), h)
        if forma is None or H - h < 2:
            return None
        forma = max(0.8, min(1.25, forma))
        objetivo = med * forma                                   # promedio del día completo
        resto = med * (forma * H - h) / (H - h)                  # lo que falta del día (la cota de la corrida ya trae lo medido)
        modelo0 = mod.get("_tit_paute0")
        if not isinstance(modelo0, (int, float)) or resto < 0:
            return None
        dif = (modelo0 - resto) * (24 - h) / 24                  # solo pesa la parte del día 0 que aún no pasó (revisor)
        if abs(dif) < 10:
            return None
        plan = list(ctx.get("cutPlan") or []); plan += [None] * max(0, 61 - len(plan))
        dia = ctx["diaSemana0"] % 7
        v = plan[0] if isinstance(plan[0], (int, float)) and not isinstance(plan[0], bool) else (P["cut"] if (not ctx.get("cutDias") or ctx["cutDias"][dia]) else 0)
        plan[0] = round(v + dif, 1)
        ctx["cutPlan"] = plan
        return P, ctx, {"cutPlan": plan[:15], "paute_medido_hoy_mw": round(med, 1), "horas_medidas": h,
                        "forma_dia": round(forma, 3), "paute_dia0_objetivo_mw": round(objetivo, 1), "paute_resto_dia_mw": round(resto, 1), "horas_dia_ref": H,
                        "paute_dia0_titular_mw": round(modelo0, 1)}
    except Exception:
        return None


_cand_3nov("combinado_coca_real", c_combinado_coca_real, "Embalse combinado + media memoria + río Coca real desde el día 2",
           "Idea 'combinado_coca_real' del cerebro de Mazar del 9 nov: junta al mejor a 1 día (memoria a la mitad, de "
           "memoria_mitad_coca_real: +5,3 %, 42 casos), al que gana a 7 días (río Coca real: coca_rio_real +35 %; aquí desde el "
           "día 2 para no tocar mañana) y la causa del error del domingo 8 nov (Amaluza prestó 1,66 hm³: embalse_combinado). "
           "Atacan errores distintos (hoy, días 2+, reparto). Piezas sueltas ya en sombra: embalse_combinado, memoria_mitad, "
           "coca_rio_real.", origen=_OR_C9)
_cand_3nov("semana_costa_lluviosa", c_semana_costa_lluviosa, "Demanda medida + aguaceros de Guayaquil + embalse combinado",
           "Idea 'semana_costa_lluviosa' del cerebro de Mazar del 9 nov para los aguaceros pronosticados del 12–14 nov en "
           "Guayaquil: demanda_real_mem (demanda medida de Cenace, media memoria) + lluvia_gye30 (≥ 30 mm → −100 MW) + "
           "embalse_combinado. La demanda baja con aguaceros y Mazar turbina menos. Ojo: demanda_real_mem ya lleva la máxima "
           "de Guayaquil (un día lluvioso es más fresco): puede contar dos veces parte del efecto; comparar con sus piezas "
           "sueltas (demanda_real_mem, lluvia_gye30, embalse_combinado).", origen=_OR_C9)
_cand_3nov("paute_guardian_dia0", c_paute_guardian_dia0, "Paute del día 0 según lo medido hoy por Cenace",
           "Idea 'paute_guardian_dia0' del cerebro de Mazar del 9 nov: el total del complejo Paute falla ±300 MW el mismo día "
           "(domingo 8 nov 642 medidos vs 353 del modelo; lunes 9 nov 00–06 h 299 vs 676) y el modelo no usa lo ya medido. "
           "Aquí el día 0 usa lo medido por Cenace desde las 00:00 (Paute + Sopladora + Mazar, MW medios) × la forma del día "
           "(cociente día completo / tramo medido de la hidráulica total de los días anteriores; Cenace no publica la curva "
           "por central), acotada a 0,8–1,25; como la cota de la corrida ya trae las horas medidas, se usa lo que FALTA del día "
           "(med·(forma·H − h)/(H − h)) y la diferencia con el titular entra como corte equivalente del día 0 por (24 − h)/24 "
           "(revisor 9 nov). Necesita ≥ 4 h medidas hoy "
           "(no corre a las 00:17 ni a las 02:17). Simplificación: la idea pedía la forma de Paute de 7 días; solo se guardan "
           "3 días de la curva total.", origen=_OR_C9)


# ---------------------------------------------------------------- Gemini 9 nov (segundo auditor; revisor Claude independiente: aprobado con cambios)
def c_memoria_mitad_coca_real_autoajuste_comp(P, ctx, mod):
    return _combinar(P, ctx, mod, c_memoria_mitad_coca_real, c_autoajuste_completo)


CANDIDATOS["memoria_mitad_coca_real_autoajuste_comp"] = {
    "f": c_memoria_mitad_coca_real_autoajuste_comp, "promocion": "luis", "origen": "Gemini 2026-11-09",
    "nombre": "Media memoria + Coca real + autoajuste entero",
    "hipotesis": "Sumar el autoajuste medido entero al líder a 1 día (memoria_mitad_coca_real: +5,3 %, 42 casos, 5 días) baja "
                 "el pesimismo a 5–7 días (autoajuste_completo: +36 % a 7 días en las mismas corridas). Hay que comprobar si "
                 "conserva la ganancia a 1 día: la estimación aditiva del revisor da −1,4 % a 1 día (el autoajuste entero solo va "
                 "−8,6 % a 1 día)."}


def _humedos_zcit_oeste(eg, umbral=0.0):
    """Días con ramal sur activo Y viento del oeste a 850 hPa en 81° O (u > umbral, km/h)."""
    fut = _dias_futuros(8); z = eg.get("zcit_sur") or {}; u = eg.get("u850") or {}
    return {k for k, d in enumerate(fut) if k >= 1 and (z.get(d) or {}).get("activo") and ((u.get(d) or {}).get("81W") or -99) > umbral}


def c_zcit_sur_con_oeste(P, ctx, mod):
    eg = escala_grande(); hum = _humedos_zcit_oeste(eg)
    s = _sin_descuento(ctx, hum, mod=mod)
    return (P, ctx, {"dias_humedos": sorted(hum), "u850": eg.get("u850"), "serieMazar": s}) if s else None


def c_zcit_oeste_y_agua(P, ctx, mod):
    eg = escala_grande(); hum = _humedos_zcit_oeste(eg) & _humedos_agua(eg)
    s = _sin_descuento(ctx, hum, mod=mod)
    return (P, ctx, {"dias_humedos": sorted(hum), "serieMazar": s}) if s else None


_OR10 = "Claude 2026-11-10 (retador Argón: el ramal sur sale activo 9 de 10 días; pedir también viento del oeste; Luis aprobó)"
_cand_3nov("zcit_sur_con_oeste", c_zcit_sur_con_oeste, "Ramal sur + viento del oeste: lluvia del Paute sin descuento",
           "Versión más exigente de zcit_sur_lluvia_paute: solo los días con ramal sur activo Y viento del oeste a 850 hPa "
           "en 81° O (como en la crecida del 31 oct–2 nov). Menos días húmedos, menos falsas alarmas.", origen=_OR10)
_cand_3nov("zcit_oeste_y_agua", c_zcit_oeste_y_agua, "Ramal sur + oeste + aire cargado sobre el Paute",
           "La más exigente: ramal sur activo, viento del oeste en 81° O y agua precipitable sobre el Paute sobre su p75.", origen=_OR10)


# ---------------------------------------------------------------- Cerebro de Mazar e investigador, 10 nov (aprobación permanente de Luis, 7 nov)
# Lunes 9 nov: tras un domingo casi apagado (Celec maz 248 MWh) Mazar turbinó 2.332 MWh ≈ viernes 1.814 + reposición de
# Amaluza (1,66 hm³ ≈ 530 MWh). mazar_domingo_parado explica ~36 de los 75 cm; los ~40 cm restantes = base de día laboral.
_OR_C10 = "cerebro 2026-11-10 (aprobado por Luis)"
_F_NOCHE = os.path.join(DIR, "noche_mazar.json")


def _es_feriado_pasado(dia, manual):
    # misma lista que robot.FERIADOS_PASADOS (copiada para no importar robot.py desde el laboratorio) + feriados del manual
    fer = {"2026-01-01", "2026-02-16", "2026-02-17", "2026-04-03", "2026-05-01", "2026-05-25", "2026-08-10", "2026-10-09"}
    return dia in (fer | set(((manual or {}).get("feriados") or {}).keys()))


def _mazar_mwh_dia(dia):
    """MWh de Mazar de un día completo: Celec si ya está; si no, Cenace (≥ 20 h medidas, escalado a 24 h). None si no hay."""
    cel = _leer_json_lab(F_CELEC_DIA) or {}
    if isinstance((cel.get(dia) or {}).get("maz"), (int, float)):
        return float(cel[dia]["maz"])
    pl = ((_leer_json_lab("serie_cenace.json") or {}).get("plantas") or {}).get(dia) or {}
    h = float(pl.get("horas") or 0)
    if h >= 20 and isinstance(pl.get("Paute"), (int, float)):
        return float(pl.get("Mazar") or 0.0) * 24.0 / h
    return None


def _base_laboral_mwh(hoy, manual, n=14):
    """Último día laboral completo (lunes a viernes, sin feriado, sin corte registrado/planificado y con Mazar ≥ 300 MWh)
    en el Celec diario ANTERIOR a hoy. Devuelve (MWh, día)."""
    cel = _leer_json_lab(F_CELEC_DIA) or {}
    cortes = dict(((manual or {}).get("cortes_plan") or {})); cortes.update((manual or {}).get("cortes_registro") or {})
    for d in sorted(cel, reverse=True)[:n]:
        if d >= hoy: continue
        x = cel[d]
        try:
            wd = datetime.fromisoformat(d).weekday()       # 0 = lunes
        except Exception:
            continue
        if wd >= 5 or _es_feriado_pasado(d, manual) or (cortes.get(d) or 0) > 0: continue
        if isinstance(x.get("maz"), (int, float)) and x["maz"] >= 300:
            return float(x["maz"]), d
    return None, None


def _base_laboral(P, ctx, mod, disparo_cenace=False):
    """Idea 'domingo_parado_base_laboral' (cerebro) / 'lunes_laboral_mas_reposicion' (investigador): el primer día laboral
    después de un domingo o feriado con Mazar parado (< 300 MWh), Mazar turbina como el último día laboral completo (Celec),
    no con el reparto del modelo. Se aplica al día objetivo k (0 si hoy es ese día laboral; 1 si hoy es domingo/feriado con
    Mazar parado según Cenace de hoy y mañana es laboral) cambiando el caudal neto de ese día por la diferencia entre el
    turbinado del titular y el de la base laboral (vía memoria). Si no corresponde, el titular sin cambios."""
    sin_cambio = (P, ctx, {"memoria": list(ctx.get("memoria") or [])})
    par = mod.get("_par"); qt = mod.get("_tit_qt"); ts = mod.get("_ts")
    if not par or not qt or not ts:
        return None
    manual = (_leer_json_lab("datos.json") or {}).get("manual") or {}
    hoy_dt = _ts_dt(ts); hoy = hoy_dt.date().isoformat(); ayer = (hoy_dt.date() - timedelta(days=1)).isoformat()
    fer = ctx.get("feriados") or []
    dia0 = ctx.get("diaSemana0", 1) % 7                    # 0 = domingo
    def laboral(k):                                         # día k del horizonte: lunes a viernes y no feriado
        dsem = (dia0 + k) % 7
        return dsem not in (0, 6) and not (k < len(fer) and fer[k])
    k = None
    if laboral(0):
        ay = (dia0 - 1) % 7
        if ay == 0 or _es_feriado_pasado(ayer, manual):
            if disparo_cenace:   # lunes_laboral_cenace (cerebro 18 nov): misma fuente a los dos lados (Cenace), no Celec
                m = _cenace_mazar_mwh(ayer, 20); ref = _cenace_ultimo_laboral(ayer, manual)
                if m is not None and ref and m < 0.5 * ref: k = 0
            else:
                m = _mazar_mwh_dia(ayer)
                if m is not None and m < 300: k = 0
    elif (dia0 == 0 or (fer and fer[0])) and laboral(1):
        pl = ((_leer_json_lab("serie_cenace.json") or {}).get("plantas") or {}).get(hoy) or {}
        h = float(pl.get("horas") or 0)
        if disparo_cenace:
            m = _cenace_mazar_mwh(hoy, 4); ref = _cenace_ultimo_laboral(hoy, manual)
            if m is not None and ref and m < 0.5 * ref: k = 1
        elif h >= 4 and isinstance(pl.get("Paute"), (int, float)) and float(pl.get("Mazar") or 0.0) * 24.0 / h < 300: k = 1
    if k is None:
        return sin_cambio
    base, dia_base = _base_laboral_mwh(hoy, manual)
    if base is None:
        return sin_cambio
    kmz = 0.00981 * par["eficiencia_mazar"] * max(20.0, float(ctx["cota"]) - float(ctx.get("amaluzaCota") or 1975.0))
    q_base = base / 24.0 / kmz                              # m³/s de un día laboral
    dq = -(q_base - float(qt[k]))                            # más turbinado = menos caudal neto en Mazar
    corr = [0.0] * 60; corr[k] = dq
    if k == 1:   # revisor 10 nov: el "día 0" del simulador va de la hora de la corrida a +24 h; la parte que cae en el día
        # laboral (hora/24) también turbina como día laboral (si no, la cota a 1 día de una corrida de domingo no cambia)
        corr[0] = -(q_base - float(qt[0])) * ((hoy_dt.hour + hoy_dt.minute / 60.0) / 24.0)
    m = _sumar_memoria(ctx, corr)
    return P, ctx, {"memoria": m, "base_laboral_mwh": round(base, 1), "dia_base": dia_base, "dia_objetivo": k,
                    "q_base_m3s": round(q_base, 2), "q_titular_m3s": round(float(qt[k]), 2)}


def c_base_laboral_lunes(P, ctx, mod):
    return _base_laboral(P, ctx, mod)


def c_domingo_parado_base_laboral(P, ctx, mod):
    return _combinar(P, ctx, mod, c_mazar_domingo_parado, _base_laboral)


def _noche_medida(ts, ctx, mod):
    """Una medida limpia por noche: si Cenace da Mazar ≤ 5 MW medios desde las 00:00 (≥ 5 h medidas) y hay cotas del robot
    cerca de las 00:00 y de ese momento (±1,5 h), la subida de la cota es el caudal de entrada. Se guarda la primera medida
    del día (corrida de 05:00–09:59) en laboratorio/noche_mazar.json; las corridas siguientes del mismo día la reutilizan.
    Solo datos anteriores a la corrida."""
    ahora = _ts_dt(ts); hoy = ahora.date().isoformat()
    reg = _leer(_F_NOCHE, {}) or {}
    if hoy in reg:
        return reg[hoy]
    if not (5 <= ahora.hour <= 9):
        return None
    pl = ((_leer_json_lab("serie_cenace.json") or {}).get("plantas") or {}).get(hoy) or {}
    h = float(pl.get("horas") or 0)
    if h < 5 or not isinstance(pl.get("Paute"), (int, float)):
        return None
    mz = float(pl.get("Mazar") or 0.0) / h
    if mz > 5:
        reg[hoy] = {"mazar_mw": round(mz, 1), "q": None}; _escribir(_F_NOCHE, dict(sorted(reg.items())[-40:])); return reg[hoy]
    runs = []
    for x in _leer(os.path.join("registro", "predicciones.json"), []) or []:
        try:
            if isinstance(x.get("cota"), (int, float)) and _ts_dt(x["ts"]) < ahora: runs.append((_ts_dt(x["ts"]), float(x["cota"])))
        except Exception:
            continue
    medianoche = datetime.fromisoformat(hoy + "T00:00")
    c0 = [r for r in runs if 0 <= (r[0] - medianoche).total_seconds() <= 3 * 3600]   # revisor: solo desde las 00:00 (antes Mazar pudo turbinar)
    if not c0:
        return None
    t0, z0 = min(c0, key=lambda r: (r[0] - medianoche).total_seconds())
    dt_d = (ahora - t0).total_seconds() / 86400
    if dt_d < 4 / 24:
        return None
    cota = float(mod.get("_cota_obs", ctx["cota"]))          # la observada, no la que deja otra pieza (revisor)
    pend = (cota - z0) / dt_d                                 # m/día
    q = pend * _dvdz({"cota": cota}, mod) / 0.0864
    reg[hoy] = {"mazar_mw": round(mz, 1), "desde": t0.isoformat(timespec="minutes"), "hasta": str(ts)[:16],
                "pendiente_m_dia": round(pend, 3), "q": round(q, 2)}
    _escribir(_F_NOCHE, dict(sorted(reg.items())[-40:]))
    return reg[hoy]


def c_entrada_noche_mazar0(P, ctx, mod):
    """Idea 'entrada_noche_mazar0' (cerebro 10 nov, respuesta al encargo del 3 nov): con Mazar ≤ 5 MW de madrugada, la
    subida de la cota mide el caudal de entrada. Caudal de los días 0–1 = promedio entre el del titular y el medido, solo
    si difieren > 6 m³/s. Si no hay medida limpia hoy, el titular sin cambios."""
    sin_cambio = (P, ctx, {"memoria": list(ctx.get("memoria") or [])})
    ts = mod.get("_ts"); qin = mod.get("_tit_qin")
    if not ts or not qin:
        return None
    n = _noche_medida(ts, ctx, mod)
    if not n or not isinstance(n.get("q"), (int, float)):
        return sin_cambio
    mem = list(ctx.get("memoria") or [])
    corr = [0.0] * 60; usados = []
    for k in (0, 1):
        q_mod = float(qin[k]) + (float(mem[k]) if k < len(mem) and isinstance(mem[k], (int, float)) else 0.0)
        if abs(n["q"] - q_mod) > 6:
            corr[k] = (n["q"] - q_mod) / 2.0; usados.append(round(q_mod, 1))
    if not usados:
        return sin_cambio
    m = _sumar_memoria(ctx, corr)
    return P, ctx, {"memoria": m, "q_noche_m3s": n["q"], "q_titular_m3s": usados}


def c_tres_medidos(P, ctx, mod):
    return _combinar(P, ctx, mod, c_demanda_real_mem, c_entrada_noche_mazar0, c_embalse_combinado)   # revisor: el embalse al final (cambia la cota)


_cand_3nov("domingo_parado_base_laboral", c_domingo_parado_base_laboral, "Domingo parado + el lunes Mazar turbina como día laboral",
           "Ideas del cerebro de Mazar ('domingo_parado_base_laboral') y del investigador ('lunes_laboral_mas_reposicion') del 10 nov: "
           "el lunes 9 nov Mazar turbinó 2.332 MWh ≈ viernes (1.814) + reposición de Amaluza (~530). mazar_domingo_parado explica "
           "~36 de los 75 cm de error; aquí, además, el primer día laboral tras un domingo o feriado con Mazar < 300 MWh, la base de "
           "Mazar = el último Celec de día laboral completo (lunes a viernes, sin feriado ni cortes, ≥ 300 MWh), no el reparto del "
           "modelo. Reparo del retador (Argón): el modelo no copia MWh, reparte por demanda; el error podría ser Paute total "
           "subestimado. Por eso se mide también la pieza sola (base_laboral_lunes).", origen=_OR_C10)
_cand_3nov("base_laboral_lunes", c_base_laboral_lunes, "El lunes Mazar turbina como el último día laboral (pieza sola)",
           "Pieza sola de domingo_parado_base_laboral: solo la base de día laboral (sin el domingo parado ni la reposición de "
           "Amaluza). Corre siempre; cambia solo el día objetivo (0 o 1) cuando corresponde.", origen=_OR_C10)
_cand_3nov("entrada_noche_mazar0", c_entrada_noche_mazar0, "Caudal de hoy medido de madrugada con Mazar apagado",
           "Idea del cerebro de Mazar del 10 nov (encargo del 3 nov: el titular va ~1 día atrasado con el caudal): si Cenace da "
           "Mazar ≤ 5 MW desde las 00:00, la subida de la cota es el caudal de entrada (10 nov: 0,84 m/día ≈ 50 m³/s frente a 43 "
           "del modelo). Una medida limpia por noche (corrida de 05:00–09:59, ≥ 5 h medidas, guardada en noche_mazar.json); días "
           "0–1 = promedio entre el caudal del titular y el medido si difieren > 6 m³/s. Simplificación: se exige Mazar ≤ 5 MW en "
           "todo lo medido desde las 00:00 hasta esa corrida.", origen=_OR_C10)
_cand_3nov("tres_medidos", c_tres_medidos, "Amaluza + demanda medida + caudal de madrugada",
           "Idea 'tres_medidos' del cerebro de Mazar del 10 nov: cada pieza cambia un supuesto por una medida distinta "
           "(embalse_combinado: Amaluza; demanda_real_mem: demanda; entrada_noche_mazar0: caudal). Sin sumar corrige_error, "
           "sesgos, patron_historico ni intermedia_fija (pierden). Estricta: solo corre cuando embalse_combinado corre "
           "(déficit de Amaluza > 0,05 hm³).", origen=_OR_C10)


# ---------------------------------------------------------------- Gemini 10 nov (segundo auditor; revisor Claude independiente: aprobado con cambios)
def c_memoria_mitad_coca_real_intermedia(P, ctx, mod):
    return _combinar(P, ctx, mod, c_memoria_mitad_coca_real, c_intermedia_fija)


CANDIDATOS["memoria_mitad_coca_real_intermedia"] = {
    "f": c_memoria_mitad_coca_real_intermedia, "promocion": "luis", "origen": "Gemini 2026-11-10",
    "nombre": "Media memoria + Coca real + ríos entre presas fijos",
    "hipotesis": "Sumar el aporte fijo de los ríos entre presas (balance de Celec, mediana de 14 días, como intermedia_fija) a "
                 "memoria_mitad_coca_real (hoy −1,6 % a 1 día con 51 casos; +11 % a 2 días) reduce el pesimismo en días secos. "
                 "Revisor: armado con las piezas existentes (el cálculo propio de Gemini usaba salidas negativas y no descontaba "
                 "lo que presta Amaluza)."}


# ---------------------------------------------------------------- Importación de Colombia (Luis, 10 nov: "ser más proactivos")
# El 10 nov la importación pasó de ~5 a ~205 MW (promedio del día) y Mazar casi no generó (35 MW vs 100 MW el 9):
# la cota se sostuvo y el titular falló −46 cm a 1 día porque usa la importación promedio de las últimas 24 h.
F_COLOMBIA = os.path.join("laboratorio", "colombia.json")


def colombia():
    """Embalses de Colombia (% de volumen útil del sistema) y precio de bolsa (XM, datos públicos, ~1 día de retraso).
    Caché de 12 h; si XM no responde se usa lo guardado. Nunca rompe la corrida."""
    import time, urllib.request
    c = _leer(F_COLOMBIA, {})
    if c.get("_t") and time.time() - float(c["_t"]) < 12 * 3600:
        return c
    hoy = datetime.now().date()

    def q(metric):
        cuerpo = {"MetricId": metric, "Entity": "Sistema", "StartDate": (hoy - timedelta(days=30)).isoformat(), "EndDate": hoy.isoformat()}
        req = urllib.request.Request("https://servapibi.xm.com.co/daily", data=json.dumps(cuerpo).encode(),
                                     headers={"Content-Type": "application/json", "User-Agent": "DataLabEc"})
        j = json.load(urllib.request.urlopen(req, timeout=20))
        return {it["Date"]: float(it["DailyEntities"][0]["Value"]) for it in j.get("Items", []) if it.get("DailyEntities")}
    try:
        emb, pre = q("PorcVoluUtilDiar"), q("PPPrecBolsNaci")
        c = {"_t": time.time(), "fuente": "XM (servapibi.xm.com.co): PorcVoluUtilDiar y PPPrecBolsNaci, Sistema",
             "embalses_pct": {k: round(v * 100, 1) for k, v in sorted(emb.items())},
             "precio_bolsa_cop_kwh": {k: round(v, 1) for k, v in sorted(pre.items())}}
        _escribir(F_COLOMBIA, c)
    except Exception:
        pass
    return c


def _importacion_reciente(horas):
    """Importación media (MW) de las últimas `horas` según la serie de medias horas del Cenace (la misma que usa el robot)."""
    pts = (_leer("serie_cenace.json", {}) or {}).get("puntos") or {}
    ks = sorted(pts)[-2 * horas:]
    v = [float(pts[k].get("i") or 0) for k in ks if isinstance(pts[k], dict)]
    return (sum(v) / len(v)) if len(v) >= horas else None


def c_importacion_6h(P, ctx, mod):
    v = _importacion_reciente(6)
    if v is None:
        return None
    imp = int(min(450, max(0, round(v / 5) * 5)))
    P["imp"] = imp
    return P, ctx, {"imp": imp}


CANDIDATOS["importacion_6h"] = {
    "f": c_importacion_6h, "promocion": "luis", "origen": "Claude 2026-11-10 (pedido de Luis: anticipar el despacho)",
    "nombre": "Importación de Colombia de las últimas 6 h",
    "hipotesis": "El titular usa la importación promedio de 24 h y la mantiene fija; cuando Colombia empieza o deja de vender "
                 "(10 nov: ~5 → ~205 MW, Mazar 100 → 35 MW, error −46 cm a 1 día) reacciona con casi un día de retraso. Con las "
                 "últimas 6 h el modelo ve el cambio de despacho el mismo día y baja el error a 1–3 días."}


# ---------------------------------------------------------------- Coca Codo y las crecidas del río (Luis, 10 nov)
# Historia (oct 2025 – nov 2026, registro/coca_rio.json y ccs_turbinado.json, horario): con el río Coca bajo ~600 m³/s de
# promedio diario Coca Codo turbina casi lleno (disponibilidad 0,95–0,97 entre 300 y 600); los paros por crecida llegan
# con el río alto: 600–750 → 0,92; 750–1.200 → 0,83 (paros de 4–11 h: 10 y 14 nov 2025, 28 nov 2025, 11 y 21 may 2026);
# ≥ 1.200 → 0,42 (21 may 2026, 2.784 m³/s). Con el río bajo 900 m³/s por hora, paros solo 0,3–5 % de las horas (otras
# causas). El titular solo recorta Coca Codo a la mitad si el caudal equivalente pasa de 450 (casi nunca) o con el paro de
# hoy. Este candidato usa el pronóstico GloFAS del río (coca_predicciones.json: q0 × serie diaria) para anticipar el paro.
def _disp_ccs(rio):
    if rio is None: return 1.0
    if rio < 600: return 1.0
    if rio < 750: return 0.92
    if rio < 1200: return 0.83
    return 0.5


def c_coca_crecida_historia(P, ctx, mod):
    pr = _leer(os.path.join("registro", "coca_predicciones.json"), [])
    if not isinstance(pr, list) or not pr: return None
    u = pr[-1]; q0 = u.get("q0"); serie = u.get("serie") or []
    if not q0 or not serie: return None
    rio = [q0 * s for s in serie]
    f_rio = [_disp_ccs(r) for r in rio]
    if all(f >= 0.999 for f in f_rio):
        return P, ctx, {"rio_max_pronosticado": round(max(rio)), "sin_cambio": True}
    base = ctx.get("ccsFactor") or [1.0] * len(f_rio)
    n = max(len(base), len(f_rio))
    nuevo = [round(base[min(d, len(base) - 1)] * (f_rio[d] if d < len(f_rio) else 1.0), 3) for d in range(n)]
    ctx["ccsFactor"] = nuevo
    return P, ctx, {"ccsFactor": nuevo, "rio_max_pronosticado": round(max(rio))}


CANDIDATOS["coca_crecida_historia"] = {
    "f": c_coca_crecida_historia, "promocion": "luis", "origen": "Claude 2026-11-11 (pedido de Luis: anticipar el paro de Coca Codo)",
    "nombre": "Coca Codo: paro por crecida según el pronóstico del río",
    "hipotesis": "Con el pronóstico del río Coca (GloFAS) se anticipa la menor disponibilidad de Coca Codo por crecida "
                 "(calibrada con un año de datos horarios: 0,92 a 600–750 m³/s, 0,83 a 750–1.200, 0,5 sobre 1.200), "
                 "en vez de esperar a que el paro ocurra; si Coca Codo da menos, Mazar debe turbinar más."}


# ---------------------------------------------------------------- Cerebro de Mazar 11 nov (aprobación permanente de Luis, 7 nov)
_OR_C11 = "cerebro 2026-11-11 (aprobado por Luis)"


def _laborales_previos(hoy, manual, n, atras=12):
    """Los n últimos días laborales completos ANTERIORES a hoy en el Celec diario (lunes a viernes, sin feriado ni corte
    registrado/planificado, con maz, mol y sop). A diferencia de _base_laboral_mwh, acepta días con Mazar flojo."""
    cel = _leer_json_lab(F_CELEC_DIA) or {}
    cortes = dict(((manual or {}).get("cortes_plan") or {})); cortes.update((manual or {}).get("cortes_registro") or {})
    lim = (datetime.fromisoformat(hoy) - timedelta(days=atras)).date().isoformat()
    out = []
    for d in sorted(cel, reverse=True):
        if d >= hoy: continue
        if d < lim or len(out) >= n: break
        x = cel[d] or {}
        try:
            wd = datetime.fromisoformat(d).weekday()
        except Exception:
            continue
        if wd >= 5 or _es_feriado_pasado(d, manual) or (cortes.get(d) or 0) > 0: continue
        if all(isinstance(x.get(k), (int, float)) for k in ("maz", "mol", "sop")):
            out.append((d, x))
    return out


def c_mazar_media_2d(P, ctx, mod):
    """Idea 'mazar_media_2d' (cerebro 11 nov): Mazar alterna días fuertes y flojos (8–10 nov: 248, 2.332 y 795 MWh) según
    si Molino toma el agua de Mazar o de Amaluza; el reparto del titular no sigue esa alternancia. En las próximas 48 h (días 0 y 1
    del simulador, si son laborales) Mazar turbina el promedio de los 2 últimos días laborales del Celec, vía memoria (como base_laboral_lunes:
    así se atiende el reparo del retador de que el motor no fija MWh). Desde el día 2 y días no laborales = titular."""
    sin_cambio = (P, ctx, {"memoria": list(ctx.get("memoria") or [])})
    par = mod.get("_par"); qt = mod.get("_tit_qt"); ts = mod.get("_ts")
    if not par or not qt or len(qt) < 3 or not ts:
        return None
    manual = (_leer_json_lab("datos.json") or {}).get("manual") or {}
    hoy = _ts_dt(ts).date().isoformat()
    dias = _laborales_previos(hoy, manual, 2)
    if len(dias) < 2:
        return None
    mwh = sum(float(x["maz"]) for _, x in dias) / 2.0
    kmz = 0.00981 * par["eficiencia_mazar"] * max(20.0, float(ctx["cota"]) - float(ctx.get("amaluzaCota") or 1975.0))
    q_base = mwh / 24.0 / kmz
    fer = ctx.get("feriados") or []
    dia0 = ctx.get("diaSemana0", 1) % 7
    corr = [0.0] * 60; usados = []
    for k in (0, 1):   # días 0–1 del simulador = las próximas 48 h (el plazo "1 día" es el fin del día 0)
        if (dia0 + k) % 7 in (0, 6) or (k < len(fer) and fer[k]): continue
        corr[k] = -(q_base - float(qt[k])); usados.append(k)
    if not usados:
        return sin_cambio
    m = _sumar_memoria(ctx, corr)
    return P, ctx, {"memoria": m, "mazar_media_mwh": round(mwh, 1), "dias_base": [d for d, _ in dias],
                    "dias_objetivo": usados, "q_base_m3s": round(q_base, 2), "q_titular_m3s": [round(float(qt[k]), 2) for k in usados]}


def c_balance_3_laborales(P, ctx, mod):
    """Pieza medible de la idea 'balance_medido' (cerebro 11 nov). El titular arma la demanda para que Paute genere su
    promedio ponderado de ~10 días (vida media 3 días, con fines de semana y los cortes de esa ventana); aquí Paute parte
    del promedio de los 3 últimos días laborales del Celec (Mazar + Molino + Sopladora), sin cortes, quitándole el patrón
    de cada día (deltaDia) para no contarlo dos veces. Demanda = la del titular + (base de 3 laborales − (Paute del
    titular + sus cortes)). Coca Codo, térmica, otras e importación = titular (el retador: el balance ya cierra por
    construcción; lo que cambia es la ventana)."""
    fis = mod.get("_fisica") or {}; ts = mod.get("_ts")
    pp = fis.get("paute_prom_mw")
    cs = ((mod.get("_datos_robot") or {}).get("cortes_semana_medida") or {}).get("mw_promedio")
    if not ts or not isinstance(pp, (int, float)) or not isinstance(cs, (int, float)) or not isinstance(P.get("demanda"), (int, float)):
        return None
    try:   # revisor: con Celec caído > 3 días el titular no usa esta física
        if (_ts_dt(ts).date() - datetime.fromisoformat(str(fis.get("actualizado"))[:10]).date()).days > 3: return None
    except Exception:
        return None
    det = {x.get("dia"): x.get("paute_mw") for x in (fis.get("detalle") or []) if isinstance(x, dict)}   # misma fuente que paute_prom_mw
    manual = (_leer_json_lab("datos.json") or {}).get("manual") or {}
    hoy = _ts_dt(ts).date().isoformat()
    dias = _laborales_previos(hoy, manual, 3)
    if len(dias) < 3:
        return None
    dd = ctx.get("deltaDia") or [0.0] * 7
    if len(dd) != 7:
        return None
    vals = [(float(det[d]) if isinstance(det.get(d), (int, float)) else (float(x["maz"]) + float(x["mol"]) + float(x["sop"])) / 24.0)
            - float(dd[(datetime.fromisoformat(d).weekday() + 1) % 7]) for d, x in dias]
    base = sum(vals) / 3.0
    delta = max(-400.0, min(400.0, base - (float(pp) + float(cs))))   # tope: un dato raro del Celec no puede mover más de 400 MW
    P["demanda"] = round(float(P["demanda"]) + delta, 1)
    return P, ctx, {"demanda": P["demanda"], "paute_base_3lab_mw": round(base, 1), "paute_titular_mw": pp,
                    "cortes_titular_mw": cs, "dias_base": [d for d, _ in dias]}


_cand_3nov("mazar_media_2d", c_mazar_media_2d, "Mazar de las próximas 48 h = promedio de los 2 últimos días laborales",
           "Idea del cerebro de Mazar del 11 nov: Mazar alterna días fuertes y flojos (Mazar fue ~1,5 %, 11,3 % y 4,2 % del "
           "complejo el 8, 9 y 10 nov, Celec) y el reparto del titular no sigue esa alternancia; el titular falla menos a 2 días (0,26 m) que a 1 "
           "(0,29 m). Próximas 48 h (días 0–1 del simulador), si son laborales: turbinado de Mazar = promedio Celec de los 2 últimos días laborales (9–10 nov: "
           "1.563 MWh), aplicado como corrección de caudal (memoria). Reparo del retador (Carbon): el motor no fija MWh; por "
           "eso se hace como base_laboral_lunes.", origen=_OR_C11)
_cand_3nov("balance_3_laborales", c_balance_3_laborales, "Paute parte de los 3 últimos días laborales (no de ~10 días ponderados)",
           "Pieza de la idea 'balance_medido' del cerebro de Mazar del 11 nov: la demanda se fija para que Paute parta del "
           "promedio de los 3 últimos días laborales sin cortes (Celec, sin el patrón de cada día), en vez del promedio "
           "ponderado de ~10 días con fines de semana y cortes. Reparo del retador: la térmica y 'otras' ya se miden cada "
           "corrida y el balance cierra por construcción; la otra pieza (térmica + otras = total − Coca − Paute − importación) "
           "no cambiaría la trayectoria, así que no se pone sola.", origen=_OR_C11)


# ---------------------------------------------------------------- Cerebro de Mazar 12 nov (aprobación permanente de Luis, 7 nov)
_OR_C12 = "cerebro 2026-11-12 (aprobado por Luis)"
F_BALANCE_DIA = os.path.join("registro", "balance_diario.json")
F_GEN_HIST = os.path.join("registro", "generacion_hist.json")


def _mazar_madrugada_mw(ts):
    """Mazar medio (MW) de hoy desde las 00:00 hasta las ~06:00 según el Cenace acumulado (registro/generacion_hist.json:
    [horas medidas, MWh acumulados]). Usa el último punto con ≤ 6,5 h y ≤ la hora de la corrida; exige ≥ 5 h medidas.
    Solo datos anteriores a la corrida. Devuelve (MW, horas) o (None, None)."""
    ahora = _ts_dt(ts); hoy = ahora.date().isoformat()
    h_corr = ahora.hour + ahora.minute / 60.0
    serie = ((_leer_json_lab(F_GEN_HIST) or {}).get("plantas") or {}).get(hoy) or []
    pts = [(float(h), x) for h, x in serie if isinstance(h, (int, float)) and isinstance(x, dict)
           and float(h) <= min(6.5, h_corr) and isinstance(x.get("Mazar"), (int, float))]
    if not pts:
        return None, None
    h, x = max(pts, key=lambda p: p[0])
    if h < 5:
        return None, None
    return float(x["Mazar"]) / h, h


def c_mazar_noche_dia0(P, ctx, mod):
    """Idea 'mazar_noche_dia0' (cerebro 12 nov): si Cenace da Mazar ≥ 60 MW medios de 00:00 a ~06:00, el turbinado de
    Mazar del día 0 del simulador (las próximas 24 h) = esa media × 24 h, vía memoria (reparo del retador: el motor no
    fija MWh; se hace como mazar_media_2d). Si no, el titular sin cambios."""
    sin_cambio = (P, ctx, {"memoria": list(ctx.get("memoria") or [])})
    par = mod.get("_par"); qt = mod.get("_tit_qt"); ts = mod.get("_ts")
    if not par or not qt or not ts:
        return None
    mw, h = _mazar_madrugada_mw(ts)
    if mw is None or mw < 60:
        return sin_cambio
    kmz = 0.00981 * par["eficiencia_mazar"] * max(20.0, float(ctx["cota"]) - float(ctx.get("amaluzaCota") or 1975.0))
    q_noche = mw / kmz                                       # m³/s turbinados con esa potencia media
    corr = [0.0] * 60; corr[0] = -(q_noche - float(qt[0]))   # más turbinado = menos caudal neto en Mazar
    m = _sumar_memoria(ctx, corr)
    return P, ctx, {"memoria": m, "mazar_madrugada_mw": round(mw, 1), "horas_medidas": h,
                    "q_madrugada_m3s": round(q_noche, 2), "q_titular_dia0_m3s": round(float(qt[0]), 2)}


def c_paute_repone_importacion(P, ctx, mod):
    """Idea 'paute_repone_importacion' (cerebro 12 nov): la base de Paute del titular (promedio ponderado de ~10 días de
    Celec, vida media 3 días) baja los días en que Colombia vende y al día siguiente el titular dice de más. Aquí, cada día
    de esa ventana con importación de Colombia ≥ 150 MW (balance diario Cenace) cuenta como Paute real + (importación − 5 MW),
    con los mismos pesos; la demanda sube en esa diferencia (como balance_3_laborales). Si ningún día importó, = titular."""
    fis = mod.get("_fisica") or {}; ts = mod.get("_ts")
    det = [x for x in (fis.get("detalle") or []) if isinstance(x, dict) and isinstance(x.get("peso"), (int, float))]
    if not ts or not det or not isinstance(P.get("demanda"), (int, float)):
        return None
    try:   # con Celec caído > 3 días el titular no usa esta física
        if (_ts_dt(ts).date() - datetime.fromisoformat(str(fis.get("actualizado"))[:10]).date()).days > 3: return None
    except Exception:
        return None
    bal = _leer_json_lab(F_BALANCE_DIA) or {}
    hoy = _ts_dt(ts).date().isoformat()
    sw = sum(float(x["peso"]) for x in det)
    extra, dias = 0.0, []
    for x in det:
        d = x.get("dia")
        if not d or d >= hoy: continue
        imp = (bal.get(d) or {}).get("imp_col")
        if isinstance(imp, (int, float)) and imp >= 150:
            extra += float(x["peso"]) * (float(imp) - 5.0); dias.append(d)
    if sw <= 0:
        return None
    if float(P.get("imp") or 0) >= 150:   # revisor: con un pulso de importación hoy Paute vuelve a bajar; no se sube la base
        return P, ctx, {"demanda": P["demanda"], "dias_importacion": [], "importando_hoy": True}
    if not dias:
        return P, ctx, {"demanda": P["demanda"], "dias_importacion": []}
    delta = min(300.0, extra / sw)
    P["demanda"] = round(float(P["demanda"]) + delta, 1)
    return P, ctx, {"demanda": P["demanda"], "paute_extra_mw": round(delta, 1), "dias_importacion": dias}


def _opcional(f):
    """Pieza que, si no corre (devuelve None), deja todo igual (para combinaciones no estrictas)."""
    def g(P, ctx, mod):
        return f(P, ctx, mod) or (P, ctx, {})
    return g


def c_medido_dia0(P, ctx, mod):
    """Combinación 'medido_dia0' (cerebro 12 nov): turbinado de madrugada (mazar_noche_dia0) + base de Paute sin el hueco
    de la importación (paute_repone_importacion) + caudal medido de madrugada con Mazar apagado (entrada_noche_mazar0; sus
    umbrales y los de mazar_noche_dia0 se excluyen) + deuda de Amaluza (embalse_combinado, al final porque cambia la cota;
    solo cuando corre)."""
    r = _combinar(P, ctx, mod, c_mazar_noche_dia0, c_paute_repone_importacion, c_entrada_noche_mazar0)
    if not r:
        return None
    P, ctx, cam = r
    par = mod.get("_par") or {}
    # revisor: si mazar_noche_dia0 ya fijó el turbinado del día 0, la demanda extra de paute_repone_importacion haría
    # turbinar más a Mazar ese mismo día (doble conteo): se devuelve ese caudal en el día 0.
    if cam.get("mazar_madrugada_mw") is not None and (cam.get("paute_extra_mw") or 0) > 0 and par.get("k_molino_sopladora"):
        kmz = 0.00981 * par["eficiencia_mazar"] * max(20.0, float(mod.get("_cota_obs", ctx["cota"])) - float(ctx.get("amaluzaCota") or 1975.0))
        corr = [0.0] * 60; corr[0] = float(cam["paute_extra_mw"]) / (kmz + float(par["k_molino_sopladora"]))
        cam["memoria"] = _sumar_memoria(ctx, corr); cam["devuelto_dia0_m3s"] = round(corr[0], 2)
    r = _opcional(c_embalse_combinado)(P, ctx, mod)
    P, ctx, c2 = r; cam.update(c2)
    return P, ctx, cam


_cand_3nov("mazar_noche_dia0", c_mazar_noche_dia0, "Mazar de las próximas 24 h = su media de madrugada (si ≥ 60 MW)",
           "Idea del cerebro de Mazar del 12 nov (causa principal del investigador): el 11 nov Mazar turbinó 2.474 MWh y el "
           "titular suponía ~1.550–1.900 (dijo de más 0,90 m). La madrugada ya avisaba: el 12 nov Mazar iba a 135 MW medios de "
           "00:00 a 06:00 (Cenace). Si la media de madrugada (≥ 5 h medidas) es ≥ 60 MW, el día 0 del simulador turbina esa "
           "media × 24 h, vía memoria. Reparo del retador (Carbon): el motor no fija MWh (atendido: corrección de caudal) y "
           "extrapolar la madrugada puede perder (se mide justamente eso).", origen=_OR_C12)
_cand_3nov("paute_repone_importacion", c_paute_repone_importacion, "Base de Paute sin el hueco de los días con importación",
           "Idea del cerebro de Mazar del 12 nov: los días con importación de Colombia (6 nov 209,5 MW; 10 nov 213,7 MW) Paute "
           "genera menos (10 nov: 780 MW) y el promedio ponderado del titular queda bajo; al día siguiente Paute se enciende "
           "(11 nov: 1.087 MW) y el titular dice de más. Cada día de la ventana con importación ≥ 150 MW cuenta como Paute + "
           "(importación − 5 MW), mismos pesos; la demanda sube en esa diferencia (tope 300 MW). Revisor: si hoy se importa "
           "≥ 150 MW no corrige (el pulso de hoy vuelve a bajar a Paute).", origen=_OR_C12)
_cand_3nov("medido_dia0", c_medido_dia0, "Madrugada medida + Paute sin importación + caudal de madrugada + Amaluza",
           "Combinación 'medido_dia0' del cerebro de Mazar del 12 nov: cada pieza mide algo distinto (turbinado de hoy, base de "
           "Paute, caudal y deuda de Amaluza). embalse_combinado solo cuando corre (si no, el resto igual). Revisor: sin doble "
           "conteo del turbinado del día 0 cuando corren a la vez la madrugada y la base de Paute.", origen=_OR_C12)


# ---------------------------------------------------------------- Gemini 12 nov (segundo auditor; revisor Claude independiente: aprobados con cambios)
def c_sin_autoajuste_y_autoajuste_largo(P, ctx, mod):
    """Sin autoajuste en los días 0–1; desde el día 2 el autoajuste medido entero (ratio_mediana, 0,5–1,3) aproximado como
    corrección de caudal en la memoria (recoge ~90 % del efecto de autoajuste_completo, según el revisor)."""
    r = (mod.get("ajuste_info") or {}).get("ratio_mediana")
    if not isinstance(r, (int, float)) or r <= 0:
        return None
    r_comp = max(0.5, min(1.3, float(r)))
    ctx["ajuste"] = 1.0
    qt_list = mod.get("_tit_qt") or [60.0]
    qt_avg = sum(qt_list) / len(qt_list)
    sm = ctx.get("serieMazar") or [1.0]
    q0 = float(P.get("qMazar") or 40.0)                   # revisor: sin doble factor de la serie
    corr = [0.0] * 60
    for d in range(2, 60):
        dq = q0 * float(sm[min(d, len(sm) - 1)]) - qt_avg
        if dq < 0:
            corr[d] = max(-80.0, min(80.0, dq * (r_comp - 1.0)))
    m = _sumar_memoria(ctx, corr)
    return P, ctx, {"ajuste": 1.0, "memoria": m}


def c_coca_mitad_autoajuste_comp_largo(P, ctx, mod):
    return _combinar(P, ctx, mod, c_coca_mitad, c_sin_autoajuste_y_autoajuste_largo)   # revisor: combinación limpia


CANDIDATOS["sin_autoajuste_y_autoajuste_largo"] = {
    "f": c_sin_autoajuste_y_autoajuste_largo, "promocion": "luis", "origen": "Gemini 2026-11-12",
    "nombre": "Sin autoajuste corto + autoajuste entero desde el día 2",
    "hipotesis": "Quitar el autoajuste en los días 0–1 (como sin_autoajuste: 0,394 vs 0,409 m a 1 día) y aplicar el autoajuste "
                 "medido entero desde el día 2 (como autoajuste_completo: 0,481/0,783 m a 5/7 días vs 0,671/1,387 del titular) "
                 "mejora el corto y el mediano plazo. Revisor: esos datos de 5–7 días son del régimen con ratio < 1; desde el "
                 "12 nov el ratio es > 1 (1,39) y el autoajuste entero empuja a más pesimismo; es una aproximación por caudal "
                 "(~90 % del efecto); a 1–2 días es igual a sin_autoajuste; si se promueve, la memoria del robot pisaría la corrección."}
CANDIDATOS["coca_mitad_autoajuste_comp_largo"] = {
    "f": c_coca_mitad_autoajuste_comp_largo, "promocion": "luis", "origen": "Gemini 2026-11-12",
    "nombre": "Coca a mitad + sin autoajuste corto + autoajuste entero desde el día 2",
    "hipotesis": "coca_mitad (0,401/0,271/0,327 m a 1/2/3 días vs 0,409/0,277/0,333 del titular) + sin_autoajuste_y_autoajuste_largo. "
                 "Revisor: se armó como combinación de las dos piezas (la versión de Gemini aplicaba además media corrección el "
                 "día 1 sin justificarla); la mejora a 5–10 días depende del autoajuste, que hoy empuja al revés."}


# ---------------------------------------------------------------- Cerebro de Mazar 13 nov (aprobación permanente de Luis, 7 nov)
F_DESGLOSE = os.path.join(DIR, "desglose_7d.json")


def _desglose_otras_cortes(P, ctx, k, qc):
    """'otras' (MW) y cortes (MW) que el robot usa al inicio del día k (misma fórmula que simular() en robot.py, con t = k)."""
    out = {}
    q0 = float(P.get("qCoca") or 0)
    rf = min(1.35, max(0.8, qc / q0)) if q0 > 0 else 1.0
    otr = ctx.get("otrasRios") or {}
    se = list(otr.get("serie") or [])
    if se:
        sv = float(se[min(k, len(se) - 1)])
        other = float(P.get("other") or 0) * ((1 - float(otr.get("frac") or 0)) * rf + float(otr.get("frac") or 0) * sv)
    else:
        other = float(P.get("other") or 0) * rf
    out["otras_mw_aprox"] = round(other, 1)
    plan = ctx.get("cutPlan") or []
    dia = (ctx.get("diaSemana0", 1) + k) % 7
    if k < len(plan) and isinstance(plan[k], (int, float)) and not isinstance(plan[k], bool):
        cut = plan[k]
    else:
        cd = ctx.get("cutDias")
        cut = P.get("cut") if (not cd or cd[dia]) else 0
    out["cortes_mw"] = round(float(cut or 0), 1)
    return out


F_ENTRADAS = os.path.join(DIR, "entradas_por_corrida.json")


def _registrar_entradas(ts, P, ctx, d_tit, mod):
    """Registro 'entradas_por_corrida' (retador de Mazar 13 dic, Fable; auditor 13 dic). En CADA corrida (no solo la de 05 h como
    desglose_7d) guarda las entradas con que arrancó el titular y su trayectoria a 1/3/7/14 días, para poder atribuir los saltos
    del número grande (p. ej. −0,9 a −1,4 m a 14 días el 12 dic 15:00 y el 13 dic 00:00) a una entrada concreta: caudal de
    partida (qin del día 0, sin memoria), demanda base, Coca (caudal y MW aproximados del día 0), 'otras', térmica, importación,
    cortes, factores del Paute y del Coca de los días 0–7 (la lluvia prevista ya convertida) y la memoria. Solo lo que se sabía
    en la corrida: sin datos del futuro. No cambia nada. Guarda 14 días."""
    reg = _leer(F_ENTRADAS, {}) or {}
    if ts in reg:
        return
    def _n(x, r=2):
        try: return round(float(x), r)
        except Exception: return None
    qc0 = float(P["qCoca"]) * float((ctx.get("serieCoca") or [1.0])[0]) if P.get("qCoca") is not None else None
    fac0 = float((ctx.get("ccsFactor") or [1.0])[0])
    reg[ts] = {"q_entrada0_m3s": _n(d_tit[0]["qin"], 1), "demanda_mw": _n(P.get("demanda"), 1), "q_coca0_m3s": _n(qc0, 1) if qc0 is not None else None,
               "coca0_mw_aprox": _n(min(5 * qc0, 1200) * (0.5 if qc0 > 450 else 1) * fac0, 1) if qc0 is not None else None, "otras_mw": _n(P.get("other"), 1),
               "termica_mw": _n(P.get("therm"), 1), "importacion_mw": _n(P.get("imp"), 1), "cortes_manual_mw": _n(P.get("cut"), 1),
               "serie_paute_0_7": [_n(x, 3) for x in (ctx.get("serieMazar") or [])[:8]],
               "serie_coca_0_7": [_n(x, 3) for x in (ctx.get("serieCoca") or [])[:8]],
               "memoria_0_3": [_n(x, 3) for x in (ctx.get("memoria") or [])[:4]] if ctx.get("memoria") else None,
               "cota0": _n(ctx.get("cota"), 2),
               "titular_cota": {str(k): _n(d_tit[k]["cota"], 2) for k in (1, 3, 7, 14) if k < len(d_tit)}}
    try:   # líder de Mazar 14 dic: los cortes que el titular APLICA cada día (plan o cut × cut_dias), no manual.cut (que con
        # todos los días en false registraba 300 MW que el modelo no usa)
        cd = [_desglose_otras_cortes(P, ctx, k, 0.0)["cortes_mw"] for k in range(8)]
        reg[ts]["cortes_mw"] = cd[0]; reg[ts]["cortes_mw_0_7"] = cd
    except Exception:
        reg[ts]["cortes_mw"] = None
    lim = (_ts_dt(ts) - timedelta(days=14)).isoformat(timespec="minutes")
    _escribir(F_ENTRADAS, {k: v for k, v in sorted(reg.items()) if k >= lim}, compacto=True)


def _registrar_desglose(ts, P, ctx, par, d_tit):
    """Registro 'desglose_7d' (cerebro 13 nov): de la primera corrida de 05:00–07:59 de cada día, lo que el titular supone
    para los días 0–7 (el 0 desde el 14 nov): Paute (MW), Coca Codo (MW, aproximado con la serie diaria del río y el factor de paro), turbinado de
    Mazar (m³/s y MWh aproximados con la caída Mazar–Amaluza), caudal de entrada (m³/s, sin memoria) y cota. Valores al
    inicio de cada día de la simulación (paso de 6 h; dentro del día la demanda es la misma). Solo registro: no cambia nada."""
    h = int(str(ts)[11:13])
    if not 5 <= h <= 7:
        return
    reg = _leer(F_DESGLOSE, {}) or {}
    dia = str(ts)[:10]
    if dia in reg:
        return
    eta = float(par.get("eficiencia_mazar") or 0.9); amC = float(ctx.get("amaluzaCota") or 1980.0)
    sc = list(ctx.get("serieCoca") or []); fac = list(ctx.get("ccsFactor") or [])
    filas = []
    d0 = datetime.fromisoformat(dia).date()
    for k in list(range(0, 8)) + [10, 14, 20, 27]:   # cerebro 14 nov: también el día 0; cerebro 15 nov: y los días 10, 14, 20 y 27
        if k >= len(d_tit): break
        x = d_tit[k]
        qc = float(P.get("qCoca") or 0) * (float(sc[min(k, len(sc) - 1)]) if sc else 1.0)
        f = float(fac[min(k, len(fac) - 1)]) if fac else 1.0
        ccs = min(5 * qc, 1200) * (0.5 if qc > 450 else 1) * f
        mwh = float(x["qturb"]) * 0.00981 * eta * max(20.0, float(x["cota"]) - amC) * 24
        fila = {"dia": k, "fecha": (d0 + timedelta(days=k)).isoformat(), "cota": round(float(x["cota"]), 2), "paute_mw": round(float(x["paute"]), 1),
                "coca_mw_aprox": round(ccs, 1), "q_coca_m3s": round(qc, 1), "mazar_turb_m3s": round(float(x["qturb"]), 1),
                "mazar_mwh_aprox": round(mwh), "q_entrada_m3s": round(float(x["qin"]), 1)}
        try:   # cerebro 22 nov (registro): 'otras' y cortes por día, como los arma el robot al inicio del día (solo registro)
            fila.update(_desglose_otras_cortes(P, ctx, k, qc))
        except Exception:
            pass
        filas.append(fila)
    reg[dia] = {"ts": ts, "demanda_mw": P.get("demanda"), "otras_mw": P.get("other"), "termica_mw": P.get("therm"),
                "importacion_mw": P.get("imp"), "dias": filas}
    _escribir(F_DESGLOSE, dict(sorted(reg.items())[-60:]))


def c_agua_paute_con_viento(P, ctx, mod):
    """Idea 'agua_paute_con_viento' (cerebro de Mazar, pendiente desde el 10 nov; 13 nov). La lluvia pronosticada del Paute
    solo llega entera cuando sopla el viento amazónico del noreste. Días 1–7 con viento a 850 hPa en la Amazonía (-1,5°,
    -76,5°) ≥ 15 km/h, desde 0–45° y agua precipitable ≥ 54 mm → factor del ajuste del Paute 1,0 (toda la subida que promete
    la lluvia); los demás días 1–7 → el observado (ajuste_paute.observado, hoy 0,32) en vez del 0,604 que aplica el titular.
    Igual que el robot, solo donde la serie bruta sube (> 1); del día 8 en adelante, igual al titular. 31 oct–2 nov cumplió y
    el caudal llegó a 82 m³/s; del 3 al 13 nov ningún día y llegó 32 %. Un solo evento: umbrales por confirmar. Sin el dato de
    agua, no corre. Fechas desde la hora de la corrida (no la del servidor, que está en UTC)."""
    eg = escala_grande(); v8 = eg.get("viento850_amazonia") or {}
    bruta, info = mod.get("serieMazarBruta"), mod.get("ajuste_paute") or {}
    obs = info.get("observado"); ts = mod.get("_ts")
    if not bruta or not ts or not isinstance(obs, (int, float)):
        return None
    d0 = _ts_dt(ts).date()
    fut = [(d0 + timedelta(days=k)).isoformat() for k in range(8)]
    if not any(isinstance((v8.get(d) or {}).get("agua_kgm2"), (int, float)) for d in fut[1:]):
        return None
    actual = list(ctx.get("serieMazar") or bruta)
    s = actual[:]; hum = []
    for k in range(1, min(8, len(s), len(bruta))):
        x = v8.get(fut[k]) or {}
        dg = x.get("desde_grados")
        viento = (x.get("rapidez_kmh") or 0) >= 15 and dg is not None and 0 <= dg <= 45 and (x.get("agua_kgm2") or 0) >= 54
        if viento: hum.append(k)
        f = 1.0 if viento else max(0.0, min(1.5, float(obs)))
        if bruta[k] > 1:
            s[k] = round(1 + (bruta[k] - 1) * f, 4)
    ctx["serieMazar"] = s
    return P, ctx, {"dias_viento_amazonico": hum, "serieMazar": s}


def c_embalse_importacion(P, ctx, mod):
    """Combinación 'embalse_importacion' (cerebro 13 nov): importación de las últimas 6 h (importacion_6h) + base de Paute
    sin el hueco de los días importados (paute_repone_importacion; con importación ≥ 150 MW hoy no sube la base) + deuda de
    Amaluza (embalse_combinado, al final porque cambia la cota; solo cuando corre). Lo demás, igual al titular."""
    return _combinar(P, ctx, mod, c_importacion_6h, c_paute_repone_importacion, _opcional(c_embalse_combinado))


_OR_C13 = "cerebro 2026-11-13"
_cand_3nov("agua_paute_con_viento", c_agua_paute_con_viento, "Lluvia del Paute entera solo con viento amazónico del noreste",
           "Cerebro de Mazar (pendiente desde el 10 nov, 13 nov): días 1–7 con viento a 850 hPa en la Amazonía ≥ 15 km/h desde "
           "0–45° y agua precipitable ≥ 54 mm → factor del ajuste del Paute 1,0; los demás días 1–7 → el observado (0,32) en vez "
           "de 0,604 (solo donde la serie sube, como el robot). 31 oct–2 nov cumplió (15,7–22,7 km/h, 22–27°, 54–57 mm) y el caudal llegó a "
           "82 m³/s; del 3 al 13 nov ningún día y llegó el 32 % del caudal prometido. Un solo evento: umbrales por confirmar. "
           "Revisor: con la serie bajo 1 queda igual al titular; desde el día 8, igual al titular.", origen=_OR_C13)
_cand_3nov("embalse_importacion", c_embalse_importacion, "Amaluza + importación de 6 h + Paute repone la importación",
           "Cerebro de Mazar 13 nov: une tres mecanismos distintos que ya corren por separado: déficit de Amaluza "
           "(embalse_combinado, +29 % en 60 casos), importación del día (importacion_6h, +11 % en 32) y base de Paute sin el día "
           "importado (paute_repone_importacion). embalse_combinado solo cuando corre; lo demás fijo.", origen=_OR_C13)


# ---------------------------------------------------------------- Gemini 13 nov (segundo auditor; revisor Claude independiente: aprobado con cambios)
def c_memoria_mitad_sin_autoajuste_sesgo50_dia3(P, ctx, mod):
    return _combinar(P, ctx, mod, c_sin_autoajuste, c_memoria_mitad, lambda P_, c_, m_: _sesgo_plazo(P_, c_, m_, 0.5, desde=2))


CANDIDATOS["memoria_mitad_sin_autoajuste_sesgo50_dia3"] = {
    "f": c_memoria_mitad_sin_autoajuste_sesgo50_dia3, "promocion": "luis", "origen": "Gemini 2026-11-13",
    "nombre": "Media memoria + sin autoajuste + mitad de sesgo desde el día 3",
    "hipotesis": "Media memoria y sin autoajuste atacan el sesgo optimista de 1–2 días (titular 0,451/0,490 m de error, sesgo "
                 "+0,200/+0,282 m, marcador 13 nov) y quitar la mitad del sesgo por plazo desde el día 3 (desde=2) evita el pesimismo "
                 "a 7–14 días (titular −1,41 m a 7, −3,37 a 10). Revisor: memoria_mitad sola no mejora a 1 día (0,452 vs 0,451) y "
                 "memoria_mitad_y_sesgo50_largo empeora 42 % a 3 días (0,483 vs 0,341): ese es el riesgo frente a la regla. Hoy el "
                 "autoajuste vale 1,28; el sesgo que corrige es el del titular. Armado con las piezas existentes. Si se promueve, el "
                 "robot calcula la memoria después de aplicar_titular y pisaría la corrección: habría que tocar robot.py."}


# ---------------------------------------------------------------- Cerebro de Mazar 14 nov (aprobación permanente de Luis, 7 nov)
def c_noche_y_domingo(P, ctx, mod):
    """Combinación 'noche_y_domingo' (cerebro 14 nov): caudal medido de madrugada con Mazar apagado (entrada_noche_mazar0;
    sin medida limpia no cambia nada) + domingo parado, ríos intermedios fijos y deuda de Amaluza
    (combinado_domingo_intermedia, estricta: solo cuando corre). Lo demás, igual al titular."""
    return _combinar(P, ctx, mod, c_entrada_noche_mazar0, c_combinado_domingo_intermedia)


def c_lluvia_viento_calor(P, ctx, mod):
    """Combinación 'lluvia_viento_calor' (cerebro 14 nov, encargo de Luis) ajustada por el reparo del retador (la lluvia
    de Guayaquil enfría la demanda): lluvia del Paute entera solo con viento amazónico (agua_paute_con_viento, estricta)
    + máxima de Guayaquil de cada día a 50 MW/°C (demanda_tmax_dia, estricta) + −100 MW los días con ≥ 30 mm en Guayaquil
    (lluvia_gye30, opcional: si no hay aguaceros pronosticados, no cambia nada)."""
    return _combinar(P, ctx, mod, c_agua_paute_con_viento, c_demanda_tmax_dia, _opcional(c_lluvia_gye30))


_OR_C14 = "cerebro 2026-11-14"
_cand_3nov("noche_y_domingo", c_noche_y_domingo, "Caudal de madrugada + domingo parado + ríos fijos + Amaluza",
           "Cerebro de Mazar 14 nov: une dos piezas que corren por separado: caudal medido de madrugada con Mazar parado "
           "(entrada_noche_mazar0; noche_mazar.json del 14 nov: 42,9 m³/s) y domingo parado + ríos fijos + deuda de Amaluza "
           "(combinado_domingo_intermedia, +21 % a 1 día en 85 casos). Revisor: no filtra por día de la semana; corre todos "
           "los días en que corre embalse_combinado (estricta).", origen=_OR_C14)
_cand_3nov("lluvia_viento_calor", c_lluvia_viento_calor, "Lluvia del Paute con viento amazónico + calor y aguaceros de Guayaquil",
           "Cerebro de Mazar 14 nov (encargo de Luis): la semana del 16 al 23 nov se mueven juntas y en contra más entrada si "
           "llueve con viento del noreste (agua_paute_con_viento) y más demanda con 32–33 °C (demanda_tmax_dia; hoy, con referencia 29,0 °C, +110 a +185 MW). "
           "Revisor: es casi demanda_tmax_lluvia30 + agua_paute_con_viento (esta con un solo día medido). "
           "Reparo del retador aplicado: se suma lluvia_gye30 (−100 MW los días con ≥ 30 mm en Guayaquil) cuando hay aguaceros. "
           "Otro reparo del retador: agua_paute_con_viento solo lleva el factor del Paute a 1,0 (≈ 41 m³/s), no explica crecidas de 60–80.",
           origen=_OR_C14)


# ---------------------------------------------------------------- Cerebro de Mazar 15 nov (aprobación permanente de Luis, 7 nov)
def _dia_especial(d, manual):
    """Sábado, domingo o feriado (lista fija + manual.feriados)."""
    try:
        return datetime.fromisoformat(d).weekday() >= 5 or _es_feriado_pasado(d, manual)
    except Exception:
        return True


def c_semana_mazar(P, ctx, mod):
    """Idea 'semana_mazar' (cerebro 15 nov) ajustada por el reparo del retador. El cerebro pedía 'nunca las dos el mismo
    día': mazar_media_2d en laborales y combinado_domingo_intermedia en domingo, feriado y primer laboral. El retador: apagar
    combinado_domingo_intermedia de martes a sábado quita Amaluza, los ríos fijos y los domingos/feriados futuros a 7–14 días,
    y el martes mazar_media_2d arrastra el lunes de reposición. Aquí: combinado_domingo_intermedia SIEMPRE (estricta, como
    noche_y_domingo) y, encima, mazar_media_2d (días 0–1) solo si hoy y ayer son laborales y ninguno de los 2 días base del
    Celec es un día de reposición (el laboral que sigue a un domingo o feriado). Orden: primero mazar_media_2d (usa la caída
    con la cota observada), después el embalse combinado (cambia la cota). Revisor 15 nov: la corrección de mazar_media_2d se
    calcula contra el turbinado del titular; los ríos fijos y Amaluza de la otra pieza mueven un poco el turbinado final
    (≈ media + (combinado − titular)): no se descuenta, queda anotado. Con la media apagada es igual a combinado_domingo_intermedia."""
    ts = mod.get("_ts")
    if not ts:
        return None
    manual = (_leer_json_lab("datos.json") or {}).get("manual") or {}
    hoy = _ts_dt(ts).date()
    ant = lambda x: (datetime.fromisoformat(x).date() - timedelta(days=1)).isoformat()
    media = not any(_dia_especial(x, manual) for x in (hoy.isoformat(), ant(hoy.isoformat())))
    if media:   # revisor 15 nov: la base de mazar_media_2d (2 últimos laborales del Celec) tampoco puede tener un día de reposición
        base = [d_ for d_, _ in _laborales_previos(hoy.isoformat(), manual, 2)]
        media = len(base) == 2 and not any(_dia_especial(ant(d_), manual) for d_ in base)
    piezas = ([_opcional(c_mazar_media_2d)] if media else []) + [c_combinado_domingo_intermedia]
    r = _combinar(P, ctx, mod, *piezas)
    if r:
        r[2]["media_2d_activa"] = media
    return r


def c_semana_mazar_sin_autoajuste(P, ctx, mod):
    """Idea 'semana_mazar_sin_autoajuste' (cerebro 15 nov): semana_mazar + sin autoajuste los días 0–1 y autoajuste entero
    desde el día 2 (sin_autoajuste_y_autoajuste_largo, estricta). Una pieza cambia el turbinado y la otra el caudal."""
    return _combinar(P, ctx, mod, c_sin_autoajuste_y_autoajuste_largo, c_semana_mazar)


_OR_C15 = "cerebro 2026-11-15"
_cand_3nov("semana_mazar", c_semana_mazar, "Media de 2 laborales entre semana + domingo parado, ríos fijos y Amaluza",
           "Cerebro de Mazar 15 nov: los dos líderes con más casos corrigen días distintos (mazar_media_2d +24,3 % en 63 casos, "
           "combinado_domingo_intermedia +20,2 % en 98, marcador del 15 nov). Reparo del retador aplicado: combinado_domingo_intermedia "
           "corre siempre (lleva Amaluza, ríos fijos y los domingos futuros a 7–14 días) y mazar_media_2d solo si hoy y ayer son "
           "laborales y su base (2 últimos laborales del Celec) no tiene un día de reposición, para no pisar ni arrastrar la reposición. "
           "Revisor: con la media apagada es igual a combinado_domingo_intermedia (la diferencia sale solo de los días con "
           "media_2d_activa); el turbinado final de los días 0–1 es ≈ media + (combinado − titular), no se descuenta.", origen=_OR_C15)
_cand_3nov("semana_mazar_sin_autoajuste", c_semana_mazar_sin_autoajuste, "semana_mazar + sin autoajuste corto y autoajuste largo",
           "Cerebro de Mazar 15 nov: semana_mazar (turbinado) + sin_autoajuste_y_autoajuste_largo (caudal: +46,3 % a 1 día, pero "
           "solo 39 casos). Reparo del retador: esa pieza lleva ~2,5 días en un régimen alto y su ratio (tope 1,3) puede agravar "
           "el pesimismo a 7–14 días; se mide igual, con la misma regla de reemplazo.", origen=_OR_C15)



# ---------------------------------------------------------------- Gemini 14 nov (segundo auditor; revisor Claude independiente 15 nov: aprobados con cambios)
# Revisor: armados con las piezas existentes (mismo resultado que el código de Gemini, que copiaba _sesgo_plazo a mano); cifras al 15 nov.
def c_sin_autoajuste_sesgo35_largo(P, ctx, mod):
    return _combinar(P, ctx, mod, c_sin_autoajuste, lambda P_, c_, m_: _sesgo_plazo(P_, c_, m_, 0.35, desde=1))


def c_sin_autoajuste_coca_mitad(P, ctx, mod):
    return _combinar(P, ctx, mod, c_sin_autoajuste, c_coca_mitad)


def c_sin_autoajuste_coca_real_sesgo50_dia3(P, ctx, mod):
    return _combinar(P, ctx, mod, c_sin_autoajuste, c_coca_rio_real, lambda P_, c_, m_: _sesgo_plazo(P_, c_, m_, 0.5, desde=2))


_OR_G14 = "Gemini 2026-11-14"
CANDIDATOS["sin_autoajuste_sesgo35_largo"] = {
    "f": c_sin_autoajuste_sesgo35_largo, "promocion": "luis", "origen": _OR_G14, "nombre": "Sin autoajuste + 35 % de sesgo desde día 2",
    "hipotesis": "Variante de fuerza de sin_autoajuste_sesgo50_largo (35 % en vez de 50 % del sesgo por plazo desde el día 2): conserva la "
                 "mejora a 1 día de quitar el autoajuste (sin_autoajuste +15,2 % en 125 casos, marcador 15 nov) con menos riesgo a 3 días. "
                 "Revisor: hoy el 50 % ya le gana al titular a 3 días (0,510 vs 0,528 m); este queda de respaldo por si el 50 % se pasa."}
CANDIDATOS["sin_autoajuste_coca_mitad"] = {
    "f": c_sin_autoajuste_coca_mitad, "promocion": "auto", "origen": _OR_G14, "nombre": "Sin autoajuste + río Coca a la mitad",
    "hipotesis": "Sin autoajuste + río Coca a medio camino entre el titular y el pronóstico del río real: ≥ 10 % mejor a 1 día y a 5 y 7 días "
                 "no peor que el titular en más de 5 % y mejor que sin_autoajuste a 7 días. Revisor: sin_autoajuste empeora 33 % a 7 y 14 "
                 "días y coca_mitad no ayuda a 7 (−2,9 %): es probable que quede igual."}
CANDIDATOS["sin_autoajuste_coca_real_sesgo50_dia3"] = {
    "f": c_sin_autoajuste_coca_real_sesgo50_dia3, "promocion": "luis", "origen": _OR_G14,
    "nombre": "Sin autoajuste + Coca real + mitad de sesgo desde día 3",
    "hipotesis": "Sumar la mitad del sesgo por plazo desde el día 3 a sin_autoajuste_coca_real (+11,9 % a 1 día en 120 casos, marcador 15 nov; "
                 "sesgo −1,98 m a 7 días con 2 días medidos, aunque ya gana 19 % a 7) conserva el 1 día y baja el pesimismo de 7 a 14 días."}


# ---------------------------------------------------------------- Gemini 15 nov (segundo auditor; revisor Claude independiente 16 nov: aprobados con cambios)
def c_autoajuste_mitad(P, ctx, mod):
    """Mitad de la fuerza del autoajuste: 1 + 0,5 × (ajuste − 1). Revisor: con ajuste = 1 corre igual (devuelve 1,0, como
    sin_autoajuste) para no perder corridas en la comparación pareada."""
    aj = float(ctx.get("ajuste") or 1.0)
    nuevo = round(1.0 + 0.5 * (aj - 1.0), 3)
    ctx["ajuste"] = nuevo
    return P, ctx, {"ajuste": nuevo}


def c_sin_autoajuste_cortes_7d(P, ctx, mod):
    """sin_autoajuste + cortes_siguen_7d (armado con las piezas existentes, revisor 16 nov). Solo corre con corte hoy."""
    return _combinar(P, ctx, mod, c_sin_autoajuste, c_cortes_siguen_7d)


_OR_G15 = "Gemini 2026-11-15"
CANDIDATOS["autoajuste_mitad"] = {
    "f": c_autoajuste_mitad, "promocion": "auto", "origen": _OR_G15, "nombre": "Autoajuste a mitad de camino",
    "hipotesis": "Usar la mitad de la fuerza del autoajuste (1 + 0,5 × (ajuste − 1); hoy 0,905 → 0,953) conserva parte de la ganancia a "
                 "1–3 días de sin_autoajuste (+15,2 % a 1 día en 141 casos, marcador 16 nov) sin su pesimismo a 7 y 14 días (−32 % y −36 %). "
                 "Revisor: si conserva la mitad (~7–8 %), no llega al 10 % de la regla de reemplazo; se mide igual."}
CANDIDATOS["sin_autoajuste_cortes_7d"] = {
    "f": c_sin_autoajuste_cortes_7d, "promocion": "luis", "origen": _OR_G15, "nombre": "Sin autoajuste + cortes siguen 7 días",
    "hipotesis": "En días con corte anunciado: a 1 día igual a sin_autoajuste (los cortes no cambian el día 1) y a 7 y 14 días algo mejor que "
                 "sin_autoajuste, porque la demanda baja también los días 2–7. Revisor: los cortes suben la cota solo ~6–10 cm en los días "
                 "5–7, frente a ~53 cm de pesimismo extra de sin_autoajuste a 7 días: corrige una parte pequeña. Solo corre con corte hoy."}


# ---------------------------------------------------------------- Cerebro de Mazar 16 nov (aprobación permanente de Luis, 7 nov)
F_COCA_PRED_LAB = os.path.join("registro", "coca_predicciones.json")
F_COCA_OBS_LAB = os.path.join("registro", "coca_observado.json")


def _coca_f_medido(ts, dias=30, plazos=(5, 6, 7), umbral=0.10):
    """Fracción de la subida prometida del río Coca que de verdad llegó (cerebro 16 nov). Corridas ya verificadas (hora de la
    corrida + plazo ≤ ahora) de los últimos `dias`, con subida prometida ≥ 10 % a 5–7 días. Llegada = media del caudal
    observado (registro/coca_observado.json, el mismo q0 de la predicción) en ±12 h alrededor de la hora objetivo, solo con
    observaciones anteriores a esta corrida. Promedio por fecha de emisión y luego suma de lo llegado ÷ suma de lo prometido
    entre fechas (m³/s); f entre 0,1 y 1; con menos de 3 fechas, 0,5. Devuelve (f, n_fechas). Ojo (revisor 16 nov):
    coca_observado no es el río sino qCoca, el caudal equivalente de Coca Codo (Cenace ÷ 5, con tope y paros), y la serieCoca
    del titular ya pasa por el tope de la central: parte de la saturación se cuenta dos veces."""
    ahora = _ts_dt(ts)
    pr = _leer(F_COCA_PRED_LAB, []) or []
    ob = _leer(F_COCA_OBS_LAB, []) or []
    obs = []
    for x in ob:
        try:
            t = _ts_dt(x["ts"])
            if t <= ahora and isinstance(x.get("q"), (int, float)): obs.append((t, float(x["q"])))
        except Exception:
            continue
    lim = ahora - timedelta(days=dias)
    por_fecha = {}
    for x in pr:
        try:
            t0 = _ts_dt(x["ts"]); q0 = float(x["q0"]); s = x["serie"]
        except Exception:
            continue
        if t0 < lim or q0 <= 0:
            continue
        for d in plazos:
            if d >= len(s) or not isinstance(s[d], (int, float)) or s[d] - 1 < umbral:
                continue
            obj = t0 + timedelta(days=d)
            if obj + timedelta(hours=12) > ahora:
                continue
            v = [q for t, q in obs if abs((t - obj).total_seconds()) <= 12 * 3600]
            if len(v) < 3:
                continue
            a = por_fecha.setdefault(t0.date().isoformat(), [0.0, 0.0, 0])
            a[0] += q0 * (s[d] - 1); a[1] += sum(v) / len(v) - q0; a[2] += 1
    if len(por_fecha) < 3:
        return 0.5, len(por_fecha)
    # revisor 16 nov: cada fecha pesa una vez (promedio por fecha y luego suma entre fechas)
    prom = sum(a[0] / a[2] for a in por_fecha.values()); lleg = sum(a[1] / a[2] for a in por_fecha.values())
    return round(max(0.1, min(1.0, lleg / prom if prom > 0 else 0.5)), 3), len(por_fecha)


def c_coca_subida_medida(P, ctx, mod):
    """Idea 'coca_subida_medida' (cerebro 16 nov): en los días 1–14 en que la serie del río Coca del titular sube (> 1), usar
    1 + f × (serie − 1), con f = lo que llegó ÷ lo prometido en corridas ya verificadas (ver _coca_f_medido). Las bajadas y
    los días 0 y 15+ quedan intactos. Es el ajuste del Paute aplicado al Coca. Reparo del retador (usa un archivo fuera del
    expediente): el laboratorio ya lee registro/coca_predicciones.json (coca_crecida_historia); se filtra por la hora de la corrida."""
    ts = mod.get("_ts"); s = ctx.get("serieCoca")
    if not ts or not s:
        return None
    f, n = _coca_f_medido(ts)
    nueva = [round(1 + f * (x - 1), 4) if 1 <= d <= 14 and x > 1 else x for d, x in enumerate(s)]
    ctx["serieCoca"] = nueva
    return P, ctx, {"serieCoca": nueva, "coca_f_subida": f, "coca_fechas_verificadas": n}


def c_semana_mazar_coca_medida(P, ctx, mod):
    """Combinación 'semana_mazar_coca_medida' (cerebro 16 nov): semana_mazar (turbinado de los días 0–2, Amaluza, ríos fijos y
    domingos) + coca_subida_medida (río Coca días 1–14). Estricta. La pieza del Coca va primero (no depende de la cota)."""
    return _combinar(P, ctx, mod, c_coca_subida_medida, c_semana_mazar)


F_DOMINGOS = os.path.join(DIR, "domingo_mazar.json")


def _registrar_domingos(ts):
    """Registro 'domingo_mazar' (cerebro 16 nov; no es modelo): cada domingo y feriado de los últimos 45 días del Celec diario,
    Mazar (MWh), el día anterior (MWh) y su razón, cambio de Amaluza (m), turbinado medio por unidad de Coca Codo (m³/s, horas de
    registro/ccs_turbinado.json; null con < 18 h) y la demanda media del balance de Cenace (MW) de ese día y del anterior.
    Solo días ya cerrados (anteriores a la corrida). Solo registro: no cambia nada."""
    manual = (_leer_json_lab("datos.json") or {}).get("manual") or {}
    cel = _leer_json_lab(F_CELEC_DIA) or {}
    ccs = _leer(os.path.join("registro", "ccs_turbinado.json"), {}) or {}
    bal = _leer(os.path.join("registro", "balance_diario.json"), {}) or {}
    hoy = str(ts)[:10]
    lim = (datetime.fromisoformat(hoy) - timedelta(days=45)).date().isoformat()
    reg = _leer(F_DOMINGOS, {}) or {}
    cambio = False
    for d in sorted(cel):
        if d < lim or d >= hoy:
            continue
        try:
            wd = datetime.fromisoformat(d).weekday()
        except Exception:
            continue
        fer = _es_feriado_pasado(d, manual)
        if wd != 6 and not fer:
            continue
        x = cel.get(d) or {}
        a = (datetime.fromisoformat(d) - timedelta(days=1)).date().isoformat()
        y = cel.get(a) or {}
        hh = [v for k, v in ccs.items() if str(k)[:10] == d and isinstance(v, (int, float))]
        num = lambda v: isinstance(v, (int, float))
        fila = {"tipo": "feriado" if fer else "domingo", "mazar_mwh": x.get("maz"), "anterior": a, "mazar_mwh_anterior": y.get("maz"),
                "razon": round(x["maz"] / y["maz"], 3) if num(x.get("maz")) and num(y.get("maz")) and y["maz"] > 0 else None,
                "amaluza_cambio_m": round(x["am"] - y["am"], 3) if num(x.get("am")) and num(y.get("am")) else None,
                "coca_turb_por_unidad_m3s": round(sum(hh) / len(hh), 2) if len(hh) >= 18 else None, "coca_horas": len(hh),
                "demanda_mw": (bal.get(d) or {}).get("total"), "demanda_mw_anterior": (bal.get(a) or {}).get("total")}
        if reg.get(d) != fila:
            reg[d] = fila; cambio = True
    if cambio:
        _escribir(F_DOMINGOS, dict(sorted(reg.items())[-120:]))


_OR_C16 = "cerebro 2026-11-16"
_cand_3nov("coca_subida_medida", c_coca_subida_medida, "Río Coca: solo la parte de la subida que de verdad llega",
           "Cerebro de Mazar 16 nov: el titular usa casi entero el pronóstico GloFAS del río Coca (día 7: ×1,396) y de eso vive la "
           "subida a 14 días. Con el cálculo del candidato (corridas verificadas a 5–7 días con subida prometida ≥ 10 %, 30 días) "
           "el 16 nov f queda en el piso de 0,1 con 7 fechas (lo llegado fue negativo): hoy casi elimina las subidas del Coca. "
           "Aplicar solo la fracción medida (f, 30 días, corridas ya verificadas a 5–7 días, entre 0,1 y 1) a las subidas de los "
           "días 1–14 baja el error a 7 y 14 días sin tocar el día 1.", origen=_OR_C16)
_cand_3nov("semana_mazar_coca_medida", c_semana_mazar_coca_medida, "semana_mazar + río Coca con la subida medida",
           "Cerebro de Mazar 16 nov: semana_mazar corrige el turbinado de los días 0–2 (calendario y embalse) y coca_subida_medida "
           "el río Coca de los días 1–14; no se pisan. Calendario, embalse y Coca juntos.", origen=_OR_C16)


# ---------------------------------------------------------------- Cerebro de Mazar 17 nov (aprobación permanente de Luis, 7 nov)
# El titular convierte MWh ↔ m³/s con eficiencia 0,84 (≈ 29,7 MWh por m³/s·día a 2.122 m); lo medido con el Celec diario
# (Mazar ÷ (caudal − Δcota × área de la curva)) da ~26,7 (16 nov): los candidatos que fijan el turbinado de Mazar en MWh
# sueltan ~11 % menos agua que la real. Feriado 20 nov: el titular pone Mazar en 0; los domingos reales dieron 248–777 MWh.
_OR_C17 = "cerebro 2026-11-17"
_TIT_QT_DIAS = 15     # correr() guarda el turbinado del titular de los días 0–14 en mod["_tit_qt15"] (domingo_mazar_minimo)
F_FECHA_CRITICA = os.path.join(DIR, "fecha_critica.json")


def _eta_medida(hoy, n=10, atras=16, min_dias=5, curva=None):
    """Eficiencia de Mazar medida (cerebro 17 nov, pieza 'eta_medida'): por cada día cerrado del Celec diario ANTERIOR a hoy
    (últimos `atras` días) con Mazar ≥ 700 MWh y el día previo en el registro: caudal turbinado = caudal de entrada − Δcota ×
    área de la curva (hm³/m → m³/s; el vertido se ignora) y eficiencia = MW medios ÷ (9,81e-3 × caudal turbinado × caída
    Mazar − Amaluza). Mediana de los `n` más recientes, entre 0,60 y 0,95. Con menos de `min_dias` días: None.
    Devuelve (eficiencia, días usados, MWh por m³/s·día del último día usado)."""
    cel = _leer_json_lab(F_CELEC_DIA) or {}
    cur = curva or {"a": 3.6546, "b": 0.12574}   # revisor 17 nov: la curva calibrada de los parámetros si está
    dias = [d for d in sorted(cel) if d < hoy][-atras:]
    vals = []
    for d in dias:
        x = cel.get(d) or {}
        try:
            a = (datetime.fromisoformat(d) - timedelta(days=1)).date().isoformat()
        except Exception:
            continue
        y = cel.get(a) or {}
        if not all(isinstance(v, (int, float)) for v in (x.get("maz"), x.get("q"), x.get("c"), x.get("am"), y.get("c"))):
            continue
        if x["maz"] < 700:
            continue
        area = cur["a"] + cur["b"] * max(0.0, float(x["c"]) - 2115)        # hm³ por metro (curva de Mazar)
        q_turb = float(x["q"]) - (float(x["c"]) - float(y["c"])) * area * 1e6 / 86400.0
        caida = float(x["c"]) - float(x["am"])
        if q_turb <= 5 or caida <= 20:
            continue
        eff = (float(x["maz"]) / 24.0) / (0.00981 * q_turb * caida)
        vals.append((d, eff, float(x["maz"]) / q_turb))
    vals = vals[-n:]
    if len(vals) < min_dias:
        return None, len(vals), None
    e = sorted(v[1] for v in vals)
    med = e[len(e) // 2] if len(e) % 2 else (e[len(e) // 2 - 1] + e[len(e) // 2]) / 2.0
    return round(max(0.60, min(0.95, med)), 4), len(vals), round(vals[-1][2], 2)


def _con_eta(f):
    """Pieza 'eta_medida': corre el candidato `f` con la eficiencia de Mazar medida (solo en la conversión MWh ↔ m³/s de sus
    piezas, vía una copia de los parámetros en mod["_par"]); la simulación sigue con los parámetros del titular."""
    def g(P, ctx, mod):
        ts = mod.get("_ts"); par = mod.get("_par")
        if not ts or not par:
            return None
        eff, n, _ = _eta_medida(_ts_dt(ts).date().isoformat(), curva=par.get("curva_mazar"))
        if eff is None:
            return None
        mod2 = dict(mod); mod2["_par"] = dict(par, eficiencia_mazar=eff)
        r = f(P, ctx, mod2)
        if r:
            r[2]["eta_medida"] = eff; r[2]["eta_dias"] = n
        return r
    return g


c_mazar_noche_dia0_eta = _con_eta(c_mazar_noche_dia0)
c_mazar_media_2d_eta = _con_eta(c_mazar_media_2d)


def _domingo_mediana_mwh(hoy, n=4):
    """Mediana de Mazar (MWh) de los últimos `n` domingos y feriados ya cerrados del registro domingo_mazar (anteriores a hoy)."""
    reg = _leer(F_DOMINGOS, {}) or {}
    v = [float(x["mazar_mwh"]) for d, x in sorted(reg.items()) if d < hoy and isinstance((x or {}).get("mazar_mwh"), (int, float))][-n:]
    if len(v) < n:
        return None, v
    s = sorted(v)
    return (s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2.0), v


def c_domingo_mazar_minimo(P, ctx, mod):
    """Idea 'domingo_mazar_minimo' (cerebro 17 nov): en los domingos y feriados del horizonte (días 0–14 del simulador) Mazar no
    turbina menos que la mediana real de los últimos 4 domingos/feriados del registro domingo_mazar (MWh → m³/s con la
    conversión del titular), vía memoria (como mazar_media_2d: el motor no fija MWh). Los días en que el titular ya turbina
    más, sin cambio. Es lo contrario de mazar_domingo_parado."""
    par = mod.get("_par"); qt = mod.get("_tit_qt15"); ts = mod.get("_ts")
    if not par or not qt or not ts:
        return None
    mwh, base = _domingo_mediana_mwh(_ts_dt(ts).date().isoformat())
    if mwh is None:
        return None
    kmz = 0.00981 * par["eficiencia_mazar"] * max(20.0, float(ctx["cota"]) - float(ctx.get("amaluzaCota") or 1975.0))
    q_min = mwh / 24.0 / kmz
    fer = ctx.get("feriados") or []
    dia0 = ctx.get("diaSemana0", 1) % 7                    # 0 = domingo
    corr = [0.0] * 60; usados = []
    for k in range(min(len(qt), 15)):
        if (dia0 + k) % 7 == 0 or (k < len(fer) and fer[k]):
            if float(qt[k]) < q_min:
                corr[k] = -(q_min - float(qt[k])); usados.append(k)
    if not usados:
        return P, ctx, {"memoria": list(ctx.get("memoria") or []), "domingo_min_mwh": round(mwh, 1), "dias_objetivo": []}
    m = _sumar_memoria(ctx, corr)
    return P, ctx, {"memoria": m, "domingo_min_mwh": round(mwh, 1), "domingos_base_mwh": base, "q_min_m3s": round(q_min, 2),
                    "dias_objetivo": usados, "q_titular_m3s": [round(float(qt[k]), 2) for k in usados]}


def c_coca_feriado(P, ctx, mod):
    """Combinación 'coca_feriado_noche' (cerebro 17 nov) ajustada por el reparo del retador: sin mazar_noche_dia0 (pierde −3 %
    en el marcador). Río Coca con la subida medida (días 1–14) + Mazar con el mínimo de domingos y feriados. Estricta; la
    pieza del Coca va primero (no depende de la cota)."""
    return _combinar(P, ctx, mod, c_coca_subida_medida, c_domingo_mazar_minimo)


def _dias_a(tray, nivel):
    """Días (con decimales, interpolando) hasta que la trayectoria diaria baja a `nivel`; None si no llega en el horizonte."""
    for k in range(1, len(tray)):
        a, b = tray[k - 1], tray[k]
        if isinstance(a, (int, float)) and isinstance(b, (int, float)) and b <= nivel < a:
            return round(k - 1 + (a - nivel) / (a - b), 1)
        if k == 1 and isinstance(a, (int, float)) and a <= nivel:
            return 0.0
    return None


def _registrar_fecha_critica(ts, completa):
    """Registro 'fecha_critica_coca_plana' (cerebro 17 nov; no es modelo ni cambia lo publicado): por día, días a 2.116 y
    2.115 m de las trayectorias del laboratorio de cada corrida (con la memoria de 48 h del ctx; horizonte 30 días: None = no
    llega en 30; no es el número grande publicado) del titular,
    coca_subida_medida, coca_mitad, coca_rio_real y subidas_cero (cerebro 18 nov). Se guarda la primera corrida del día desde las 06:00 ('manana') y la última."""
    reg = _leer(F_FECHA_CRITICA, {}) or {}
    fila = {"ts": ts}
    for cid in ("titular", "coca_subida_medida", "coca_mitad", "coca_rio_real", "subidas_cero",   # subidas_cero: cerebro 18 nov
                "sin_piso_2115", "sin_piso_paute_observado", "sin_piso_paute_entero"):   # freno del Paute sin piso (cerebro 27 nov)
        t = completa.get(cid)
        if t:
            fila[cid] = {"d2116": _dias_a(t, 2116.0), "d2115": _dias_a(t, 2115.0), "cota_14d": t[14] if len(t) > 14 else None}
    dia = str(ts)[:10]; x = reg.get(dia) or {}
    if "manana" not in x and str(ts)[11:13] >= "06":
        x["manana"] = fila
    x["ultima"] = fila
    reg[dia] = x
    _escribir(F_FECHA_CRITICA, dict(sorted(reg.items())[-90:]))


_cand_3nov("mazar_noche_dia0_eta", c_mazar_noche_dia0_eta, "mazar_noche_dia0 con la eficiencia medida de Mazar",
           "Cerebro de Mazar 17 nov (pieza 'eta_medida'): mazar_noche_dia0 convierte los MW de madrugada en caudal con la "
           "eficiencia 0,84 del titular (≈ 29,7 MWh por m³/s·día a 2.122 m); lo medido (Celec: Mazar ÷ (caudal − Δcota × área "
           "de la curva), 16 nov) da ~26,7: 135 MW → 108 m³/s frente a ~121 medidos. Con la eficiencia medida (mediana de 10 días "
           "con Mazar ≥ 700 MWh) suelta el agua real y el error a 1 día baja cuando Mazar turbina fuerte.", origen=_OR_C17)
_cand_3nov("mazar_media_2d_eta", c_mazar_media_2d_eta, "mazar_media_2d con la eficiencia medida de Mazar",
           "Cerebro de Mazar 17 nov (pieza 'eta_medida'): la misma corrección en mazar_media_2d (promedio de los 2 últimos "
           "laborales en MWh → caudal con la eficiencia medida en vez de 0,84).", origen=_OR_C17)
_cand_3nov("domingo_mazar_minimo", c_domingo_mazar_minimo, "Domingos y feriados: Mazar no baja de su mediana real",
           "Cerebro de Mazar 17 nov: en los domingos y feriados de los días 0–14 Mazar turbina al menos la mediana de los últimos "
           "4 domingos/feriados del registro domingo_mazar (lo contrario de mazar_domingo_parado, −2,4 %). Revisor 17 nov: el "
           "cerebro decía que el titular pone Mazar en 0 el 20–22 nov y que los domingos dan 250–780 MWh; con los datos del 17 "
           "nov el titular turbina 33,4 m³/s el feriado 20 y 8,7 el domingo 22, y la mediana de 4 es 123,9 MWh (4,2 m³/s; el 1–3 "
           "nov Mazar paró con la crecida): hoy solo toca el domingo 29 (−0,08 m a 14 días). Se mide igual; si queda casi igual "
           "al titular, la permanencia lo retira.", origen=_OR_C17)
_cand_3nov("coca_feriado", c_coca_feriado, "Río Coca con la subida medida + Mazar mínimo en domingos y feriados",
           "Cerebro de Mazar 17 nov ('coca_feriado_noche'), ajustada por el reparo del retador: sin mazar_noche_dia0 (pierde −3 %). "
           "coca_subida_medida corrige las subidas del Coca de los días 1–14 y domingo_mazar_minimo los domingos y feriados. "
           "Riesgo (cerebro): las dos bajan la cota y a 7–14 días el sesgo histórico fue pesimista (−2,2 y −4,4 m). Revisor 17 "
           "nov: hoy es casi igual a coca_subida_medida (2.115,82 vs 2.115,92 m a 14 días) y la pieza de domingos se calcula "
           "con el turbinado del titular (posible doble conteo de ~0,07 m).", origen=_OR_C17)



# ---------------------------------------------------------------- Gemini 16 nov (segundo auditor; revisor Claude independiente 17 nov: 2 aprobados con cambios, 1 rechazado)
def c_autoajuste_acotado_1(P, ctx, mod):
    """El autoajuste solo frena (≤ 1,0): si aceleraría la bajada (> 1,0) se fija en 1,0."""
    nuevo = round(min(1.0, float(ctx.get("ajuste") or 1.0)), 3)
    ctx["ajuste"] = nuevo
    return P, ctx, {"ajuste": nuevo}


def _coca_75(P, ctx, mod):
    """Río Coca: 25 % la serie del titular y 75 % el pronóstico del río real (variante de fuerza de coca_mitad/coca_rio_real)."""
    a, b = ctx.get("serieCoca"), mod.get("serieCocaRio")
    if not a or not b:
        return None
    s = [round(0.25 * float(x) + 0.75 * float(y), 4) for x, y in zip(a, b)]
    ctx["serieCoca"] = s
    return P, ctx, {"serieCoca": s}


def c_sin_autoajuste_coca_75_sesgo50_dia3(P, ctx, mod):
    return _combinar(P, ctx, mod, c_sin_autoajuste, _coca_75, lambda P_, c_, m_: _sesgo_plazo(P_, c_, m_, 0.5, desde=2))


_OR_G16 = "Gemini 2026-11-16"
CANDIDATOS["autoajuste_acotado_1"] = {
    "f": c_autoajuste_acotado_1, "promocion": "auto", "origen": _OR_G16, "nombre": "Autoajuste solo cuando frena (≤ 1,0)",
    "hipotesis": "Dejar actuar el autoajuste solo cuando frena la bajada (≤ 1,0) y fijarlo en 1,0 cuando la aceleraría conserva la mejora "
                 "a 1–3 días de sin_autoajuste en los días con ajuste > 1 sin perder el freno de largo plazo. Revisor 17 nov: el ajuste "
                 "estuvo sobre 1 solo del 12 al 15 nov (máximo 1,278; hoy 1,024); coincide con el titular en ~2/3 de las corridas (212 "
                 "de 319), así que sus cifras a 7 y 14 días saldrán casi todas de corridas iguales al titular; estimado hacia atrás "
                 "+10,7 % a 1 día, +12 % a 3 y +2,5 % a 7 (37 casos)."}
CANDIDATOS["sin_autoajuste_coca_75_sesgo50_dia3"] = {
    "f": c_sin_autoajuste_coca_75_sesgo50_dia3, "promocion": "luis", "origen": _OR_G16,
    "nombre": "Sin autoajuste + Coca 75 % río real + mitad de sesgo desde día 3",
    "hipotesis": "Variante de fuerza de sin_autoajuste_coca_real_sesgo50_dia3 (Gemini 14 nov; −3,3 % a 1 día con 24 casos al 17 nov): río "
                 "Coca 75 % del pronóstico del río real y 25 % del titular, sin autoajuste y la mitad del sesgo por plazo desde el día 3, "
                 "para bajar el pesimismo a 7 y 14 días. Referencias al 17 nov: sin_autoajuste_coca_real +10,0 % a 1 día y +12,4 % a 7 "
                 "(4 días); sin_autoajuste_sesgo50_largo +15,7 % y +42,1 %. Armado con piezas existentes (revisor 17 nov)."}


# ---------------------------------------------------------------- Cerebro de Mazar 18 nov (aprobación permanente de Luis, 7 nov)
# Lunes 9 y 16 nov: 2.332 y 2.319 MWh tras domingos de 248 y 777 MWh; base_laboral_lunes no se activó el 16 (pide domingo
# < 300 MWh). Las subidas prometidas (Paute 23 → 39,5 m³/s; Coca 755 → 1.200 MW) no llegan con aire seco en la Amazonía.
_OR_C18 = "cerebro 2026-11-18"


def _cenace_mazar_mwh(dia, min_h):
    """MWh de Mazar de `dia` según el Cenace (serie_cenace.json, acumulado del día), escalado a 24 h; exige ≥ min_h horas
    medidas y el dato de Paute (si el Cenace no trae Mazar con Paute presente, Mazar = 0, como en _mazar_mwh_dia)."""
    pl = ((_leer_json_lab("serie_cenace.json") or {}).get("plantas") or {}).get(dia) or {}
    h = float(pl.get("horas") or 0)
    if h < min_h or not isinstance(pl.get("Paute"), (int, float)):
        return None
    return float(pl.get("Mazar") or 0.0) * 24.0 / h


def _cenace_ultimo_laboral(antes_de, manual):
    """Mazar (MWh, Cenace, ≥ 20 h) del último día laboral (lunes a viernes, sin feriado) anterior a `antes_de` que esté en
    serie_cenace.json (guarda ~4 días: tras un feriado largo puede no haber y la pieza no se activa)."""
    pls = ((_leer_json_lab("serie_cenace.json") or {}).get("plantas") or {})
    for d in sorted(pls, reverse=True):
        if d >= antes_de: continue
        try:
            if datetime.fromisoformat(d).weekday() >= 5 or _es_feriado_pasado(d, manual): continue
        except Exception:
            continue
        m = _cenace_mazar_mwh(d, 20)
        if m is not None and m > 0:
            return m
    return None


def c_lunes_laboral_cenace(P, ctx, mod):
    """Idea 'lunes_laboral_cenace' (cerebro 18 nov, variante de base_laboral_lunes) con el reparo del retador (Carbon): el
    disparo compara Cenace con Cenace (no Cenace con Celec, que discrepan): primer día laboral tras domingo/feriado cuyo
    Mazar (Cenace, MW medios × 24) fue < 50 % del Mazar (Cenace) del último día laboral → base de día laboral (último Celec
    laboral, como base_laboral_lunes)."""
    return _base_laboral(P, ctx, mod, disparo_cenace=True)


def c_paute_obs_tope1(P, ctx, mod):
    """Subida del Paute con el factor observado (lo que llegó ÷ lo prometido, ajuste_paute.observado del robot) recortado a
    [0, 1] (hoy 0 en vez del 0,417 que aplica el titular). Solo días con subida prometida (bruta > 1)."""
    bruta, info = mod.get("serieMazarBruta"), mod.get("ajuste_paute") or {}
    f = info.get("observado")
    if not bruta or not isinstance(f, (int, float)):
        return None
    f = max(0.0, min(1.0, float(f)))
    actual = ctx.get("serieMazar") or bruta
    serie = [round(1 + (b - 1) * f, 4) if b > 1 else a for a, b in zip(actual, bruta)]
    ctx["serieMazar"] = serie
    return P, ctx, {"serieMazar": serie, "paute_f_observado": round(f, 3)}


def c_subidas_medidas(P, ctx, mod):
    """Combinación 'subidas_medidas' (cerebro 18 nov): Paute con el factor observado recortado a [0, 1] + coca_subida_medida.
    Lo demás (autoajuste, memoria) como el titular."""
    return _combinar(P, ctx, mod, c_coca_subida_medida, c_paute_obs_tope1)


def c_subidas_cero(P, ctx, mod):
    """'escenario_plano' (cerebro 18 nov, pedido como registro): días 1+ sin ninguna subida prometida de Paute ni de Coca
    (las series quedan ≤ 1; las bajadas se conservan). Es el extremo de subidas_medidas (f = 0) y entra en fecha_critica.json."""
    sm, sc = ctx.get("serieMazar"), ctx.get("serieCoca")
    if not sm or not sc:
        return None
    nm = [x if d == 0 else min(1.0, x) for d, x in enumerate(sm)]
    nc = [x if d == 0 else min(1.0, x) for d, x in enumerate(sc)]
    ctx["serieMazar"] = nm; ctx["serieCoca"] = nc
    return P, ctx, {"serieMazar": nm, "serieCoca": nc}


def c_lideres_4(P, ctx, mod):
    """Combinación de 4 piezas que hoy van adelante (retador Carbon, 18 nov): balance_3_laborales (Paute desde los 3 últimos
    laborales) + lluvia_gye30 (demanda de la Costa con aguaceros en Guayaquil, ventana 3 días; opcional) +
    sin_autoajuste_sesgo50_largo + embalse_combinado (opcional, al final porque cambia la cota)."""
    return _combinar(P, ctx, mod, c_balance_3_laborales, _opcional(lambda P_, c_, m_: _lluvia_gye30(P_, c_, m_, ref_ventana=3)),
                     c_sin_autoajuste_sesgo50_largo, _opcional(c_embalse_combinado))


_cand_3nov("lunes_laboral_cenace", c_lunes_laboral_cenace, "El lunes Mazar turbina como día laboral (disparo con Cenace)",
           "Cerebro de Mazar 18 nov: el lunes 16 el titular dijo de más 1,01 m y base_laboral_lunes no se activó (pide domingo < 300 "
           "MWh y el domingo 15 fue 777). Con el disparo relativo (Mazar del domingo o feriado < 50 % del último laboral) el 16 sí "
           "se activa. Reparo del retador: Cenace y Celec discrepan hasta 10 veces y el Cenace omite a Mazar en 0 MW; por eso el "
           "disparo compara Cenace con Cenace (≥ 20 h; Mazar ausente con Paute presente = 0). Ojo: serie_cenace guarda ~4 días; tras "
           "el feriado del 20 nov el lunes 23 puede no tener laboral de referencia y no se activa.", origen=_OR_C18)
_cand_3nov("subidas_medidas", c_subidas_medidas, "Paute y Coca: solo la parte de la subida que de verdad llega",
           "Cerebro de Mazar 18 nov: las dos subidas prometidas fallan a la vez con aire seco en la Amazonía (agua precipitable 47 "
           "mm): en 14 días llegó 0 % de lo prometido en el Paute y ~10 % en el Coca. Paute con el factor observado recortado a "
           "[0, 1] (hoy 0 en vez de 0,417) + coca_subida_medida. Reparo del retador: la pieza del Paute sola ya se midió "
           "(paute_ajuste_completo, retirado por empate) y propone combinaciones de 3+ piezas (ver lideres_4).", origen=_OR_C18)
_cand_3nov("subidas_cero", c_subidas_cero, "Escenario plano: sin las subidas prometidas de Paute y Coca",
           "Cerebro de Mazar 18 nov ('escenario_plano', pedido como registro): el titular (~58 días a 2.116) cree todas las subidas y "
           "el 'sin lluvia' exagera; falta el escenario del medio. Aquí, desde el día 1, ni Paute ni Coca suben (series ≤ 1, las "
           "bajadas quedan). Se mide como candidato y sus días a 2.116/2.115 m se guardan en fecha_critica.json.", origen=_OR_C18)
_cand_3nov("lideres_4", c_lideres_4, "4 piezas que hoy ganan: balance 3 laborales + Costa + sin autoajuste/sesgo + embalse",
           "Retador (Carbon) del cerebro de Mazar 18 nov: combinar las piezas que hoy van adelante (sin_autoajuste_sesgo50_largo "
           "+17,1 % a 1 día, embalse_combinado +15,1 %, balance_3_laborales +7,8 %) con la demanda de la Costa (lluvia_gye30, "
           "ventana de 3 días; revisor 18 nov: esa pieza va en empate, 0 % a 1 día). La Costa y el embalse son opcionales (si no corren, el resto sigue).",
           origen=_OR_C18 + " (retador)")



# ---------------------------------------------------------------- Gemini 18 nov (segundo auditor; revisor Claude independiente 19 nov: 2 aprobados, 1 rechazado)
# Armados con piezas existentes (el revisor comprobó que dan lo mismo que el código de Gemini). Rechazado:
# sin_autoajuste_dia_suave_sesgo50_largo (vuelve a meter dia_semana_suave, retirado el 13 nov por permanencia).
def c_autoajuste_acotado_1_sesgo50_largo(P, ctx, mod):
    return _combinar(P, ctx, mod, c_autoajuste_acotado_1, lambda P_, c_, m_: _sesgo_plazo(P_, c_, m_, 0.5, desde=1))


def c_sin_autoajuste_sesgo65_dia3(P, ctx, mod):
    return _combinar(P, ctx, mod, c_sin_autoajuste, lambda P_, c_, m_: _sesgo_plazo(P_, c_, m_, 0.65, desde=2))


_OR_G18 = "Gemini 2026-11-18"
CANDIDATOS["autoajuste_acotado_1_sesgo50_largo"] = {
    "f": c_autoajuste_acotado_1_sesgo50_largo, "promocion": "luis", "origen": _OR_G18,
    "nombre": "Autoajuste solo cuando frena + mitad de sesgo desde día 2",
    "hipotesis": "Autoajuste acotado a ≤ 1,0 + la mitad del sesgo por plazo desde el día 2: conserva la ganancia a 1 día de "
                 "sin_autoajuste_sesgo50_largo cuando el ajuste es > 1 y frena el pesimismo de 7–14 días. Revisor 19 nov: con ajuste > 1 "
                 "(hoy 1,017) es idéntico a sin_autoajuste_sesgo50_largo; solo difiere cuando el ajuste es < 1. Si se promueve, el robot "
                 "calcula la memoria después de aplicar_titular (habría que tocar robot.py)."}
CANDIDATOS["sin_autoajuste_sesgo65_dia3"] = {
    "f": c_sin_autoajuste_sesgo65_dia3, "promocion": "luis", "origen": _OR_G18,
    "nombre": "Sin autoajuste + 65 % del sesgo desde día 3",
    "hipotesis": "Sin autoajuste y descontando el 65 % del sesgo por plazo desde el día 3: a 1 y 2 días es igual a sin_autoajuste "
                 "(+21 % a 1 día al 19 nov) y corrige el pesimismo de 7–14 días. Revisor 19 nov: sin_autoajuste_sesgo50_largo ya va "
                 "optimista desde el día 3 (+0,35 m a 3 días, +0,59 a 7); con 65 % puede pasarse a 5–7 días; a 10–14 días el titular "
                 "sigue muy pesimista (−3,3 y −5,4 m), así que vale medirlo."}


def c_sin_autoajuste_sesgo50_dia5(P, ctx, mod):
    return _combinar(P, ctx, mod, c_sin_autoajuste, lambda P_, c_, m_: _sesgo_plazo(P_, c_, m_, 0.5, desde=4))


CANDIDATOS["sin_autoajuste_sesgo50_dia5"] = {
    "f": c_sin_autoajuste_sesgo50_dia5, "promocion": "luis", "origen": "Gemini 2026-11-19",
    "nombre": "Sin autoajuste + mitad de sesgo desde día 5",
    "hipotesis": "Sin autoajuste y la mitad del sesgo por plazo desde el índice 4: igual a sin_autoajuste hasta el día 4 (+17,7 % a 1 día, "
                 "162 casos, al 20 nov) y corrige el pesimismo de largo plazo que lo deja en 'empeora a largo plazo' (−7,3 % a 7 días, "
                 "−31 % a 14). El día 5 ya recibe parte de la corrección (+17 cm el 20 nov; a 5 días sin_autoajuste 0,550 vs 0,557 m del "
                 "titular). Revisor 20 nov: armado con piezas existentes (misma memoria que el código de Gemini). Si se promueve, el robot "
                 "calcula la memoria después de aplicar_titular (habría que tocar robot.py)."}

# ---------------------------------------------------------------- Cerebro de Mazar 19 nov (aprobación permanente de Luis, 7 nov)
_OR_C19 = "cerebro 2026-11-19"


def _kmz(ctx, mod):
    """MW por m³/s de Mazar con la conversión del titular (eficiencia × salto a Amaluza)."""
    par = mod.get("_par") or {}
    if not par.get("eficiencia_mazar"):
        return None
    return 0.00981 * float(par["eficiencia_mazar"]) * max(20.0, float(ctx["cota"]) - float(ctx.get("amaluzaCota") or 1975.0))


def _ultimo_domingo_celec(hoy):
    """(día, fila Celec) del último domingo ya cerrado (anterior a hoy) con maz, mol y sop en el Celec diario."""
    cel = _leer_json_lab(F_CELEC_DIA) or {}
    for d in sorted(cel, reverse=True):
        if d >= hoy: continue
        try:
            if datetime.fromisoformat(d).weekday() != 6: continue
        except Exception:
            continue
        x = cel[d] or {}
        if all(isinstance(x.get(k), (int, float)) for k in ("maz", "mol", "sop")):
            return d, x
        return None, None   # el último domingo no tiene dato completo: no se busca uno más viejo
    return None, None


def _coca_real_mw(dia):
    """Coca Codo real (MW medios, registro/ccs_rendimiento.json) de un día ya cerrado."""
    r = (_leer(os.path.join("registro", "ccs_rendimiento.json"), {}) or {}).get(dia) or {}
    v = r.get("real_mw")
    return float(v) if isinstance(v, (int, float)) and v > 0 else None


def _fijar_mazar(ctx, mod, objetivo):
    """objetivo = {día k: MWh de Mazar}. Lleva el turbinado del titular de esos días a ese MWh (en los dos sentidos) vía memoria,
    como domingo_mazar_minimo (el motor no fija MWh). corr = caudal del titular − caudal objetivo (más turbinado = menos agua).
    Revisor 19 nov: con el turbinado MEDIO de cada día del titular (_tit_qt15_media), no el del instante t = k."""
    qt = mod.get("_tit_qt15_media"); k_mw = _kmz(ctx, mod)
    if not qt or not k_mw:
        return None
    corr = [0.0] * 60; det = {}
    for k, mwh in objetivo.items():
        if k >= len(qt) or mwh is None: continue
        q_obj = max(0.0, float(mwh) / 24.0 / k_mw)
        corr[k] = float(qt[k]) - q_obj
        det[str(k)] = {"mwh": round(float(mwh), 1), "q_obj": round(q_obj, 2), "q_titular": round(float(qt[k]), 2)}
    return _sumar_memoria(ctx, corr), det


def _es_feriado_futuro(ctx, k):
    fer = ctx.get("feriados") or []
    return k < len(fer) and bool(fer[k])


def _es_domingo_futuro(ctx, k):
    return (ctx.get("diaSemana0", 1) + k) % 7 == 0      # diaSemana0: 0 = domingo


def _objetivo_domingo_coca(ctx, mod, hoy):
    """MWh de Mazar para un domingo/feriado según 'feriado_domingo_coca_medida': Paute = Paute (Celec) del último domingo +
    (Coca de ese domingo − Coca del último día cerrado); Mazar = MWh de ese domingo × Paute nuevo ÷ Paute del domingo."""
    d, x = _ultimo_domingo_celec(hoy)
    if not d:
        return None, {}
    ayer = (datetime.fromisoformat(hoy) - timedelta(days=1)).date().isoformat()
    c_dom, c_ult = _coca_real_mw(d), _coca_real_mw(ayer)
    if c_dom is None or c_ult is None:
        return None, {}
    p_dom = (float(x["maz"]) + float(x["mol"]) + float(x["sop"])) / 24.0
    if p_dom <= 0:
        return None, {}
    p_nuevo = max(0.0, p_dom + (c_dom - c_ult))
    mwh = float(x["maz"]) * p_nuevo / p_dom
    return mwh, {"domingo": d, "paute_dom_mw": round(p_dom, 1), "coca_dom_mw": c_dom, "coca_ultimo_mw": c_ult, "dia_coca": ayer,
                 "paute_nuevo_mw": round(p_nuevo, 1), "mazar_mwh": round(mwh, 1)}


def c_feriado_como_domingo(P, ctx, mod):
    """Idea del comité 18 nov ('feriado_como_domingo', encargo comite_20261118_1): en los feriados nacionales del horizonte
    (días 0–14, manual.feriados) Mazar turbina el MWh del último domingo con Celec publicado antes de la corrida. Ajuste por el
    reparo del retador (Carbon, 19 nov: 'cambiar la eficiencia a 26,5 hundió candidatos previos'): MWh → m³/s con la conversión
    del titular, no con 26,5 MWh por m³/s·día."""
    ts = mod.get("_ts")
    if not ts:
        return None
    hoy = _ts_dt(ts).date().isoformat()
    d, x = _ultimo_domingo_celec(hoy)
    if not d:
        return None
    obj = {k: float(x["maz"]) for k in range(15) if _es_feriado_futuro(ctx, k)}
    if not obj:
        return P, ctx, {"memoria": list(ctx.get("memoria") or []), "domingo_ref": d, "dias_objetivo": []}
    r = _fijar_mazar(ctx, mod, obj)
    if not r:
        return None
    m, det = r
    return P, ctx, {"memoria": m, "domingo_ref": d, "domingo_mwh": float(x["maz"]), "dias_objetivo": det}


def c_feriado_domingo_coca_medida(P, ctx, mod):
    """Idea 'feriado_domingo_coca_medida' (cerebro 19 nov): en domingos y feriados de los días 0–14, Paute = Paute del último
    domingo + (Coca de ese domingo − Coca medida del último día cerrado) y Mazar = MWh de ese domingo × Paute nuevo ÷ Paute
    del domingo. Paute del domingo con el Celec diario (Mazar + Molino + Sopladora; el cerebro usó Cenace, que guarda ~4 días);
    Coca con registro/ccs_rendimiento.json (real_mw) del día cerrado, no la media móvil de 24 h."""
    ts = mod.get("_ts")
    if not ts:
        return None
    hoy = _ts_dt(ts).date().isoformat()
    mwh, info = _objetivo_domingo_coca(ctx, mod, hoy)
    if mwh is None:
        return None
    obj = {k: mwh for k in range(15) if _es_feriado_futuro(ctx, k) or _es_domingo_futuro(ctx, k)}
    r = _fijar_mazar(ctx, mod, obj)
    if not r:
        return None
    m, det = r
    return P, ctx, dict(info, memoria=m, dias_objetivo=det)


def c_calendario_medido(P, ctx, mod):
    """Escenario 'calendario_medido' (cerebro 19 nov): días 1–7 con Mazar según el calendario medido; desde el día 8 y el
    día 0, titular. Laboral (lunes a viernes, incluido el lunes tras domingo/feriado, como lunes_laboral_cenace) = media Celec
    de Mazar de los 3 últimos laborales; sábado = 0,77 × esa media; domingo y feriado = feriado_domingo_coca_medida. Se apaga
    si el río Coca está en crecida (modelo.coca_rio.crecida). Ojo (cerebro): fijar MWh perdió a 1 día antes (mazar_media_2d
    −21 %, semana_mazar −59 %)."""
    ts = mod.get("_ts")
    if not ts or ((mod.get("coca_rio") or {}).get("crecida")):
        return None
    hoy = _ts_dt(ts).date().isoformat()
    manual = (_leer_json_lab("datos.json") or {}).get("manual") or {}
    lab = _laborales_previos(hoy, manual, 3)
    if len(lab) < 3:
        return None
    base = sum(float(x["maz"]) for _, x in lab) / 3.0
    dom, info = _objetivo_domingo_coca(ctx, mod, hoy)
    if dom is None:
        return None
    obj = {}
    for k in range(1, 8):
        if _es_feriado_futuro(ctx, k) or _es_domingo_futuro(ctx, k):
            obj[k] = dom
        elif (ctx.get("diaSemana0", 1) + k) % 7 == 6:     # sábado
            obj[k] = 0.77 * base
        else:
            obj[k] = base
    r = _fijar_mazar(ctx, mod, obj)
    if not r:
        return None
    m, det = r
    return P, ctx, {"memoria": m, "laboral_mwh": round(base, 1), "laborales": [d for d, _ in lab], "domingo": info, "dias_objetivo": det}


def c_lideres_autoajuste_largo(P, ctx, mod):
    """Idea 'lideres_autoajuste_largo' (cerebro 19 nov): lideres_4 cambiando sin_autoajuste_sesgo50_largo por
    sin_autoajuste_y_autoajuste_largo: balance_3_laborales + esa pieza + embalse_combinado (opcional, al final porque cambia la cota).
    Sin lluvia_gye30 (la idea nombra solo estas 3 piezas)."""
    return _combinar(P, ctx, mod, c_balance_3_laborales, c_sin_autoajuste_y_autoajuste_largo, _opcional(c_embalse_combinado))


_cand_3nov("feriado_como_domingo", c_feriado_como_domingo, "Feriado: Mazar turbina como el último domingo (Celec)",
           "Comité 18 nov (encargo comite_20261118_1, espera +3 % a 1 día): en feriados nacionales confirmados Mazar turbina el MWh del "
           "último domingo con Celec (hoy 776,9 MWh del 15 nov). Cerebro 19 nov: aporta fijar el dato medido cuando Coca mueve el "
           "feriado (43,5 → 29,9 m³/s en un día). Revisor 19 nov: en la corrida de las 14:00 el titular ya pone ~19–20 m³/s el 20 y "
           "el candidato lo sube a ~27. Con la conversión del titular, no 26,5 (reparo del retador).", origen=_OR_C19 + " (comité 18 nov)")
_cand_3nov("feriado_domingo_coca_medida", c_feriado_domingo_coca_medida, "Domingos y feriados: Paute del último domingo corregido por Coca medida",
           "Cerebro de Mazar 19 nov: el domingo 15 Mazar hizo 777 MWh con Coca en ~914 MW; hoy Coca da ~770. Paute = Paute del "
           "domingo + (Coca del domingo − Coca de ayer); Mazar escala con Paute. Hoy ~621 MW de Paute → ~1.016 MWh de Mazar. Suma "
           "calendario y Coca medida, sin usar el pronóstico del río.", origen=_OR_C19)
_cand_3nov("calendario_medido", c_calendario_medido, "Calendario medido días 1–7 (laboral, sábado, domingo/feriado con Coca medida)",
           "Cerebro de Mazar 19 nov: quita la promesa de Coca de la semana que decide la fecha crítica. Laboral = media Celec de los 3 "
           "últimos laborales (~2.223 MWh), sábado = 0,77 × eso, domingo/feriado = feriado_domingo_coca_medida, lunes = laboral; se "
           "apaga con el Coca en crecida. El cerebro calcula 2.116 m el 24–26 nov. Ojo: fijar MWh perdió a 1 día antes "
           "(mazar_media_2d −21 %, semana_mazar −59 %).", origen=_OR_C19)
_cand_3nov("lideres_autoajuste_largo", c_lideres_autoajuste_largo, "Líderes: balance 3 laborales + sin autoajuste y autoajuste largo + embalse",
           "Cerebro de Mazar 19 nov: lideres_4 con sin_autoajuste_y_autoajuste_largo (el mejor a 1 día con > 100 casos: +23,3 %, 132) "
           "en vez de sin_autoajuste_sesgo50_largo; el factor de autoajuste es lo más ligado al signo del error (−0,85). Sin piezas "
           "de madrugada (mazar_noche_dia0_eta −386 %).", origen=_OR_C19)


# ---------------------------------------------------------------- Cerebro de Mazar 20 nov (aprobación permanente de Luis, 7 nov)
_OR_C20 = "cerebro 2026-11-20"
_RIOS_SIN_EMBALSE = ("San Francisco", "Agoyán", "Minas San Francisco", "Delsitanisagua")


def c_puente_sabado_domingo(P, ctx, mod):
    """Idea 'puente_sabado_domingo' (cerebro 20 nov): el sábado que sigue a un viernes de descanso nacional (días 0–14) Mazar
    turbina como un domingo. Ajuste por el reparo del retador (Carbon, 20 nov: 'fijar 777 MWh ignora a Coca'): el MWh del
    domingo se corrige por Coca medida, como feriado_domingo_coca_medida (_objetivo_domingo_coca). El viernes anterior se
    reconoce con manual.feriados (día 0, cuyo viernes ya pasó) o con ctx.feriados (días 1–14)."""
    ts = mod.get("_ts")
    if not ts:
        return None
    hoy_dt = _ts_dt(ts).date(); hoy = hoy_dt.isoformat()
    manual = (_leer_json_lab("datos.json") or {}).get("manual") or {}
    fer_man = set((manual.get("feriados") or {}).keys())
    dias = []
    for k in range(15):
        if (ctx.get("diaSemana0", 1) + k) % 7 != 6:          # sábado (0 = domingo)
            continue
        if k == 0:
            vie = (hoy_dt - timedelta(days=1)).isoformat() in fer_man
        else:
            vie = _es_feriado_futuro(ctx, k - 1)
        if vie:
            dias.append(k)
    if not dias:
        return P, ctx, {"memoria": list(ctx.get("memoria") or []), "dias_objetivo": []}
    mwh, info = _objetivo_domingo_coca(ctx, mod, hoy)
    if mwh is None:
        return None
    r = _fijar_mazar(ctx, mod, {k: mwh for k in dias})
    if not r:
        return None
    m, det = r
    return P, ctx, dict(info, memoria=m, dias_objetivo=det)


def c_rios_sin_embalse_cenace(P, ctx, mod):
    """Idea 'rios_sin_embalse_cenace' (cerebro 20 nov, pieza): días 0–1, suma a 'otras' d = (San Francisco + Agoyán + Minas San
    Francisco + Delsitanisagua, media Cenace de hoy desde las 00:00, mínimo 6 h) − la base que usa el titular para esas
    centrales (el último día con ≥ 20 h, como otras_rios en el robot), si |d| ≥ 100 MW; el día 1 la mitad. Se aplica en la
    parte de 'otras' que sigue a su río (ctx.otrasRios): Δserie = d ÷ (other × frac). Reparo del retador (20 nov): 'mover
    otras de hoy se cancela en demanda'; se mide igual."""
    ts = mod.get("_ts")
    otr = ctx.get("otrasRios") or {}
    other = float(P.get("other") or 0)
    frac = float(otr.get("frac") or 0); se = list(otr.get("serie") or [])
    if not ts or other <= 0 or frac <= 0 or len(se) < 3:
        return None
    hoy = _ts_dt(ts).date().isoformat()
    pl = (_leer_json_lab("serie_cenace.json") or {}).get("plantas") or {}
    x = pl.get(hoy) or {}
    h = float(x.get("horas") or 0)
    if h < 6:
        return None
    base = next((p for d, p in sorted(pl.items(), reverse=True) if float(p.get("horas") or 0) >= 20), None)
    if not base:
        return None
    mw_hoy = sum(float(x.get(n) or 0) for n in _RIOS_SIN_EMBALSE) / h
    mw_base = sum(float(base.get(n) or 0) for n in _RIOS_SIN_EMBALSE) / float(base["horas"])
    d = mw_hoy - mw_base
    info = {"mw_hoy": round(mw_hoy, 1), "horas_hoy": h, "mw_base": round(mw_base, 1), "d_mw": round(d, 1)}
    if abs(d) < 100:
        return P, ctx, dict(info, otrasRios=otr, aplicado=False)
    k = other * frac
    se[0] = round(se[0] + d / k, 4); se[1] = round(se[1] + 0.5 * d / k, 4)
    ctx["otrasRios"] = {"frac": frac, "serie": se}
    return P, ctx, dict(info, otrasRios=ctx["otrasRios"], aplicado=True)


def c_mazar_media_2d_media(P, ctx, mod):
    """mazar_media_2d corregido por el reparo del retador (Carbon, 20 nov: 'su base mazar_media_2d pierde −13 % con el bug de
    caudal instantáneo'): días 0–1 laborales = MWh medio de los 2 últimos laborales del Celec, llevado con _fijar_mazar (turbinado
    MEDIO de cada día del titular, como los candidatos del 19 nov), no con el caudal del instante t = k."""
    ts = mod.get("_ts")
    if not ts:
        return None
    manual = (_leer_json_lab("datos.json") or {}).get("manual") or {}
    hoy = _ts_dt(ts).date().isoformat()
    dias = _laborales_previos(hoy, manual, 2)
    if len(dias) < 2:
        return None
    mwh = sum(float(x["maz"]) for _, x in dias) / 2.0
    obj = {k: mwh for k in (0, 1) if (ctx.get("diaSemana0", 1) + k) % 7 not in (0, 6) and not _es_feriado_futuro(ctx, k)}
    if not obj:
        return P, ctx, {"memoria": list(ctx.get("memoria") or []), "dias_objetivo": []}
    r = _fijar_mazar(ctx, mod, obj)
    if not r:
        return None
    m, det = r
    return P, ctx, {"memoria": m, "mazar_media_mwh": round(mwh, 1), "dias_base": [d for d, _ in dias], "dias_objetivo": det}


c_mazar_media_2d_media_eta = _con_eta(c_mazar_media_2d_media)


def c_media2d_eta_autoajuste_largo(P, ctx, mod):
    """Idea 'media2d_eta_autoajuste_largo' (cerebro 20 nov): mazar_media_2d_eta + sin_autoajuste_y_autoajuste_largo, con la
    pieza de 48 h corregida (turbinado medio del día, reparo del retador)."""
    return _combinar(P, ctx, mod, c_mazar_media_2d_media_eta, c_sin_autoajuste_y_autoajuste_largo)


_cand_3nov("puente_sabado_domingo", c_puente_sabado_domingo, "Puente: el sábado tras un viernes feriado, Mazar como domingo (con Coca medida)",
           "Cerebro de Mazar 20 nov (espera +3 % a 1 día): el titular pone ~1.600 MWh el sábado 21 y ~1.250 el domingo 22; los "
           "domingos midieron 248–777 MWh. Tres puentes en seis semanas (21 nov, 26 dic, 2 ene). Por el reparo del retador, el MWh "
           "del domingo se corrige por Coca medida (como feriado_domingo_coca_medida), no se fija en 777.", origen=_OR_C20)
_cand_3nov("rios_sin_embalse_cenace", c_rios_sin_embalse_cenace, "Ríos sin embalse medidos hoy en Cenace (días 0–1)",
           "Cerebro de Mazar 20 nov (pieza, espera +5 % a 1 día): el 19 nov San Francisco, Agoyán, Minas San Francisco y "
           "Delsitanisagua subieron 262 MW y Paute bajó 210 (causa del investigador). Si la media de hoy en Cenace (≥ 6 h) se aparta "
           "≥ 100 MW de la base del titular, se suma a 'otras' el día 0 y la mitad el día 1. Reparo del retador: puede cancelarse "
           "en la demanda; se mide.", origen=_OR_C20)
_cand_3nov("mazar_media_2d_eta_media", c_mazar_media_2d_media_eta, "Mazar 48 h = media de 2 laborales (turbinado medio, eficiencia medida)",
           "Pieza corregida de mazar_media_2d_eta por el reparo del retador (20 nov): la base usaba el caudal del instante t = k "
           "(bug ya corregido el 19 nov en los candidatos que fijan MWh). Mide si la corrección cambia el +17,6 % de "
           "mazar_media_2d_eta (44 casos).", origen=_OR_C20 + " (reparo del retador)")
_cand_3nov("media2d_eta_autoajuste_largo", c_media2d_eta_autoajuste_largo, "Mazar 48 h media de 2 laborales + sin autoajuste corto y autoajuste largo",
           "Cerebro de Mazar 20 nov (combinación de 2, espera +10 % a 1 día): sin_autoajuste_y_autoajuste_largo (+19,9 %, 156 casos) "
           "+ la pieza corregida mazar_media_2d_eta_media (aún sin casos; su versión sin corregir lleva +17,6 %, 44 casos); la mejora "
           "esperada no está respaldada hasta que la pieza corregida sume días. Tocan piezas distintas (turbinado de 48 h y tendencia).", origen=_OR_C20)


# ---------------------------------------------------------------- Cerebro de Mazar 21 nov (aprobación permanente de Luis, 7 nov)
_OR_C21 = "cerebro 2026-11-21"


def _feriados_conocidos(manual):
    """Feriados nacionales pasados (lista fija del laboratorio) + los del manual (pasados y futuros)."""
    return {"2026-01-01", "2026-02-16", "2026-02-17", "2026-04-03", "2026-05-01", "2026-05-25", "2026-08-10",
            "2026-10-09"} | set(((manual or {}).get("feriados") or {}).keys()) | FERIADOS_LAB


def _laborales_sin_vispera(hoy, manual, n=3, atras=21):
    """Los n últimos laborales completos del Celec ANTERIORES a hoy (_laborales_previos) que no son víspera de feriado
    (el día siguiente no es feriado nacional conocido)."""
    fer = _feriados_conocidos(manual)
    out = []
    for d, x in _laborales_previos(hoy, manual, 3 * n + 3, atras=atras):
        sig = (datetime.fromisoformat(d) + timedelta(days=1)).date().isoformat()
        if sig in fer: continue
        out.append((d, x))
        if len(out) >= n: break
    return out


def _dias_tras_puente(ctx, hoy, manual, kmax=15):
    """Días k (0..kmax-1) que son el PRIMER laboral (lunes a viernes, no feriado) después de un tramo no laboral (fin de
    semana y/o feriados) que contiene al menos un feriado nacional. Pasado: manual + lista fija; futuro: ctx.feriados."""
    fer = _feriados_conocidos(manual)
    d0 = datetime.fromisoformat(hoy).date(); dia0 = ctx.get("diaSemana0", 1) % 7   # 0 = domingo
    def es_fer(k):
        return (k >= 0 and _es_feriado_futuro(ctx, k)) or (d0 + timedelta(days=k)).isoformat() in fer
    def laboral(k):
        return (dia0 + k) % 7 not in (0, 6) and not es_fer(k)
    out = []
    for k in range(kmax):
        if not laboral(k): continue
        j, hubo = k - 1, False
        while j >= k - 5 and not laboral(j):
            hubo = hubo or es_fer(j); j -= 1
        if hubo and j < k - 1: out.append(k)
    return out


def c_lunes_tras_puente_celec(P, ctx, mod):
    """Idea 'lunes_tras_puente_celec' (cerebro 21 nov): el primer laboral después de un feriado nacional o puente (días 0–14),
    Mazar turbina la media Celec de los 3 últimos laborales que no sean víspera de feriado (hoy 16–18 nov: 2.223,5 MWh),
    con el turbinado MEDIO del día del titular (_fijar_mazar). Por el reparo del retador (Carbon, 21 nov: con la eficiencia del
    titular 2.223,5 MWh dan 74,9 m³/s, menos que los 79,4 ya cargados), la conversión MWh → m³/s va con la eficiencia
    medida (_con_eta, abajo): sin eficiencia medida (< 5 días) no corre. Si no hay ese día en el horizonte, el titular sin
    cambios. Solo excluye la víspera inmediata del feriado (revisor 21 nov)."""
    ts = mod.get("_ts")
    if not ts:
        return None
    hoy = _ts_dt(ts).date().isoformat()
    manual = (_leer_json_lab("datos.json") or {}).get("manual") or {}
    dias = _dias_tras_puente(ctx, hoy, manual)
    if not dias:
        return P, ctx, {"memoria": list(ctx.get("memoria") or []), "dias_objetivo": []}
    lab = _laborales_sin_vispera(hoy, manual, 3)
    if len(lab) < 3:
        return None
    base = sum(float(x["maz"]) for _, x in lab) / 3.0
    r = _fijar_mazar(ctx, mod, {k: base for k in dias})
    if not r:
        return None
    m, det = r
    return P, ctx, {"memoria": m, "laboral_mwh": round(base, 1), "laborales": [d for d, _ in lab], "dias_objetivo_lunes": det}


c_lunes_tras_puente_celec_eta = _con_eta(c_lunes_tras_puente_celec)


def c_puente_completo(P, ctx, mod):
    """Idea 'puente_completo' (cerebro 21 nov, combinación de 3): feriado_como_domingo + puente_sabado_domingo +
    lunes_tras_puente_celec (con eficiencia medida); cada pieza toca un día distinto del puente. Sin la pieza de Coca en el
    feriado (el cerebro: ayer restó, +11,8 frente a +16,0 %); el sábado ya va corregido por Coca medida (reparo del retador)."""
    return _combinar(P, ctx, mod, c_feriado_como_domingo, c_puente_sabado_domingo, c_lunes_tras_puente_celec_eta)


_cand_3nov("lunes_tras_puente_celec", c_lunes_tras_puente_celec_eta, "Primer laboral tras un puente: Mazar = media de 3 laborales sin víspera (eficiencia medida)",
           "Cerebro de Mazar 21 nov (espera +5 % a 1 día): el lunes 23 arranca tras el primer descanso nacional medido (20–22 nov). "
           "base_laboral_lunes tomaría el 19 nov (1.626 MWh, víspera del feriado) y lunes_laboral_cenace puede quedarse sin "
           "referencia (serie_cenace guarda ~4 días). Media Celec de los 3 últimos laborales que no son víspera (16–18 nov: "
           "2.223,5 MWh), con el turbinado medio del día. Reparo del retador: con la eficiencia del titular eso da 74,9 m³/s, menos "
           "que los 79,4 ya cargados; por eso convierte con la eficiencia medida.", origen=_OR_C21)
_cand_3nov("puente_completo", c_puente_completo, "Puente completo: feriado como domingo + sábado como domingo + primer laboral medido",
           "Cerebro de Mazar 21 nov (combinación de 3, espera +8 % a 1 día en días de puente): feriado_como_domingo (+16,0 % el "
           "primer día) + puente_sabado_domingo + lunes_tras_puente_celec. Sin sumar la pieza de Coca en el feriado (ayer restó). "
           "Retador: puente_sabado_domingo ya corrige por Coca medida; calendario_medido dio 0,0 % porque no toca el día 0.", origen=_OR_C21)


# ---------------------------------------------------------------- Cerebro de Mazar e investigador 22 nov (aprobación permanente de Luis, 7 nov)
_OR_C22 = "cerebro 2026-11-22"


def _ultimo_sabado_celec(hoy, manual):
    """(día, fila Celec) del último sábado ya cerrado (anterior a hoy) con maz, mol y sop, que NO siga a un feriado
    (un sábado de puente no es la base de un 'sábado normal')."""
    cel = _leer_json_lab(F_CELEC_DIA) or {}
    fer = _feriados_conocidos(manual)
    for d in sorted(cel, reverse=True):
        if d >= hoy: continue
        try:
            dd = datetime.fromisoformat(d)
        except Exception:
            continue
        if dd.weekday() != 5: continue
        if (dd - timedelta(days=1)).date().isoformat() in fer: continue
        x = cel[d] or {}
        if all(isinstance(x.get(k), (int, float)) for k in ("maz", "mol", "sop")):
            return d, x
        return None, None   # el último sábado normal no tiene dato completo: no se busca uno más viejo
    return None, None


def c_sabado_tras_feriado(P, ctx, mod):
    """Idea 'sabado_tras_feriado' del investigador (22 nov): el sábado que sigue a un viernes feriado nacional (días 0–14), Mazar
    turbina el MWh del último SÁBADO normal del Celec (no el de domingo, como puente_sabado_domingo), corregido por Coca medida
    igual que _objetivo_domingo_coca: Paute = Paute de ese sábado + (Coca de ese sábado − Coca del último día cerrado) y Mazar
    escala con Paute. Lo demás, titular. Sin ese sábado en el horizonte no corre (revisor 22 nov)."""
    ts = mod.get("_ts")
    if not ts:
        return None
    hoy_dt = _ts_dt(ts).date(); hoy = hoy_dt.isoformat()
    manual = (_leer_json_lab("datos.json") or {}).get("manual") or {}
    fer = _feriados_conocidos(manual)
    dias = []
    for k in range(15):
        if (ctx.get("diaSemana0", 1) + k) % 7 != 6:          # sábado (0 = domingo)
            continue
        vie = (hoy_dt - timedelta(days=1)).isoformat() in fer if k == 0 else _es_feriado_futuro(ctx, k - 1)
        if vie:
            dias.append(k)
    if not dias:
        return None   # revisor 22 nov: sin ese sábado en el horizonte no corre (si copiara al titular, la permanencia lo retiraría antes del 26 dic)
    d, x = _ultimo_sabado_celec(hoy, manual)
    if not d:
        return None
    ayer = (hoy_dt - timedelta(days=1)).isoformat()
    c_sab, c_ult = _coca_real_mw(d), _coca_real_mw(ayer)
    if c_sab is None or c_ult is None:
        return None
    p_sab = (float(x["maz"]) + float(x["mol"]) + float(x["sop"])) / 24.0
    if p_sab <= 0:
        return None
    p_nuevo = max(0.0, p_sab + (c_sab - c_ult))
    mwh = float(x["maz"]) * p_nuevo / p_sab
    r = _fijar_mazar(ctx, mod, {k: mwh for k in dias})
    if not r:
        return None
    m, det = r
    return P, ctx, {"memoria": m, "sabado_ref": d, "paute_sab_mw": round(p_sab, 1), "coca_sab_mw": c_sab, "coca_ultimo_mw": c_ult,
                    "mazar_mwh": round(mwh, 1), "dias_objetivo": det}


def _coca_subida_desde_dia8(P, ctx, mod):
    """coca_subida_medida solo desde el valor 9 de la serie (perfil_py interpola entre k y k+1, así el día 7 queda como el
    titular; revisor 22 nov): en los días 1–7 el turbinado de Mazar ya lo fija calendario_medido contra el
    turbinado del titular, y bajar ahí el Coca subiría otra vez a Mazar (doble conteo; revisor 22 nov)."""
    s0 = list(ctx.get("serieCoca") or [])
    r = c_coca_subida_medida(P, ctx, mod)
    if not r:
        return None
    P, ctx, c = r
    nueva = [s0[d] if d <= 8 and d < len(s0) else x for d, x in enumerate(ctx["serieCoca"])]
    ctx["serieCoca"] = nueva
    return P, ctx, dict(c, serieCoca=nueva)


def c_semana_seca_medida(P, ctx, mod):
    """Idea 'semana_seca_medida' (cerebro 22 nov, 3 piezas): calendario_medido (Mazar días 1–7 según el calendario medido) +
    Paute con el factor observado recortado a [0, 1] (paute_obs_tope1) + coca_subida_medida solo desde el día 9. Revisor 22 nov:
    con el Coca medido también en los días 1–7, Paute cubría más y Mazar turbinaba objetivo + esa subida (≈ 3.350 MWh el
    viernes): doble conteo; en esos días el calendario ya quita la promesa de Coca. Estricta: con el Coca en crecida no corre."""
    return _combinar(P, ctx, mod, c_calendario_medido, c_paute_obs_tope1, _coca_subida_desde_dia8)


_cand_3nov("sabado_tras_feriado", c_sabado_tras_feriado, "Sábado tras un viernes feriado: Mazar como el último sábado normal (Coca medida)",
           "Investigador 22 nov (corrida del feriado 20 nov 20:00, error 1,06 m): el sábado 21 Mazar hizo 1.686 MWh, como un sábado "
           "normal (14 nov: 1.640), no como domingo (puente_sabado_domingo fijó 1.021 y va −17,6 %). Base = último sábado del Celec "
           "que no siguió a un feriado, corregido por Coca medida; todo lo demás igual. Próximos casos: sábado 26 dic y 2 ene. Espera "
           "+2 % a 1 día, medido solo en esas corridas (los demás días no corre). Revisor 22 nov: la corrección por Coca habría "
           "dado ~2.028 MWh para el 21 nov (real 1.686; el sábado 14 sin corregir, 1.640): puede ir en contra.", origen="investigador 2026-11-22")
_cand_3nov("semana_seca_medida", c_semana_seca_medida, "Semana seca medida: calendario medido + solo la subida que de verdad llega (Paute y Coca)",
           "Cerebro de Mazar 22 nov (3 piezas, espera +10 % a 7 días): la fecha crítica depende a la vez del turbinado laboral, de la "
           "lluvia que llega (Paute con el factor observado, hoy 0,43) y del Coca; cada pieza sola deja viva la subida del 27–29 nov. "
           "A 1 día perderá, como subidas_medidas (−11,7 %). El retador no la objetó. Revisor 22 nov: el Coca medido solo desde el día 9 "
           "(en los días 1–7 el calendario ya fija a Mazar; si no, se contaba dos veces).", origen=_OR_C22)


# ---- Auditor 23 nov: Gemini 23 nov (aprobado por el Claude independiente) e ideas del cerebro de Mazar 23 nov
# (aprobación permanente de Luis, 7 nov).
def c_sin_autoajuste_coca_dia7(P, ctx, mod):
    s_rio = mod.get("serieCocaRio")
    s_tit = ctx.get("serieCoca")
    if not s_rio or not s_tit:
        return None
    ctx["ajuste"] = 1.0
    n = min(len(s_tit), len(s_rio))
    nueva_coca = list(s_tit)
    for i in range(n):
        if i >= 6:
            w = 0.5 if i == 6 else 1.0
            nueva_coca[i] = round((1.0 - w) * s_tit[i] + w * s_rio[i], 4)
    ctx["serieCoca"] = nueva_coca
    return P, ctx, {"ajuste": 1.0, "serieCoca": nueva_coca}


CANDIDATOS["sin_autoajuste_coca_dia7"] = {"f": c_sin_autoajuste_coca_dia7, "promocion": "auto", "origen": "Gemini 2026-11-23", "nombre": "Sin autoajuste y Coca real desde día 7", "hipotesis": "Eliminar el autoajuste conserva las mejoras de corto y mediano plazo (1–7 días) mientras que aplicar el río Coca real (mezcla a la mitad en el índice 6, entero desde el 7) neutraliza el pesimismo a 10 y 14 días. A 1–5 días es idéntico a sin_autoajuste (revisor 23 nov): su valor es medir 10–14 días."}


def c_otras_resto_sin_coca(P, ctx, mod):
    """Cerebro de Mazar 23 nov ('otras_resto_tercio') con el reparo del retador: la parte de las 'otras' centrales sin serie
    propia deja de seguir al río Coca (peso 0 en vez de 1 / 3); los cuatro ríos con GloFAS siguen como el titular."""
    if ctx.get("otrasPesoRf") is not None:
        return None
    if not (ctx.get("otrasRios") or {}).get("serie"):   # revisor 23 nov: sin la serie de los cuatro ríos dejaría todo plano
        return None
    ctx["otrasPesoRf"] = 0.0
    return P, ctx, {"otras_peso_rf": 0.0}


def c_tres_promesas(P, ctx, mod):
    """Cerebro de Mazar 23 nov ('tres_promesas'): subidas_medidas (Paute con factor observado [0, 1] + coca_subida_medida) +
    otras_resto_sin_coca. Turbinado según el despacho del titular."""
    return _combinar(P, ctx, mod, c_coca_subida_medida, c_paute_obs_tope1, c_otras_resto_sin_coca)


_OR_C23 = "cerebro 2026-11-23"
_cand_3nov("otras_resto_sin_coca", c_otras_resto_sin_coca, "Otras centrales sin serie propia: ya no siguen al río Coca",
           "Cerebro de Mazar 23 nov (otras_resto_tercio, espera +8 % a 7 días): hoy las 'otras' sin serie propia (~1.139 MW) suben y "
           "bajan con el Coca (rf entre 0,8 y 1,35); el cerebro proponía un tercio de esa relación. El retador objetó que esas "
           "centrales (Pacífico/sur) no se mueven con el Coca: se programa con peso 0 (quedan planas); los cuatro ríos con GloFAS "
           "no cambian. Distinto de otros_rios_planos (retirado), que quitaba la serie de los cuatro ríos.", origen=_OR_C23)
_cand_3nov("tres_promesas", c_tres_promesas, "Tres promesas medidas: Paute y Coca con lo que llega + otras sin Coca",
           "Cerebro de Mazar 23 nov (espera +10 % a 7 días): caudal, Coca y 'otras' suben con la misma lluvia prevista y juntas apagan "
           "Mazar tres días. = subidas_medidas + otras_resto_sin_coca (pieza ajustada al reparo del retador). No se une a "
           "calendario_medido (anula la pieza) ni a agua_paute_con_viento (empuja al revés).", origen=_OR_C23)


# ---- Auditor 24 nov: ideas del laboratorio del reporte de los cerebros de Mazar 24 nov (segunda revisión, Gemini Neon;
# aprobación permanente de Luis, 7 nov). Las del líder no se programan: mazar_piso_laboral (el retador: el piso de 664 MWh es
# de otro régimen, cota 2.127,9 y Amaluza 1.976) y memoria_fresca_manana (equivale a memoria_desde_dia3, retirado; ventana
# elegida mirando los datos); la del investigador (curva cota-volumen) la refutó el retador (la curva cierra 21 días a ≤ 7 cm).
_OR_C24 = "cerebro 2026-11-24"


def _mazar_proporcion_amaluza(P, ctx, mod, umbral=1971.0):
    """Gemini Neon 24 nov ('mazar_proporcion_amaluza_baja'): con Amaluza bajo 1.971,0 m (cota de la corrida, sin futuro), en los
    días 1–7 con Paute del titular < 500 MW, Mazar genera al menos 0,22 × ese Paute (con Amaluza vacía Mazar sostiene a Molino:
    24 nov 63 de 300 MW). Con Paute ≥ 500 MW no se toca (el titular da ~0,08–0,10 y 0,22 duplicaría a Mazar).
    Solo sube el turbinado donde el titular queda por debajo; vía memoria, como _fijar_mazar. Si no aplica, = titular."""
    am = ctx.get("amaluzaCota")
    if not isinstance(am, (int, float)):
        return None
    if am >= umbral:
        return P, ctx, {"aplicado": False, "amaluza_m": round(float(am), 2)}
    qt = mod.get("_tit_qt15_media"); pa = mod.get("_tit_paute15_media"); k_mw = _kmz(ctx, mod)
    if not qt or not pa or not k_mw:
        return None
    obj = {}
    for k in range(1, 8):
        if k >= len(qt) or k >= len(pa):
            break
        if float(pa[k]) >= 500.0:   # Gemini: "corrige días con Paute en 172–487 MW"; con Paute alto el titular ya da ~0,08–0,10
            continue                 # y 0,22 duplicaría a Mazar (auditor 24 nov, prueba fuera de línea)
        piso = 0.22 * max(0.0, float(pa[k]))
        if float(qt[k]) * k_mw < piso:
            obj[k] = piso * 24.0
    if not obj:
        return P, ctx, {"aplicado": False, "amaluza_m": round(float(am), 2)}
    r = _fijar_mazar(ctx, mod, obj)
    if not r:
        return None
    mem, det = r
    return P, ctx, {"memoria": mem, "aplicado": True, "amaluza_m": round(float(am), 2), "piso_mazar": det}


def c_mazar_proporcion_amaluza_baja(P, ctx, mod):
    """Pieza del 24 nov con su umbral original (Amaluza < 1.971,0 m)."""
    return _mazar_proporcion_amaluza(P, ctx, mod, 1971.0)


def c_otras_rios_anclado_6h(P, ctx, mod):
    """Gemini Neon 24 nov ('otras_rios_anclado_6h'): si San Francisco + Agoyán + Minas San Francisco + Delsitanisagua de hoy
    (media Cenace desde las 00:00, ≥ 6 h) caen > 15 % frente al último día con ≥ 20 h, el día 0 de la serie de los ríos parte de
    esa media y en los días 1–3 la serie no pasa de 1,15 × esa partida (GloFAS prometía rel_7d 2,78 en Jubones). Distinto de
    rios_sin_embalse_cenace (mueve los días 0–1 con |d| ≥ 100 MW en los dos sentidos y no acota la subida)."""
    ts = mod.get("_ts")
    otr = ctx.get("otrasRios") or {}
    other = float(P.get("other") or 0)
    frac = float(otr.get("frac") or 0); se = list(otr.get("serie") or [])
    if not ts or other <= 0 or frac <= 0 or len(se) < 4:
        return None
    hoy = _ts_dt(ts).date().isoformat()
    pl = (_leer_json_lab("serie_cenace.json") or {}).get("plantas") or {}
    x = pl.get(hoy) or {}
    h = float(x.get("horas") or 0)
    if h < 6:
        return None
    # revisor 24 nov: la base del titular (otras_rios del robot) es el último día con ≥ 20 h INCLUIDO hoy; si ya es hoy, el
    # titular parte de lo medido y no se vuelve a restar la caída (solo el tope de los días 1–3, contra el día cerrado anterior)
    base_d, base = next(((d, p) for d, p in sorted(pl.items(), reverse=True) if float(p.get("horas") or 0) >= 20), (None, None))
    ayer = next((p for d, p in sorted(pl.items(), reverse=True) if d < hoy and float(p.get("horas") or 0) >= 20), None)
    if not base or not ayer:
        return None
    mw_hoy = sum(float(x.get(n) or 0) for n in _RIOS_SIN_EMBALSE) / h
    mw_ayer = sum(float(ayer.get(n) or 0) for n in _RIOS_SIN_EMBALSE) / float(ayer["horas"])
    mw_base = sum(float(base.get(n) or 0) for n in _RIOS_SIN_EMBALSE) / float(base["horas"])
    if mw_ayer <= 0:
        return None
    caida = mw_hoy / mw_ayer - 1.0
    info = {"mw_hoy": round(mw_hoy, 1), "horas_hoy": h, "mw_ayer": round(mw_ayer, 1), "cambio": round(caida, 3), "base_es_hoy": base_d == hoy}
    if caida > -0.15:
        return P, ctx, dict(info, aplicado=False)
    k = other * frac
    a0 = max(0.0, se[0] + (0.0 if base_d == hoy else (mw_hoy - mw_base) / k))
    se[0] = round(a0, 4)
    for i in (1, 2, 3):
        se[i] = round(min(float(se[i]), 1.15 * a0), 4)
    ctx["otrasRios"] = {"frac": frac, "serie": se}
    return P, ctx, dict(info, otrasRios=ctx["otrasRios"], aplicado=True)


def c_termica_cenace_3d(P, ctx, mod):
    """Gemini Neon 24 nov ('termica_cenace_3d'): la térmica del titular sale de las medias horas de Cenace de las últimas 24 h
    (t + r, hoy ~1.220 MW); el balance diario de Cenace (registro/generacion.json: vapor + gas + diésel + motores + otros) da
    ~1.030–1.070 MW. Usa la media de los 3 últimos días cerrados del balance. Ojo: la demanda sigue saliendo de las medias horas,
    así que bajar la térmica sube lo que pide Paute (puede ir en contra de lo que esperaba Gemini; se mide igual). Revisor 24 nov: el
    titular incluye las renovables (r, ~16–27 MW de media diaria) y el balance casi no (otros 6–17 MW): ~20 de los ~185 MW de diferencia son eso."""
    ts = mod.get("_ts")
    if not ts:
        return None
    hoy = _ts_dt(ts).date().isoformat()
    bal = ((_leer_json_lab(os.path.join("registro", "generacion.json")) or {}).get("balance")) or {}
    vals = []
    lim = (_ts_dt(ts).date() - timedelta(days=3)).isoformat()   # revisor 24 nov: el balance debe estar al día
    for d in sorted(bal, reverse=True):
        if d >= hoy:
            continue
        if not vals and d < lim:
            return None
        v = bal[d] or {}
        try:
            vals.append(sum(float(v.get(c) or 0) for c in ("vapor", "gas", "diesel", "motores", "otros")))
        except Exception:
            continue
        if len(vals) == 3:
            break
    if len(vals) < 3 or min(vals) < 300:
        return None
    t3 = max(700.0, min(1700.0, sum(vals) / 3.0))
    t0 = float(P.get("therm") or 0)
    P["therm"] = round(t3)
    return P, ctx, {"therm": P["therm"], "therm_titular": round(t0)}


def c_combo_amaluza_rios_termica(P, ctx, mod):
    """Gemini Neon 24 nov ('combo_amaluza_rios_termica', 3 piezas): mazar_proporcion_amaluza_baja + otras_rios_anclado_6h +
    termica_cenace_3d. El piso de Mazar se calcula con el Paute del titular (antes de las otras dos piezas)."""
    return _combinar(P, ctx, mod, c_mazar_proporcion_amaluza_baja, c_otras_rios_anclado_6h, c_termica_cenace_3d)


_cand_3nov("mazar_proporcion_amaluza_baja", c_mazar_proporcion_amaluza_baja, "Amaluza vacía: Mazar al menos 22 % de Paute",
           "Gemini Neon 24 nov (espera +12 % a 3 días): con Amaluza en su piso (1.969,85 m) Mazar sostiene a Molino (esta madrugada "
           "63 MW de 300 de Paute) y no puede caer a 64 MWh aunque Paute baje; el titular lo apaga el miércoles. Si Amaluza < 1.971 m, "
           "días 1–7 con Paute del titular < 500 MW: Mazar ≥ 0,22 × ese Paute. Responde al reparo del retador Opus ('el piso de Mazar lo fija el déficit de "
           "Amaluza') en vez del piso fijo de 664 MWh.", origen=_OR_C24)
_cand_3nov("otras_rios_anclado_6h", c_otras_rios_anclado_6h, "Ríos sin embalse: partir de lo medido hoy y no creer subidas > 15 % (días 1–3)",
           "Gemini Neon 24 nov (espera +10 % a 3 días): hoy los 4 ríos sin embalse cayeron de 557 a ~430 MW (−23 % con 14,5 h) mientras GloFAS "
           "promete subirlos (Jubones rel_7d 2,78) y eso desplaza 338 MW de Paute el miércoles. Si caen > 15 % frente a ayer, el día 0 "
           "parte de la media de hoy y los días 1–3 se acotan a 1,15 × esa partida.", origen=_OR_C24)
_cand_3nov("termica_cenace_3d", c_termica_cenace_3d, "Térmica del balance diario de Cenace (3 días)",
           "Gemini Neon 24 nov (pieza): la térmica del titular (~1.220 MW, medias horas de Cenace) está ~190 MW sobre el balance "
           "diario (1.021–1.072 MW en 9 días). Usa la media de 3 días cerrados del balance. La demanda no cambia: más Paute.", origen=_OR_C24)
_cand_3nov("combo_amaluza_rios_termica", c_combo_amaluza_rios_termica, "Amaluza + ríos anclados + térmica del balance",
           "Gemini Neon 24 nov (3 piezas, espera +15 % a 3 y 7 días y en fecha_critica): mazar_proporcion_amaluza_baja + "
           "otras_rios_anclado_6h + termica_cenace_3d.", origen=_OR_C24)


# ---- Auditor 25 nov: ideas del laboratorio del reporte de los cerebros de Mazar 25 nov (líder Fable, retador Opus, segunda
# revisión Gemini Neon; aprobación permanente de Luis, 7 nov). Se programan las versiones que recogen los reparos:
# eta_laboral_coca_dia3 (Gemini: Coca medido desde el día 3 para no tocar el plazo de 1 día; mazar_media_2d ya solo actúa en
# laborales), coca_dia0_recesion_mediana (Gemini, en vez de coca_dia0_ahora del líder: con 'ahora' el 24 nov habría clavado
# 1.200 MW y Coca Codo dio 980) y mazar_proporcion_amaluza_1972 (Gemini: umbral de la Ficha 5).
_OR_C25 = "cerebro 2026-11-25"


def _coca_subida_desde_dia3(P, ctx, mod):
    """coca_subida_medida solo desde el valor 4 de la serie (perfil_py interpola entre k y k+1: los días 0–2 quedan como el
    titular y el día 3 empieza a acercarse a la subida medida)."""
    s0 = list(ctx.get("serieCoca") or [])
    r = c_coca_subida_medida(P, ctx, mod)
    if not r:
        return None
    P, ctx, c = r
    nueva = [s0[d] if d <= 3 and d < len(s0) else x for d, x in enumerate(ctx["serieCoca"])]
    ctx["serieCoca"] = nueva
    return P, ctx, dict(c, serieCoca=nueva)


def c_eta_laboral_coca_dia3(P, ctx, mod):
    """Cerebro de Mazar 25 nov ('eta_coca_medida' del líder, en la versión de Gemini Neon 'eta_laboral_coca_dia3'):
    mazar_media_2d_eta en los días 0–1 (solo laborales: los fines de semana y feriados ya quedan como el titular) + la subida
    medida del Coca solo desde el día 3. Estricta. La pieza del Coca va primero (no toca los días 0–2)."""
    return _combinar(P, ctx, mod, _coca_subida_desde_dia3, c_mazar_media_2d_eta)


def c_coca_dia0_recesion_mediana(P, ctx, mod):
    """Gemini Neon 25 nov ('coca_dia0_recesion_mediana'): si el río Coca de las últimas 2 h (coca_rio.ahora) está por debajo
    de 0,75 × su media de 24 h (recesión tras un pico), el día 0 usa el río 0,5 × ahora + 0,5 × mediana de 7 días, pasado a MW
    con la misma fórmula del robot y el mismo rendimiento que el titular (qCoca × MW_nuevo ÷ MW_24h). Solo cambia el punto de
    partida de la serie (día 0 → día 1 del titular); los días 1+ = titular. Solo baja: si no es menor, = titular."""
    cr = mod.get("coca_rio") or {}
    try:
        ahora, q24, m7, mw24 = (float(cr[k]) for k in ("ahora", "q24", "mediana7", "mw24"))
        k_, e_, cap = float(cr.get("k") or 5.25), float(cr.get("e") or 21.0), float(cr.get("tope") or 1200.0)
    except Exception:
        return None
    s = list(ctx.get("serieCoca") or [])
    q0 = float(P.get("qCoca") or 0)
    if q24 <= 0 or mw24 <= 0 or q0 <= 0 or len(s) < 2:
        return None
    info = {"rio_ahora": round(ahora, 1), "rio_q24": round(q24, 1), "rio_mediana7": round(m7, 1)}
    if ahora >= 0.75 * q24:
        return P, ctx, dict(info, aplicado=False)
    q_nuevo = 0.5 * ahora + 0.5 * m7
    mw_nuevo = max(0.0, min(cap, k_ * (q_nuevo - e_)))
    q1 = max(80.0, min(450.0, q0 * mw_nuevo / mw24))
    s0_nuevo = round(q1 / q0 * float(s[0]), 4)
    if s0_nuevo >= float(s[0]):
        return P, ctx, dict(info, aplicado=False)
    # auditor 25 nov (prueba fuera de línea): no se toca P["qCoca"] (las 'otras' siguen al Coca con rf = qc / qCoca y subirían
    # en todo el horizonte); solo el punto de partida de la serie: el día 0 va de ese caudal al del titular en el día 1. Revisor
    # 25 nov: se acepta el acople del titular: en el día 0 las 'otras' también bajan con el Coca (rf, piso 0,8; con el río en
    # 140 m³/s ≈ −0,30 de los −0,65 m a 1 día). Es el mismo acople que usa el titular cuando el Coca baja.
    nueva = [s0_nuevo] + [float(x) for x in s[1:]]
    ctx["serieCoca"] = nueva
    return P, ctx, dict(info, aplicado=True, qCoca_dia0=round(q1, 1), qCoca_titular=int(q0), rio_dia0=round(q_nuevo, 1), serieCoca=nueva)


def c_mazar_proporcion_amaluza_1972(P, ctx, mod):
    """Gemini Neon 25 nov ('amaluza_baja_1972_combo', pieza): mazar_proporcion_amaluza_baja con el umbral de Amaluza en 1.972,0 m
    (límite de la Ficha 5; el 24 nov con 1.971,54 m Mazar sostuvo 18 % de Molino y la pieza de 1.971,0 no se activó)."""
    return _mazar_proporcion_amaluza(P, ctx, mod, 1972.0)


_cand_3nov("eta_laboral_coca_dia3", c_eta_laboral_coca_dia3, "Mazar 48 h con eficiencia medida + Coca medido desde el día 3",
           "Cerebro de Mazar 25 nov (líder: eta_coca_medida, espera +8 % a 1 día y +40 % a 7). Reparos: el retador dice que el +73,5 % "
           "de coca_subida_medida a 7 días sale de 3 días en que el Coca no llegó y a 3 días pierde; Gemini Neon, que con la memoria de 48 h "
           "el Coca desde el día 2 contamina el plazo de 1 día y propuso eta_laboral_coca_dia3: Coca medido solo desde el día 3. "
           "mazar_media_2d_eta ya solo actúa en días laborales.", origen=_OR_C25)
_cand_3nov("coca_dia0_recesion_mediana", c_coca_dia0_recesion_mediana, "Coca en recesión: día 0 entre el río de ahora y su mediana de 7 días",
           "Gemini Neon 25 nov (espera +6 % a 1 día), en lugar de coca_dia0_ahora del líder (Gemini: con el río de ahora el 24 nov habría "
           "fijado 1.200 MW y Coca Codo dio 980; el líder confundió q24 con el caudal amortiguado). Si el río de las últimas 2 h < 0,75 × "
           "su media de 24 h, el día 0 parte de 0,5 × ahora + 0,5 × mediana de 7 días (mismo rendimiento que el titular) y va al caudal "
           "del titular en el día 1; días 1+ = titular. Como en el titular, las 'otras' siguen al Coca en el día 0 (revisor: con el río en "
           "140 m³/s, ~−0,30 de los −0,65 m a 1 día vienen de ese acople).",
           origen=_OR_C25)
_cand_3nov("mazar_proporcion_amaluza_1972", c_mazar_proporcion_amaluza_1972, "Amaluza baja (< 1.972 m): Mazar al menos 22 % de Paute",
           "Gemini Neon 25 nov (amaluza_baja_1972_combo, espera +12 % a 3 y 7 días): la pieza del 24 nov con umbral 1.972,0 m (Ficha 5) "
           "en vez de 1.971,0. Ojo: el umbral se movió después de ver que el 24 nov (1.971,54 m) no se activó; vale lo que mida desde hoy. "
           "La versión combinada (con ríos anclados y térmica) no se programa hoy (tope de 6 por día).", origen=_OR_C25)


# ---- Auditor 25 nov: segundo auditor Gemini 24 nov (rama candidato/gemini-2026-11-24-acotado_otras_sin_coca; Claude
# independiente). acotado_otras_sin_coca: APROBADO CON CAMBIOS (armado con las dos piezas existentes, que traen sus protecciones:
# sin la serie de los cuatro ríos no corre). paute_bruto_dia1: RECHAZADO (perfil_py interpola: cambia t ∈ (0, 2), no solo el día 1;
# variante débil de paute_sin_ajuste, retirado el 19 nov con +0,8 % a 1 día).
def c_acotado_otras_sin_coca(P, ctx, mod):
    """Gemini 24 nov: autoajuste_acotado_1 (ajuste ≤ 1) + otras_resto_sin_coca (las 'otras' sin serie propia no siguen al Coca)."""
    return _combinar(P, ctx, mod, c_autoajuste_acotado_1, c_otras_resto_sin_coca)


CANDIDATOS["acotado_otras_sin_coca"] = {"f": c_acotado_otras_sin_coca, "promocion": "luis", "origen": "Gemini 2026-11-24",
    "nombre": "Autoajuste ≤ 1 y otras hidroeléctricas sin Coca",
    "hipotesis": "Acotar el autoajuste a ≤ 1,0 y desvincular del río Coca las 'otras' centrales sin serie propia quita dos fuentes de "
                 "ruido a la vez. Revisor 25 nov: es la suma de autoajuste_acotado_1 y otras_resto_sin_coca; lo esperable es a 7 días "
                 "(otras_resto_sin_coca apuntaba a +8 % a 7), no a 1–3; la parte acotada solo actúa en corridas con ajuste > 1."}


# ---- Auditor 26 nov: ideas de los cerebros del 26 nov (aprobación permanente de Luis, 7 nov; Claude independiente).
_OR_C26 = "cerebro 2026-11-26"
_PUNTA_HORAS = (17.0, 22.0)   # corridas en las que actúa (investigador 26 nov)


def _tipo_dia(f, fer):
    """laboral / sábado / descanso (domingo o feriado)."""
    if f.isoformat() in fer or f.weekday() == 6:
        return "descanso"
    return "sabado" if f.weekday() == 5 else "laboral"


def _acum_mazar(serie, h):
    """MWh acumulados de Mazar desde las 00:00 hasta la hora h (interpolación lineal en los puntos de Cenace
    [horas, {Mazar: MWh}]). None si h queda fuera de lo medido (se tolera 0,6 h al final del día)."""
    pts = sorted((float(x), float(y["Mazar"])) for x, y in serie
                 if isinstance(x, (int, float)) and isinstance(y, dict) and isinstance(y.get("Mazar"), (int, float)))
    if not pts:
        return None
    if h <= pts[0][0]:
        return pts[0][1] * (h / pts[0][0]) if pts[0][0] > 0 and h >= 0 else None
    for (h1, v1), (h2, v2) in zip(pts, pts[1:]):
        if h1 <= h <= h2:
            return v1 + (v2 - v1) * ((h - h1) / (h2 - h1) if h2 > h1 else 0.0)
    if h - pts[-1][0] > 0.6:
        return None
    if len(pts) >= 2 and pts[-1][0] > pts[-2][0]:   # revisor 26 nov: extrapola con la pendiente del último tramo (días que cierran en 23,5 h)
        pend = (pts[-1][1] - pts[-2][1]) / (pts[-1][0] - pts[-2][0])
        return pts[-1][1] + max(0.0, pend) * (h - pts[-1][0])
    return pts[-1][1]


def _punta_restante_mw(ts):
    """Investigador (Fable) 26 nov. MW medios que Mazar turbinaría desde la hora de la corrida hasta las 24:00 de hoy:
    mediana de esas mismas horas en los últimos 3 días del mismo tipo (Cenace acumulado de registro/generacion_hist.json),
    escalada por la razón entre los MW de Mazar de las últimas 2 h de hoy y la mediana de esas 2 h en esos días (0,5–1,5).
    Solo datos anteriores a la corrida. Devuelve (mw, info) o (None, motivo)."""
    ahora = _ts_dt(ts); hoy = ahora.date()
    h0 = ahora.hour + ahora.minute / 60.0
    if not (_PUNTA_HORAS[0] <= h0 <= _PUNTA_HORAS[1]):
        return None, "fuera de 17–22 h"
    plantas = (_leer_json_lab(F_GEN_HIST) or {}).get("plantas") or {}
    man = (_leer_json_lab("datos.json") or {}).get("manual") or {}
    fer = set((man.get("feriados") or {}).keys()) | FERIADOS_LAB
    tipo = _tipo_dia(hoy, fer)
    ser_hoy = plantas.get(hoy.isoformat()) or []
    pts_hoy = [float(x) for x, y in ser_hoy if isinstance(x, (int, float)) and float(x) <= h0 + 1e-9
               and isinstance(y, dict) and isinstance(y.get("Mazar"), (int, float))]
    if not pts_hoy or max(pts_hoy) < h0 - 0.75 or max(pts_hoy) < 2.5:
        return None, "Cenace de hoy sin las últimas horas"
    hu = max(pts_hoy)   # última hora medida de hoy (≤ la corrida)
    a_hoy, b_hoy = _acum_mazar([p for p in ser_hoy if float(p[0]) <= hu + 1e-9], hu), \
        _acum_mazar([p for p in ser_hoy if float(p[0]) <= hu + 1e-9], hu - 2.0)
    if a_hoy is None or b_hoy is None:
        return None, "Cenace de hoy incompleto"
    mw_2h_hoy = max(0.0, (a_hoy - b_hoy) / 2.0)
    resto, ult2 = [], []
    for k in range(1, 8):
        f = hoy - timedelta(days=k)
        if _tipo_dia(f, fer) != tipo:
            continue
        s = plantas.get(f.isoformat()) or []
        e24, eh, eu, eu2 = _acum_mazar(s, 24.0), _acum_mazar(s, h0), _acum_mazar(s, hu), _acum_mazar(s, hu - 2.0)
        if None in (e24, eh, eu, eu2):
            continue
        resto.append(max(0.0, (e24 - eh) / max(0.5, 24.0 - h0))); ult2.append(max(0.0, (eu - eu2) / 2.0))
        if len(resto) == 3:
            break
    if len(resto) < 2:
        return None, f"menos de 2 días '{tipo}' con Cenace completo"
    m_resto, m_2h = statistics.median(resto), statistics.median(ult2)
    razon = 1.0 if m_2h < 5.0 else min(1.5, max(0.5, mw_2h_hoy / m_2h))
    return m_resto * razon, {"tipo": tipo, "dias": len(resto), "mw_resto_mediana": round(m_resto, 1),
                             "mw_2h_hoy": round(mw_2h_hoy, 1), "mw_2h_mediana": round(m_2h, 1), "razon": round(razon, 2)}


def c_punta_restante_tarde(P, ctx, mod):
    """Investigador (Fable) 26 nov (versión corregida de mazar_punta_restante del líder: Gemini Neon vio que leía m³/s
    como MW). En corridas de 17:00 a 22:00, el turbinado de Mazar desde la hora de la corrida hasta las 24:00 sale de
    _punta_restante_mw; el resto de las próximas 24 h (día 0 del simulador) queda con el caudal del titular. Se aplica
    vía memoria en el día 0, como mazar_noche_dia0 (con la conversión del titular, reparo del retador del 19 nov)."""
    sin_cambio = (P, ctx, {"memoria": list(ctx.get("memoria") or [])})
    par = mod.get("_par"); qt = mod.get("_tit_qt"); ts = mod.get("_ts")
    if not par or not qt or not ts:
        return None
    mw, info = _punta_restante_mw(ts)
    if mw is None:
        return sin_cambio
    ahora = _ts_dt(ts); h_rest = 24.0 - (ahora.hour + ahora.minute / 60.0)
    kmz = 0.00981 * par["eficiencia_mazar"] * max(20.0, float(ctx["cota"]) - float(ctx.get("amaluzaCota") or 1975.0))
    q_punta = mw / kmz
    qm = mod.get("_tit_qt15_media") or []                      # revisor 26 nov: turbinado medio del día 0 del titular (19 nov)
    qb = float(qm[0]) if qm and isinstance(qm[0], (int, float)) else float(qt[0])
    q0 = (q_punta * h_rest + qb * (24.0 - h_rest)) / 24.0      # media de las próximas 24 h
    corr = [0.0] * 60; corr[0] = -(q0 - qb)
    m = _sumar_memoria(ctx, corr)
    return P, ctx, {"memoria": m, "punta_mw": round(mw, 1), "q_punta_m3s": round(q_punta, 2),
                    "q_dia0_m3s": round(q0, 2), "q_titular_dia0_m3s": round(qb, 2), **info}


_cand_3nov("punta_restante_tarde", c_punta_restante_tarde, "Punta de Mazar que le queda al día (corridas 17–22 h)",
           "Investigador 26 nov (y líder de Mazar, mazar_punta_restante): las corridas de 17 a 21 h fallan del mismo lado (+0,30 a "
           "+0,43 m el 24 nov) porque el titular reparte el día plano y Mazar sigue a ~120 MW hasta la noche. Aquí, de 17:00 a 22:00, "
           "el turbinado desde la corrida hasta las 24:00 = mediana de esas horas en los últimos 3 días del mismo tipo (Cenace), "
           "escalada por los MW de las últimas 2 h frente a esos días (0,5–1,5); el resto del día 0 igual al titular. Con menos de 2 días "
           "del mismo tipo (hoy el Cenace guarda 4 días) = titular. Corrige el reparo de Gemini Neon: usa MW de Cenace (plantas), no "
           "mazar_horas (m³/s).", origen=_OR_C26)


def c_sin_piso_2115(P, ctx, mod):
    """Líder de Mazar 26 nov ('sin_piso_2115'): el titular se detiene en 2.115,0 m y hoy titular y candidatos empatan por
    construcción desde el día 3. Aquí el MISMO cálculo del titular pero la trayectoria sigue bajando: se toma la cota virtual
    (cotaV de simular_py: Mazar sigue turbinando lo que pide Paute), con piso en 2.106,66 m (mínimo de Celec, 17 abr 2024).
    Solo cambia qué cota se mide; no cambia datos.json (la página sigue con el piso)."""
    ctx["_usar_cotaV"] = True
    return P, ctx, {"piso_m": 2106.66}


_cand_3nov("sin_piso_2115", c_sin_piso_2115, "Titular sin el piso de 2.115 m (sigue bajando hasta 2.106,7)",
           "Líder de Mazar 26 nov: con la cota a ~1,3 m de 2.116 el titular y todos los candidatos valen 2.115,0 desde el día 3 y "
           "empatan por construcción. Celec registra 2.106,66 m el 17 abr 2024 con Mazar turbinando 900–2.200 MWh/día debajo de 2.115. "
           "Es el titular con la cota virtual (sin piso) del propio simulador: mide si la cota real sigue bajando o si Cenace raciona "
           "(si raciona, este pierde). Pregunta para Luis (cerebro): ¿mantener el piso en lo publicado? No cambia la página. NO PROMOVIBLE "
           "(revisor 26 nov: la página y el titular no leen la cota virtual; solo mide).",
           origen=_OR_C26)
CANDIDATOS["sin_piso_2115"]["promocion"] = "solo medición"


def _registrar_piso_censurado(ts, tray, log=print):
    """Líder de Mazar 26 nov ('registro piso_censurado'; solo registro, no cambia el marcador): por corrida, en qué plazos el
    titular vale 2.115,0 m (piso) y cuántos candidatos también, para leer 'empate'/'pierde' de las próximas semanas.
    laboratorio/piso_censurado.json, 40 días."""
    f = os.path.join("laboratorio", "piso_censurado.json")
    reg = _leer(f, {"corridas": {}})
    tit = tray.get("titular") or []
    _NO_CUENTA = ("titular", "anterior", "sin_piso_2115", "sin_piso_paute_observado", "sin_piso_paute_entero")   # sin piso (cerebro 27 nov)
    en_piso = lambda t, i: i < len(t) and isinstance(t[i], (int, float)) and abs(t[i] - 2115.0) <= 0.0005
    fila = {"titular_en_piso": [h for i, h in enumerate(HORIZ) if en_piso(tit, i)]}
    fila["candidatos_en_piso"] = {str(h): sum(1 for k, t in tray.items() if k not in _NO_CUENTA and en_piso(t, i))
                                  for i, h in enumerate(HORIZ)}
    fila["candidatos"] = sum(1 for k in tray if k not in _NO_CUENTA)
    reg.setdefault("corridas", {})[ts] = fila
    lim = (datetime.fromisoformat(ts) - timedelta(days=40)).isoformat()
    reg["corridas"] = {k: v for k, v in sorted(reg["corridas"].items()) if k >= lim}
    reg["nota"] = ("Plazos (días) en que el titular de cada corrida vale 2.115,0 m (piso del simulador) y cuántos candidatos "
                   "también: esas verificaciones están censuradas (empatan por construcción). Solo registro (cerebro 26 nov): el "
                   "marcador NO las excluye.")
    _escribir(f, reg, compacto=True)


# ───────────── Ideas de los cerebros del 27 nov (auditor 27 nov; aprobación permanente de Luis, 7 nov) ─────────────
_OR_C27 = "cerebro 2026-11-27"
CONGELADO_C27 = "2026-11-27"


def _paute_f_sin_piso(P, ctx, mod, f_fijo=None):
    """Encargo de Luis (freno del Paute), pedido por el líder de Mazar el 27 nov: el titular SIN piso (cota virtual, como
    sin_piso_2115) con otro factor de la subida prometida del Paute. f_fijo = None → el observado del robot
    (ajuste_paute.observado, hoy 0,022) recortado a [0, 1]; f_fijo = 1,0 → la subida entera. Solo donde la serie bruta sube
    (> 1), igual que el robot; lo demás, como el titular. sin_piso_2115 es el punto del 40 % (factor que aplica el titular)."""
    bruta, info = mod.get("serieMazarBruta"), mod.get("ajuste_paute") or {}
    f = f_fijo if f_fijo is not None else info.get("observado")
    if not bruta or not isinstance(f, (int, float)):
        return None
    f = max(0.0, min(1.0, float(f)))
    actual = ctx.get("serieMazar") or bruta
    serie = [round(1 + (b - 1) * f, 4) if b > 1 else a for a, b in zip(actual, bruta)]
    ctx["serieMazar"] = serie
    ctx["_usar_cotaV"] = True
    return P, ctx, {"serieMazar": serie, "paute_f": round(f, 3), "piso_m": 2106.66}


def c_sin_piso_paute_observado(P, ctx, mod): return _paute_f_sin_piso(P, ctx, mod, None)
def c_sin_piso_paute_entero(P, ctx, mod): return _paute_f_sin_piso(P, ctx, mod, 1.0)


_cand_3nov("sin_piso_paute_observado", c_sin_piso_paute_observado, "Sin piso + subida del Paute con lo que de verdad llegó",
           "Líder de Mazar 27 nov (encargo de Luis: medir el freno del Paute). Con el piso de 2.115 m el titular censura los plazos "
           "de 3–14 días y paute_sin_ajuste / paute_ajuste_completo ya están retirados (reparo del retador y de Gemini Neon). Aquí, "
           "sobre la cota virtual (como sin_piso_2115 = el 40 % que aplica el titular), la subida prometida por la lluvia del Paute "
           "con el factor observado del robot recortado a [0, 1] (hoy 0,022). Junto con sin_piso_paute_entero da los tres puntos "
           "(≈0 %, 40 %, 100 %). NO PROMOVIBLE: solo mide.", origen=_OR_C27)
CANDIDATOS["sin_piso_paute_observado"]["promocion"] = "solo medición"
_cand_3nov("sin_piso_paute_entero", c_sin_piso_paute_entero, "Sin piso + subida del Paute entera (100 %)",
           "Líder de Mazar 27 nov (encargo de Luis: freno del Paute): el extremo opuesto, toda la subida que promete la lluvia del "
           "Paute llega (factor 1,0), sobre la cota virtual. Si el freno del titular (40 %) está bien, este debe perder a 3–7 días "
           "en semanas secas. NO PROMOVIBLE: solo mide.", origen=_OR_C27)
CANDIDATOS["sin_piso_paute_entero"]["promocion"] = "solo medición"


F_ESC_BLOQUE = os.path.join(DIR, "escenarios_bloque.json")
_ESC_Q_BLOQUE = 111.0                 # m³/s de Mazar en bloque (líder 27 nov). CONGELADO 2026-11-27
_ESC_HORAS = (8.5, 12.5, 18.0)        # horas de bloque por día laborable. CONGELADO 2026-11-27
_ESC_SABADO, _ESC_DOMINGO_H = 0.77, 6.0


def _registrar_escenarios_bloque(ts, P, ctx, par, log=print, archivo=None, horas_esc=None, v2=False):
    """Registro 'escenarios_bloque' (líder de Mazar 27 nov; solo registro, no es candidato ni cambia lo publicado): una vez al
    día, en la primera corrida desde las 06:00, fecha de 2.116 y 2.115 m si Mazar turbina 111 m³/s durante 8,5, 12,5 o 18 h
    cada laborable (sábado ×0,77; domingo y feriado 6 h), con la entrada plana en el caudal de Celec de la corrida (P.qMazar)
    y la curva del titular (sin piso: sigue bajando hasta 2.106,66 m). Del día 0 solo cuenta lo que le queda (desde la hora
    de la corrida, ventana 06–24 h). Sin vertido ni Amaluza: es un balance simple para dar el rango honesto junto al número
    grande. Reparo de Gemini Neon: las horas reales se leen del Cenace (plantas por día), no de mazar_horas (m³/s)."""
    if str(ts)[11:13] < "06":
        return
    archivo = archivo or F_ESC_BLOQUE
    reg = _leer(archivo, {"dias": {}}) or {"dias": {}}
    dia = str(ts)[:10]
    if dia in reg.get("dias", {}):
        return
    a, b = par["curva_mazar"]["a"], par["curva_mazar"]["b"]
    vol = lambda x: a * x + b * x * x / 2
    cota_de = lambda v: 2115 + ((-a + math.sqrt(a * a + 2 * b * v)) / b if v > 0 else v / a)
    q_in = float(P.get("qMazar") or 0)
    if q_in <= 0:
        return
    hora = int(str(ts)[11:13]) + int(str(ts)[14:16]) / 60.0
    hora = min(hora, 24.0)
    resto0 = max(0.0, min(1.0, (24.0 - hora) / 18.0))      # fracción del bloque diurno (06–24 h) que queda en el día 0
    fer = ctx.get("feriados") or []
    dsem0 = ctx.get("diaSemana0", 1) % 7                     # 0 = domingo
    fila = {"ts": ts, "cota": round(float(ctx["cota"]), 2), "q_entrada": round(q_in, 1), "hora": round(hora, 2)}
    for h in (horas_esc or _ESC_HORAS):
        V = vol(float(ctx["cota"]) - 2115); tray = [round(float(ctx["cota"]), 2)]
        for k in range(30):
            dsem = (dsem0 + k) % 7
            h_dom = min(_ESC_DOMINGO_H, h) if v2 else _ESC_DOMINGO_H   # v2 (cerebro 28 nov): con 0 h tampoco turbina el domingo
            horas = h_dom if (dsem == 0 or (k < len(fer) and fer[k])) else (h * _ESC_SABADO if dsem == 6 else h)
            frac = resto0 if k == 0 else 1.0
            entra = q_in * (24.0 - hora) * 3600 if k == 0 else q_in * 86400   # revisor 27 nov: el día 0 solo las horas que quedan
            V += (entra - _ESC_Q_BLOQUE * horas * 3600 * frac) / 1e6
            V = max(V, (2106.66 - 2115) * a)                 # revisor 27 nov: piso en la rama lineal (como cotaV del robot)
            tray.append(round(cota_de(V), 2))
        fila[f"{h:g}h"] = {"d2116": _dias_a(tray, 2116.0), "d2115": _dias_a(tray, 2115.0), "cota_1d": tray[1],
                          "cota_3d": tray[3], "cota_7d": tray[7]}
    reg.setdefault("dias", {})[dia] = fila
    reg["dias"] = dict(sorted(reg["dias"].items())[-90:])
    reg["nota"] = ("Líder de Mazar 27 nov, CONGELADO 2026-11-27: días a 2.116/2.115 m si Mazar turbina 111 m³/s 8,5, 12,5 o "
                   "18 h por laborable (sábado ×0,77, domingo/feriado 6 h), entrada plana = caudal Celec de la corrida, curva del "
                   "titular, sin piso. Primera corrida del día desde las 06:00. Solo registro.")
    if v2:
        reg["nota"] = _NOTA_ESC_V2
    _escribir(archivo, reg)


# ───────────── Segundo auditor (Gemini) 26 nov, revisado por el Claude independiente el 27 nov ─────────────
CANDIDATOS["coca_real_desde_dia2"] = {
    "f": _coca_real_desde_dia2, "promocion": "auto", "origen": "Gemini 2026-11-26 (revisado por Claude 27 nov)",
    "nombre": "Río Coca real desde el día 2",
    "hipotesis": ("Gemini 26 nov: usar el pronóstico del río Coca real solo desde el día 2 (días 0–1 del titular, día 2 promedio, "
                  "3+ río real) conserva el día 1 y toma la mejora de coca_rio_real a 5–14 días. Revisor 27 nov: es la pieza sola "
                  "que hoy solo corre combinada (patron_hist_coca_dia2, tend_mitad_coca_dia2); con los días 0–1 iguales al titular "
                  "no puede cumplir el +10 % a 1 día: sirve para medir. Las cifras de Gemini no coinciden con el marcador actual "
                  "(coca_rio_real a 5 días 0,591 vs 1,235 m del titular; a 1 día 0,491 vs 0,411); la dirección sí.")}


# ───────────── Segundo auditor (Gemini) 27 nov, revisado por el Claude independiente el 28 nov ─────────────
# El revisor pidió armarlos con las piezas existentes (_combinar): el código de Gemini daba lo mismo pero podía fallar con
# IndexError si serieCocaRio era más larga que serieCoca. intermedia_base_estiaje: RECHAZADO (fija 16 m³/s todo el horizonte,
# no es un piso; variante de intermedia_fija, retirada).
def c_sin_autoajuste_coca_desde_dia2(P, ctx, mod):
    return _combinar(P, ctx, mod, c_sin_autoajuste, _coca_real_desde_dia2)


def c_memoria_mitad_coca_dia2(P, ctx, mod):
    return _combinar(P, ctx, mod, c_memoria_mitad, _coca_real_desde_dia2)


CANDIDATOS["sin_autoajuste_coca_desde_dia2"] = {
    "f": c_sin_autoajuste_coca_desde_dia2, "promocion": "luis", "origen": "Gemini 2026-11-27 (revisado por Claude 28 nov)",
    "nombre": "Sin autoajuste + río Coca real desde el día 2",
    "hipotesis": ("Gemini 27 nov: sin_autoajuste mejora a 7 días y coca_rio_real a 5–14 días; con el río real solo desde el día 2 "
                  "se evitaría la pérdida de coca_rio_real a 1 día y la de sin_autoajuste a 14 días. Revisor 28 nov: a 1 día es "
                  "exactamente sin_autoajuste (0,440 vs 0,437 m del titular, −0,7 %): no puede cumplir el +10 % a 1 día; sirve para "
                  "medir 3–14 días; promoción 'luis' (revisor 28 nov: que no llegue a titular por arrastre de sin_autoajuste). Cifras del marcador al 28 nov: sin_autoajuste a 7 días +10,8 % y a 14 días −16,6 %; coca_rio_real "
                  "a 5 días +43,7 % y a 14 días +11,8 % (Gemini decía +49 %).")}
CANDIDATOS["memoria_mitad_coca_dia2"] = {
    "f": c_memoria_mitad_coca_dia2, "promocion": "luis", "origen": "Gemini 2026-11-27 (revisado por Claude 28 nov)",
    "nombre": "Media memoria + río Coca real desde el día 2",
    "hipotesis": ("Gemini 27 nov: memoria_mitad baja el rezago a 1 día (0,404 vs 0,437 m, +7,6 %, 162 casos) y el río Coca real "
                  "desde el día 2 toma la mejora de 5–14 días sin la pérdida a 1 día de memoria_mitad_coca_real (retirado, −11 % a "
                  "1 día). Revisor 28 nov: a 1 día es exactamente memoria_mitad; riesgo a 3 días (memoria_mitad −13,6 %) y "
                  "combinado_coca_real se retiró con −47 % a 7 días. Cambia la memoria: espera a Luis.")}


# ───────────── Ideas de los cerebros del 28 nov (auditor 28 nov; aprobación permanente de Luis, 7 nov) ─────────────
_OR_C28 = "cerebro 2026-11-28"
CONGELADO_C28 = "2026-11-28"
# mazar_cerca_critica (investigador 28 nov). Medianas de Mazar (MWh/día) en 2023–2024 (Celec, historial/celec_diario.json) en
# días cuyo cierre del día anterior estuvo en 2.116,0–2.117,5 m: laborable 633,1 (23 días), sábado 573,1 (4), domingo 558,2 (5).
# CONGELADO 2026-11-28 (no se recalculan).
_CERCA_UMBRAL = 2117.5
_CERCA_MWH = {"laboral": 633.1, "sabado": 573.1, "descanso": 558.2}


def _mazar_cenace_24h(ts):
    """MWh de Mazar en las últimas 24 h (Cenace acumulado: hoy hasta la última hora medida + ayer desde esa hora)."""
    ahora = _ts_dt(ts); hoy = ahora.date(); ayer = hoy - timedelta(days=1)
    pl = (_leer_json_lab(F_GEN_HIST) or {}).get("plantas") or {}
    sh, sa = pl.get(hoy.isoformat()) or [], pl.get(ayer.isoformat()) or []
    h0 = ahora.hour + ahora.minute / 60.0
    pts = [float(x) for x, y in sh if isinstance(x, (int, float)) and float(x) <= h0 + 1e-9
           and isinstance(y, dict) and isinstance(y.get("Mazar"), (int, float))]
    hu = max(pts) if pts else 0.0
    if hu < h0 - 2.0:      # revisor 28 nov: sin Cenace reciente de hoy (o sin ningún dato pasadas las 02 h) no se mide
        return None
    e_hoy = _acum_mazar([p for p in sh if float(p[0]) <= hu + 1e-9], hu) if hu > 0 else 0.0
    e24, eh = _acum_mazar(sa, 24.0), (_acum_mazar(sa, hu) if hu > 0 else 0.0)
    if None in (e_hoy, e24, eh):
        return None
    return max(0.0, e_hoy + (e24 - eh))


def c_mazar_cerca_critica(P, ctx, mod):
    """Investigador (Fable) 28 nov. Si la cota de la corrida está bajo 2.117,5 m, el MWh diario de Mazar de los días 0–14 no pasa
    de la mediana 2023–2024 del tramo por tipo de día (_CERCA_MWH) y, en los días 0–1, tampoco de lo que Mazar generó en las
    últimas 24 h (Cenace; revisor 28 nov: un solo día flojo no arrastra los 15 días). Aplicado como tope (solo baja el turbinado del titular, vía memoria con _fijar_mazar); fuera del tramo = titular.
    Lo activa la cota de Mazar, no el filo de agua del Paute (diferencia con cenace_filo_*)."""
    sin_cambio = (P, ctx, {"memoria": list(ctx.get("memoria") or [])})
    ts = mod.get("_ts"); qt = mod.get("_tit_qt15_media"); k_mw = _kmz(ctx, mod)
    if not ts or not qt or not k_mw:
        return None
    if float(ctx["cota"]) >= _CERCA_UMBRAL:
        return sin_cambio
    e24 = _mazar_cenace_24h(ts)
    if e24 is None:
        return None
    man = (_leer_json_lab("datos.json") or {}).get("manual") or {}
    fer = set((man.get("feriados") or {}).keys()) | FERIADOS_LAB
    d0 = _ts_dt(ts).date()
    obj = {}
    for k in range(min(15, len(qt))):
        tope = _CERCA_MWH[_tipo_dia(d0 + timedelta(days=k), fer)]
        if k <= 1: tope = min(tope, e24)      # revisor 28 nov: lo de las últimas 24 h solo topa los días 0–1
        if float(qt[k]) * 24.0 * k_mw > tope:
            obj[k] = tope
    if not obj:
        return sin_cambio
    r = _fijar_mazar(ctx, mod, obj)
    if not r:
        return None
    m, det = r
    return P, ctx, {"memoria": m, "mazar_24h_mwh": round(e24, 1), "topes": det}


_cand_3nov("mazar_cerca_critica", c_mazar_cerca_critica, "Cerca de la zona crítica el despacho recorta Mazar",
           "Investigador 28 nov: el 27 nov el titular cargó un laborable normal (1.675 MWh) y Mazar dio 591,7 con la cota a 0,9 m "
           "de 2.116 (error −0,96 m a 1 día). Celec 2023–2024: en días tras cierre en 2.116,0–2.117,5 m Mazar dio mediana 633 MWh "
           "(laborable, 23 días), 573 (sábado) y 558 (domingo). Aquí, con la cota de la corrida bajo 2.117,5 m, el MWh de Mazar de los "
           "días 0–14 queda topado en esa mediana y, en los días 0–1, también en lo que Mazar generó en las últimas 24 h (Cenace). Pocos casos (sábado 4, domingo 5) y umbral fijado tras el fallo del 27 nov: el 27–28 nov no cuentan como evidencia. Se diferencia de "
           "cenace_filo_* porque lo activa la cota. Umbral y medianas CONGELADOS 2026-11-28.", origen=_OR_C28)


# Registro escenarios_bloque_v2 (líder de Mazar 28 nov): el abanico 8,5–18 h no contuvo al viernes 27 (4 h a 115 MW + 2 h a 60).
# Mismo cálculo que escenarios_bloque (que queda congelado) con 0 y 5 h más; domingo/feriado = mín(6 h, horas del escenario).
# La variante 'entrada = caudal de 00–05 h' no se hace (retador: duplica entrada_noche_mazar0 y laboratorio/noche_mazar.json).
F_ESC_BLOQUE_V2 = os.path.join(DIR, "escenarios_bloque_v2.json")
_ESC_HORAS_V2 = (0.0, 5.0, 8.5, 12.5, 18.0)   # CONGELADO 2026-11-28
_NOTA_ESC_V2 = ("Líder de Mazar 28 nov, CONGELADO 2026-11-28: como escenarios_bloque (111 m³/s, sábado ×0,77, entrada plana = caudal "
                "Celec de la corrida, curva del titular, sin piso) con 0, 5, 8,5, 12,5 y 18 h de bloque por laborable; domingo/feriado "
                "= mín(6 h, horas del escenario). Primera corrida del día desde las 06:00. Solo registro.")


_OR_C29 = "cerebro 2026-11-29"
CONGELADO_C29 = "2026-11-29"
# embalse_area045 (líder de Mazar 29 nov, pieza). embalse_combinado no corre con Amaluza bajo su piso (parametros_modelo.json:
# 1.971,3 m): bajo el piso el volumen vale 0 y el déficit sale 0 (27 nov 23:00 → 29 nov 08:00 sin trayectoria). Aquí, bajo
# 1.972 m, el volumen de Amaluza baja 0,45 hm³ por metro (cifra del líder; revisor 29 nov: el balance diario de Celec es muy
# disperso, 0,04–2,43 hm³/m con 6 días negativos del 9 al 28 nov y mediana 1,02 en amaluza_area.json: el 0,45 es una
# elección incierta), con piso en 1.969,5 m; quiebre no físico en 1.972 m (0,45 abajo, ~0,20 de la curva arriba);
# sobre 1.972 m, la curva del titular (_vol_am). Mismo descuento que embalse_combinado (el déficit frente a la mediana de 7
# días se resta de Mazar). Reparos que quedan escritos (retador y Gemini Neon 29 nov): la curva del titular da 0,08–0,20
# hm³/m entre 1.971 y 1.972 m (0,45 es el borde bajo del balance), el piso 1.969,5 se eligió viendo el mínimo de hoy y el
# descuento depende de la hora del trasvase (cota instantánea de Amaluza). CONGELADO 2026-11-29.
_AREA045, _AREA045_TECHO, _AREA045_PISO = 0.45, 1972.0, 1969.5


def _vol_am045(h, par):
    if h >= _AREA045_TECHO:
        return _vol_am(h, par)
    return _vol_am(_AREA045_TECHO, par) - _AREA045 * (_AREA045_TECHO - max(float(h), _AREA045_PISO))


def c_embalse_area045(P, ctx, mod):
    par = mod.get("_par")
    if not par:
        return None
    ref = _amaluza_ref(par); am = ctx.get("amaluzaCota")
    if ref is None or not isinstance(am, (int, float)):
        return None
    d = _vol_am045(ref, par) - _vol_am045(am, par)
    if abs(d) < 0.05:
        return P, ctx, {"amaluza_normal": ref, "deficit_hm3": round(d, 3)}   # sin traspaso que contar = titular
    a, b = par["curva_mazar"]["a"], par["curva_mazar"]["b"]
    vol = lambda x: a * x + b * x * x / 2
    xo = lambda v: 0.0 if v <= 0 else (-a + math.sqrt(a * a + 2 * b * v)) / b
    c0 = ctx["cota"]; ctx["cota"] = round(2115 + xo(max(0.0, vol(c0 - 2115) - d)), 3)
    ctx["amaluzaCota"] = ref
    return P, ctx, {"amaluza_normal": ref, "amaluza_cota": am, "deficit_hm3": round(d, 3),
                    "cota_mazar": c0, "cota_combinada": ctx["cota"]}


_cand_3nov("embalse_area045", c_embalse_area045, "Mazar + Amaluza con área fija de Amaluza bajo 1.972 m",
           "Líder de Mazar 29 nov: embalse_combinado se apaga con Amaluza bajo su piso de 1.971,3 m (déficit = 0) justo cuando "
           "Amaluza estuvo en su mínimo de 21 días (1.969,85 m el 28 nov) y Mazar turbinó para reponerla. Aquí, bajo 1.972 m, "
           "Amaluza guarda 0,45 hm³ por metro (cifra del líder; el balance diario de Celec es muy disperso: 0,04–2,43 hm³/m del "
           "9 al 28 nov, mediana 1,02 en amaluza_area.json; el 0,45 es una elección incierta), con piso 1.969,5 m; lo que le falta frente a "
           "su mediana de 7 días se descuenta de Mazar. Espera +5 % a 1 día. Reparos (retador, Gemini Neon): 0,45 es el borde "
           "bajo del balance y la curva del titular da 0,08–0,20 entre 1.971 y 1.972 m; el piso se eligió viendo el mínimo de "
           "hoy; el descuento cambia según la hora del trasvase. CONGELADO 2026-11-29.", origen=_OR_C29)


def c_fresca_lunes_coca2(P, ctx, mod):
    """Combinación del líder de Mazar 29 nov: sin_memoria (vaciar la memoria primero) + lunes_laboral_cenace (fijar el lunes
    después) + río Coca real desde el día 2. Estricta como _combinar (lunes_laboral_cenace corre siempre: sin disparo deja el
    titular)."""
    return _combinar(P, ctx, mod, c_sin_memoria, c_lunes_laboral_cenace, _coca_real_desde_dia2)


_cand_3nov("fresca_lunes_coca2", c_fresca_lunes_coca2, "Sin memoria + lunes laboral + Coca real desde el día 2",
           "Líder de Mazar 29 nov (espera +8 % a 1 día): rezago de la memoria (sin_memoria), cambio de tipo de día "
           "(lunes_laboral_cenace) y Coca desde el día 2 (coca_real_desde_dia2). Revisor 29 nov: no son ventanas separadas: la "
           "memoria actúa en todo el horizonte (días 2+ no nulos), así que sin_memoria se pisa con el Coca desde el día 2. Piezas "
           "sueltas ya en sombra. Reparos (Gemini Neon): las cifras del líder son de la ventana de 7 días (en el acumulado "
           "sin_memoria pierde −5,1 % y coca_rio_real −9,3 % a 1 día); lunes_laboral_cenace no se activa este domingo/lunes "
           "(Mazar ya turbinó 462 MWh de madrugada) y, cuando se activa, salta los días con cortes (24–27 nov) y toma el lunes "
           "23 nov (1.972 MWh). Se mide tal como se propuso.", origen=_OR_C29)


# Registros del líder de Mazar 29 nov (solo registro, no cambian ningún número). Se recalculan desde el historial en cada
# corrida (baratos). CONGELADO 2026-11-29.
F_FRENO_REZAGO = os.path.join(DIR, "freno_rezago.json")
F_AMALUZA_AREA = os.path.join(DIR, "amaluza_area.json")


def _registrar_freno_rezago(log=print):
    """freno_rezago: por día de emisión (primera corrida guardada del día, ≥ 05:00), subida de caudal prometida para el día
    siguiente (q0·serie[1] − q0, serie bruta de registro/paute_predicciones.json) frente a lo que llegó (Celec diario − q0) con
    0, 1 y 2 días de rezago. Días con promesa ≤ 2 m³/s = 'seco' (aparte). Resumen: Σ llegó ÷ Σ prometido, últimos 21 días."""
    preds = _leer(os.path.join("registro", "paute_predicciones.json"), []) or []
    obs = {k: v.get("q") for k, v in (_leer(F_CELEC_DIA, {}) or {}).items() if isinstance(v.get("q"), (int, float))}
    primera = {}
    for p in preds:
        try:
            t0 = datetime.fromisoformat(p["ts"])
        except Exception:
            continue
        if t0.hour < 5 or not p.get("q0") or not p.get("serie") or len(p["serie"]) < 2:
            continue
        d = t0.date().isoformat()
        if d not in primera or p["ts"] < primera[d]["ts"]:
            primera[d] = p
    dias = {}
    for d, p in sorted(primera.items()):
        d0 = datetime.fromisoformat(d).date(); q0 = float(p["q0"])
        prom = q0 * float(p["serie"][1]) - q0
        fila = {"ts": p["ts"], "q0": q0, "prometido_m3s": round(prom, 2), "tipo": "seco" if prom <= 2 else "subida"}
        for L in (0, 1, 2):
            o = obs.get((d0 + timedelta(days=1 + L)).isoformat())
            fila[f"llego_r{L}"] = round(o - q0, 2) if o is not None else None
            fila[f"fraccion_r{L}"] = round((o - q0) / prom, 3) if (o is not None and prom > 2) else None
        dias[d] = fila
    claves = sorted(dias)[-21:]
    res = {}
    for L in (0, 1, 2):
        xs = [dias[k] for k in claves if dias[k]["tipo"] == "subida" and dias[k][f"llego_r{L}"] is not None]
        sp = sum(x["prometido_m3s"] for x in xs)
        res[f"r{L}"] = {"casos": len(xs), "fraccion": round(sum(x[f"llego_r{L}"] for x in xs) / sp, 3) if sp > 0 else None}
    res["dias_secos"] = sum(1 for k in claves if dias[k]["tipo"] == "seco")
    with open(F_FRENO_REZAGO, "w", encoding="utf-8") as fo:
        json.dump({"nota": "Líder de Mazar 29 nov (lo pidió el retador el 28): subida de caudal prometida a 1 día vs lo llegado "
                           "con 0, 1 y 2 días de rezago (Celec diario). 'seco' = promesa ≤ 2 m³/s. Solo registro. CONGELADO 2026-11-29.",
                   "resumen_21d": res, "dias": {k: dias[k] for k in sorted(dias)[-60:]}}, fo, ensure_ascii=False, separators=(",", ":"))


def _registrar_amaluza_area(par, log=print):
    """amaluza_area: área implícita diaria de Amaluza (hm³/m) = (lo que soltó Mazar + intermedia 0,46 × caudal de Mazar −
    lo que turbinaron Molino + Sopladora) ÷ cambio de cota de Amaluza (Celec diario). Solo días con |Δ| ≥ 0,3 m. Solo diaria
    (la horaria con el complejo en 0 MW necesita alinear horas de Cenace y Celec: no se hace aquí)."""
    H = _leer(F_CELEC_DIA, {}) or {}
    kms, eta = par["k_molino_sopladora"], par["eficiencia_mazar"]
    beta = float(par.get("beta_cuenca_intermedia", 0.46))   # revisor 29 nov: el del titular (0,4639)
    ks = sorted(H)[-61:]; dias = {}
    for k0, k in zip(ks, ks[1:]):
        p, x = H[k0], H[k]
        try:
            dam = float(x["am"]) - float(p["am"])
            kmz = 0.00981 * eta * max(20.0, float(x["c"]) - float(x["am"]))
            suelta = float(x["maz"]) / kmz * 3600 / 1e6
            molino = (float(x["mol"]) + float(x["sop"])) / kms * 3600 / 1e6
            inter = beta * float(x["q"]) * 0.0864
        except Exception:
            continue
        fila = {"am": x["am"], "d_am_m": round(dam, 3), "neto_hm3": round(suelta + inter - molino, 3)}
        fila["area_hm3_m"] = round((suelta + inter - molino) / dam, 3) if abs(dam) >= 0.3 else None
        dias[k] = fila
    xs = sorted(v["area_hm3_m"] for k, v in dias.items() if k in ks[-14:] and v["area_hm3_m"] is not None and v["area_hm3_m"] > 0)   # negativos = la intermedia supuesta no cuadra (quedan en "dias")
    with open(F_AMALUZA_AREA, "w", encoding="utf-8") as fo:
        json.dump({"nota": "Líder de Mazar 29 nov: área implícita de Amaluza por balance diario de Celec (intermedia = 0,46 × caudal "
                           "de Mazar). Para revisar el piso 1.971,3 m de parametros_modelo.json con ≥ 14 días. Solo registro. CONGELADO 2026-11-29.",
                   "mediana_14d": xs[len(xs) // 2] if xs else None, "casos_14d": len(xs),
                   "negativos_14d": sum(1 for k, v in dias.items() if k in ks[-14:] and (v["area_hm3_m"] or 0) < 0), "dias": dias},
                  fo, ensure_ascii=False, separators=(",", ":"))


# ───────────── Ideas de los cerebros del 30 nov (auditor 30 nov; aprobación permanente de Luis, 7 nov) ─────────────
_OR_C30 = "cerebro 2026-11-30"
CONGELADO_C30 = "2026-11-30"


def _planta_cenace_24h(ts, planta):
    """MWh de una planta del Cenace (registro/generacion_hist.json) en las últimas 24 h, como _mazar_cenace_24h."""
    ahora = _ts_dt(ts); hoy = ahora.date(); ayer = hoy - timedelta(days=1)
    pl = (_leer_json_lab(F_GEN_HIST) or {}).get("plantas") or {}
    conv = lambda s: [[x, {"Mazar": y.get(planta)}] for x, y in (s or []) if isinstance(y, dict)]
    sh, sa = conv(pl.get(hoy.isoformat())), conv(pl.get(ayer.isoformat()))
    h0 = ahora.hour + ahora.minute / 60.0
    pts = [float(x) for x, y in sh if isinstance(x, (int, float)) and float(x) <= h0 + 1e-9 and isinstance(y.get("Mazar"), (int, float))]
    hu = max(pts) if pts else 0.0
    if hu < h0 - 2.0:
        return None
    e_hoy = _acum_mazar([p for p in sh if float(p[0]) <= hu + 1e-9], hu) if hu > 0 else 0.0
    e24, eh = _acum_mazar(sa, 24.0), (_acum_mazar(sa, hu) if hu > 0 else 0.0)
    if None in (e_hoy, e24, eh):
        return None
    return max(0.0, e_hoy + (e24 - eh))


def _amaluza_hora(dt):
    """Cota de Amaluza (Celec 24019, registro/amaluza_cota_horas.json) de la hora de dt o de la hora anterior; None si falta."""
    am = _leer_json_lab(os.path.join("registro", "amaluza_cota_horas.json")) or {}
    for h in (0, 1):
        v = am.get((dt - timedelta(hours=h)).strftime("%Y-%m-%dT%H"))
        if isinstance(v, (int, float)):
            return float(v)
    return None


def c_cuota_mazar_24h_cerca_critica(P, ctx, mod):
    """Investigador (Fable) 30 nov. Con la cota de la corrida bajo 2.117,5 m (a menos de 1,5 m de la zona crítica), los días 0 y 1
    usan como MWh de Mazar la cuota de Mazar en el complejo Paute de las últimas 24 h (Cenace: Mazar ÷ (Mazar + Molino + Sopladora))
    por el Paute (MW) del titular de cada día, en los dos sentidos. Corrección hacia arriba solo si Amaluza bajó más de 1 m en esas
    24 h (horaria Celec): entonces la cuota no queda por debajo de la del titular. Del día 2 en adelante y fuera del tramo = titular.
    Diferencia con mazar_cerca_critica (tope absoluto de MWh) y mazar_proporcion_amaluza_* (piso por nivel de Amaluza): usa la
    cuota reciente y su tendencia, escalada con el Paute del titular. CONGELADO 2026-11-30."""
    sin_cambio = (P, ctx, {"memoria": list(ctx.get("memoria") or []), "aplicado": False})
    ts = mod.get("_ts"); qt = mod.get("_tit_qt15_media"); pa = mod.get("_tit_paute15_media"); k_mw = _kmz(ctx, mod)
    if not ts or not qt or not pa or not k_mw or len(pa) < 2:
        return None
    if float(ctx["cota"]) >= _CERCA_UMBRAL:
        return sin_cambio
    e = {p: _planta_cenace_24h(ts, p) for p in ("Mazar", "Paute", "Sopladora")}
    if any(v is None for v in e.values()) or sum(e.values()) <= 0:
        return None
    cuota = e["Mazar"] / sum(e.values())
    a_now, a_24 = _amaluza_hora(_ts_dt(ts)), _amaluza_hora(_ts_dt(ts) - timedelta(hours=24))
    baja_am = (a_24 - a_now) if (a_now is not None and a_24 is not None) else None
    obj, det = {}, {}
    for k in (0, 1):
        if float(pa[k]) <= 0:
            continue
        c = cuota
        if baja_am is not None and baja_am > 1.0:      # Amaluza se vació: Mazar suele soltar más, no se recorta
            c = max(c, float(qt[k]) * k_mw / float(pa[k]))
        obj[k] = c * float(pa[k]) * 24.0
        det[str(k)] = round(c, 4)
    igual_titular = all(abs(obj[k] - float(qt[k]) * k_mw * 24.0) < 0.5 for k in obj)   # revisor 30 nov
    if not obj:
        return sin_cambio
    r = _fijar_mazar(ctx, mod, obj)
    if not r:
        return None
    m, d = r
    return P, ctx, {"memoria": m, "aplicado": not igual_titular, "cuota_24h": round(cuota, 4), "cuota_usada": det,
                    "amaluza_baja_24h_m": None if baja_am is None else round(baja_am, 2), "mazar": d}


_cand_3nov("cuota_mazar_24h_cerca_critica", c_cuota_mazar_24h_cerca_critica, "Cerca de la crítica: Mazar con su cuota de las últimas 24 h",
           "Investigador 30 nov (error del 28–29 nov: −0,46 m y luego +0,36 a +0,45 m a 1 día): cerca de la zona crítica Mazar no sigue el "
           "calendario sino el reparto con Amaluza. Con la cota bajo 2.117,5 m, los días 0 y 1 usan la cuota de Mazar en el complejo Paute "
           "de las últimas 24 h (Cenace) × el Paute del titular, en los dos sentidos; si Amaluza bajó más de 1 m en esas 24 h, la cuota no "
           "baja de la del titular. 27 nov: cuota 6,7 % → ~1.060 MWh el 28, no ~1.500. Se diferencia de reparto_reciente (retirado: "
           "reparto de días anteriores en todo el horizonte) porque solo actúa cerca de la crítica, días 0–1, con la cuota de 24 h "
           "del Cenace. Reparo del retador: cerca de 2.116 m la cota del titular baja ~40 % menos por MWh que el balance; corregir solo "
           "el reparto puede volverlo optimista. Umbrales CONGELADOS 2026-11-30.", origen=_OR_C30)

# reparto_amaluza_ayer (líder de Mazar 30 nov) AJUSTADO por el retador y Gemini Neon: el líder ajustó 17–29 nov (r −0,85) y mezclaba
# Amaluza horaria de las 00:00 con coeficientes del cierre diario de Celec. Aquí: ajuste en los 20 días 10–29 nov (Celec diario:
# reparto % del día = maz ÷ (maz+mol+sop) contra el cierre de Amaluza del día anterior): r −0,52, pendiente −0,71, 8,28 % en
# 1.971,2 m; media 7,79 %. Usa SOLO el cierre de Celec de ayer (si aún no llegó, la corrida no se mide: no se mezcla la fuente).
# Sesgo de selección: coeficientes elegidos mirando 10–29 nov; solo cuentan días desde el 1 dic. CONGELADO 2026-11-30.
_REPARTO_A, _REPARTO_B, _REPARTO_REF, _REPARTO_MEDIA = 8.28, -0.71, 1971.2, 7.79
_REPARTO_COTA_MAX = 2127.0   # tramo del ajuste (cierres de 2.116–2.127 m)


def c_reparto_amaluza_20d(P, ctx, mod):
    """Líder 30 nov, ajustado por el retador: día 0 = reparto % (8,28 − 0,71 × (Amaluza al cierre de ayer − 1.971,2), entre 5 y 11)
    × Paute del titular × 24 h; día 1 = 7,79 % × Paute del titular. En los dos sentidos (vía memoria). Desde el día 2 = titular."""
    ts = mod.get("_ts"); pa = mod.get("_tit_paute15_media")
    if not ts or not pa or len(pa) < 2:
        return None
    if float(ctx["cota"]) >= _REPARTO_COTA_MAX:
        return P, ctx, {"memoria": list(ctx.get("memoria") or []), "aplicado": False}
    ayer = (_ts_dt(ts).date() - timedelta(days=1)).isoformat()
    am = ((_leer_json_lab(F_CELEC_DIA) or {}).get(ayer) or {}).get("am")
    if not isinstance(am, (int, float)):
        return None
    rep0 = min(11.0, max(5.0, _REPARTO_A + _REPARTO_B * (float(am) - _REPARTO_REF)))
    obj = {0: rep0 / 100.0 * float(pa[0]) * 24.0, 1: _REPARTO_MEDIA / 100.0 * float(pa[1]) * 24.0}
    r = _fijar_mazar(ctx, mod, obj)
    if not r:
        return None
    m, d = r
    return P, ctx, {"memoria": m, "aplicado": True, "amaluza_ayer": round(float(am), 2), "reparto_dia0": round(rep0, 2), "mazar": d}


_cand_3nov("reparto_amaluza_20d", c_reparto_amaluza_20d, "Reparto de Mazar según el cierre de Amaluza de ayer (20 días)",
           "Líder de Mazar 30 nov ('reparto_amaluza_ayer'), ajustado por los reparos del retador y de Gemini Neon: con el cierre de "
           "Amaluza alto, Mazar pone menos del complejo y con Amaluza baja, más. Ajuste en 20 días (10–29 nov, Celec diario): r −0,52, "
           "pendiente −0,71 puntos por metro, 8,28 % en 1.971,2 m (el líder citaba r −0,85 en 13 días). Día 0 con ese reparto, día 1 "
           "con la media 7,79 %, sobre el Paute del titular. Solo con el cierre de Celec de ayer (sin mezclar la horaria). Gemini: "
           "multiplicado por el Paute del titular el error de reparto fue 304 MWh (13 días): la ganancia esperada es incierta. Se "
           "diferencia de mazar_proporcion_amaluza_* (piso de 22 % solo con Amaluza vacía). CONGELADO 2026-11-30; cuentan días desde el 1 dic.",
           origen=_OR_C30)

# Registro hueco_al_piso (líder de Mazar 30 nov): cuánto Paute deja de generar el titular cuando su trayectoria toca el piso de 2.115 m
# (racionamiento implícito que no asigna a cortes, térmica ni importación). Primera corrida del día entre 05:00 y 07:59.
F_HUECO_PISO = os.path.join(DIR, "hueco_al_piso.json")


def _paute_cenace_dia(dia):
    """Paute (Mazar + Molino + Sopladora) medio del día cerrado según Cenace (MW); None si el día no está completo (≥ 23 h)."""
    s = ((_leer_json_lab(F_GEN_HIST) or {}).get("plantas") or {}).get(dia) or []
    if not s:
        return None
    h, y = s[-1]
    if not isinstance(h, (int, float)) or h < 23.0 or not isinstance(y, dict):
        return None
    try:
        return round((float(y["Mazar"]) + float(y["Paute"]) + float(y["Sopladora"])) / float(h), 1)
    except Exception:
        return None


def _registrar_hueco_piso(ts, d_tit, mod, log=print):
    dt = _ts_dt(ts); dia = dt.date().isoformat()
    reg = _leer(F_HUECO_PISO, {"dias": {}})
    reg["nota"] = ("Líder de Mazar 30 nov, CONGELADO 2026-11-30: primera corrida del día entre 05:00 y 07:59. dia_toca = primer día "
                   "con la cota del titular ≤ 2.115,01 m; hueco = Paute (MW) del titular el día anterior − media del Paute en los días "
                   "con la cota ≤ 2.115,01 m (hasta 7 desde que toca; el día anterior puede llevar parte del piso si toca a mitad de día). paute_cenace = Paute medido (Mazar+Molino+Sopladora) al cerrar cada día. Solo registro.")
    dias = reg.setdefault("dias", {})
    pa = mod.get("_tit_paute15_media") or []
    if 5 <= dt.hour < 8 and dia not in dias and pa:
        cot = [float(x["cota"]) for x in d_tit]
        k = next((i for i, c in enumerate(cot) if c <= 2115.01), None)
        fila = {"ts": ts, "dia_toca": k, "paute_titular": [round(float(v), 1) for v in pa[:15]]}
        if k is not None and 1 <= k < len(pa):   # revisor 30 nov: solo los días (hasta 7) en que la trayectoria sigue en el piso
            piso = [float(pa[i]) for i in range(k, min(k + 7, len(pa), len(cot))) if cot[i] <= 2115.01] or [float(pa[k])]
            fila["dias_en_piso"] = len(piso)
            fila.update({"paute_antes_mw": round(float(pa[k - 1]), 1), "paute_piso_mw": round(sum(piso) / len(piso), 1),
                         "hueco_mw": round(float(pa[k - 1]) - sum(piso) / len(piso), 1)})
        dias[dia] = fila
    med = reg.setdefault("paute_cenace", {})
    for n in range(1, 4):
        d = (dt.date() - timedelta(days=n)).isoformat()
        if d not in med:
            v = _paute_cenace_dia(d)
            if v is not None:
                med[d] = v
    lim = (dt.date() - timedelta(days=120)).isoformat()
    reg["dias"] = {k: v for k, v in dias.items() if k >= lim}
    reg["paute_cenace"] = {k: v for k, v in med.items() if k >= lim}
    _escribir(F_HUECO_PISO, reg)


# ───────────── Ideas de los cerebros del 1 dic (auditor 1 dic; aprobación permanente de Luis, 7 nov) ─────────────
_OR_C1D = "cerebro 2026-12-01"


def c_reparto_amaluza_coca_dia2(P, ctx, mod):
    """Líder de Mazar 1 dic ('reparto_amaluza_coca_dia2'), AJUSTADO por el reparo de Gemini Neon: patron_hist_coca_dia2 NO actúa
    solo desde el día 2 (su pieza patron_historico cambia el patrón semanal deltaDia desde el día 0). Versión 'días distintos' de
    verdad: reparto_amaluza_20d en los días 0–1 + río Coca real solo desde el día 2 (_coca_real_desde_dia2, que no toca los días
    0–1). A 1 día es igual a reparto_amaluza_20d; la diferencia se mide a 2–14 días."""
    return _combinar(P, ctx, mod, c_reparto_amaluza_20d, _coca_real_desde_dia2)


def c_reparto_amaluza_patron_coca_dia2(P, ctx, mod):
    """Líder de Mazar 1 dic, versión literal: patron_hist_coca_dia2 completo + reparto_amaluza_20d. Ojo (Gemini Neon): en los días
    0–1 se pisan: el patrón histórico cambia el Paute de esos días y la corrección del reparto se calcula contra el turbinado
    del titular, no contra el del patrón; el MWh de Mazar de los días 0–1 queda cerca del reparto pero no exacto."""
    return _combinar(P, ctx, mod, c_patron_historico, _coca_real_desde_dia2, c_reparto_amaluza_20d)


_cand_3nov("reparto_amaluza_coca_dia2", c_reparto_amaluza_coca_dia2, "Reparto de Amaluza en los días 0–1 + río Coca real desde el día 2",
           "Líder de Mazar 1 dic: unir reparto_amaluza_20d (días 0–1) con la pieza de patron_hist_coca_dia2 que actúa desde el día 2; "
           "esperaba +12 % a 1 día y +15 % a 7. Ajustado por Gemini Neon: la ganancia de patron_hist_coca_dia2 a 1 día viene de "
           "patron_historico, que actúa desde el día 0, así que la unión 'en días distintos' es reparto_amaluza_20d + río Coca real "
           "desde el día 2 (sin el patrón). Reparo del retador (Fable): con la cota en el piso de 2.115 m el marcador está censurado y "
           "puede empatar por construcción. Cuentan días desde el 1 dic.", origen=_OR_C1D)
_cand_3nov("reparto_amaluza_patron_coca_dia2", c_reparto_amaluza_patron_coca_dia2, "Patrón histórico + río Coca desde el día 2 + reparto de Amaluza (días 0–1)",
           "Líder de Mazar 1 dic, versión literal de 'reparto_amaluza_coca_dia2': patron_hist_coca_dia2 completo y encima el reparto "
           "de Amaluza en los días 0–1. Reparo de Gemini Neon: las dos piezas tocan los días 0–1 (el patrón cambia el Paute; el "
           "reparto corrige contra el turbinado del titular), por eso se mide aparte de la versión 'días distintos'. Cuentan días "
           "desde el 1 dic. Revisor 1 dic: patron_historico solo está retirado; esta versión mide si la combinación lo rescata.", origen=_OR_C1D)


# Registro operacion_bajo_2116 (líder de Mazar 1 dic): ficha de 'operación cerca de la crítica' con casos propios. Cada día
# CERRADO con la cota bajo 2.116 m (cierre de Celec o mínimo horario) guarda: cierre y mínimo horario (con su hora), MWh de
# Mazar y horas de bloque (Cenace), reparto % del complejo y cierre de Amaluza (Celec diario), caudal de entrada de 00–05 h
# (Celec horario). Solo registro. Umbrales CONGELADOS 2026-12-01: bloque = ≥ 90 MW medios en el tramo; turbinando = ≥ 5 MW.
F_OP_BAJO_2116 = os.path.join(DIR, "operacion_bajo_2116.json")
_OP_BLOQUE_MW, _OP_TURB_MW = 90.0, 5.0


def _horas_mazar_cenace(serie):
    """Horas con Mazar ≥ 90 MW y ≥ 5 MW medios, por tramos entre puntos consecutivos del Cenace acumulado (tramos ≤ 1,5 h)."""
    pts = sorted((float(x), float(y["Mazar"])) for x, y in (serie or [])
                 if isinstance(x, (int, float)) and isinstance(y, dict) and isinstance(y.get("Mazar"), (int, float)))
    bloque = turb = cubierto = 0.0
    prev = (0.0, 0.0)
    for h, v in pts:
        dh = h - prev[0]
        if 0 < dh <= 1.5:
            mw = (v - prev[1]) / dh
            cubierto += dh
            if mw >= _OP_BLOQUE_MW: bloque += dh
            if mw >= _OP_TURB_MW: turb += dh
        prev = (h, v)
    return round(bloque, 1), round(turb, 1), round(cubierto, 1)


def _registrar_operacion_bajo_2116(ts, log=print):
    dt = _ts_dt(ts)
    reg = _leer(F_OP_BAJO_2116, {"dias": {}})
    reg["nota"] = ("Líder de Mazar 1 dic, CONGELADO 2026-12-01: días cerrados con la cota bajo 2.116 m (cierre Celec o mínimo horario). "
                   "minimo_horario = mínimo de la cota horaria de Celec y su hora; mazar_mwh_cenace = Cenace acumulado del día; "
                   "horas_bloque = horas con Mazar ≥ 90 MW medios; horas_turbinando ≥ 5 MW; reparto_pct = Mazar ÷ (Mazar + Molino + "
                   "Sopladora) del Celec diario; amaluza_cierre = Celec diario; caudal_00_05 = media del caudal horario de Celec de 00 a 05 h. "
                   "Horas en null si el Cenace del día cubre < 20 h; los huecos del Cenace cuentan como 'no turbina' (ver horas_cenace_cubiertas). "
                   "Se reintenta hasta 3 días si el Cenace del día aún no estaba completo. Solo registro.")
    dias = reg.setdefault("dias", {})
    cel = _leer_json_lab(F_CELEC_DIA) or {}
    cot_h = _leer_json_lab(os.path.join("registro", "mazar_cota_horas.json")) or {}
    q_h = _leer_json_lab(os.path.join("registro", "mazar_q_horas.json")) or {}
    gen = (_leer_json_lab(F_GEN_HIST) or {}).get("plantas") or {}
    for n in range(1, 4):
        d = (dt.date() - timedelta(days=n)).isoformat()
        if (d in dias and dias[d].get("mazar_mwh_cenace") is not None) or not isinstance(cel.get(d), dict):   # revisor: reintenta 3 días si el Cenace faltaba
            continue
        x = cel[d]
        horas = {k[11:13]: float(v) for k, v in cot_h.items() if k[:10] == d and isinstance(v, (int, float))}
        if len(horas) < 20:
            continue
        hmin = min(horas, key=lambda k: horas[k])
        cierre = x.get("c")
        if not ((isinstance(cierre, (int, float)) and cierre < 2116.0) or horas[hmin] < 2116.0):
            continue
        serie = gen.get(d) or []
        ult = max([float(p[0]) for p in serie if isinstance(p[0], (int, float))] or [0.0])
        mwh = _acum_mazar(serie, 24.0) if ult >= 23.4 else None   # revisor: _acum_mazar tolera solo 0,6 h al final
        bl, tu, cub = _horas_mazar_cenace(serie) if ult >= 23.4 else (None, None, None)
        if cub is not None and cub < 20.0:   # Cenace con huecos (p. ej. 30 nov, Actions trabado): horas no confiables
            bl = tu = None
        try:
            rep = round(100.0 * float(x["maz"]) / (float(x["maz"]) + float(x["mol"]) + float(x["sop"])), 2)
        except Exception:
            rep = None
        qn = [float(q_h[f"{d}T{h:02d}"]) for h in range(0, 6) if isinstance(q_h.get(f"{d}T{h:02d}"), (int, float))]
        dias[d] = {"cierre_celec": cierre, "minimo_horario": round(horas[hmin], 3), "hora_minimo": hmin,
                   "mazar_mwh_cenace": None if mwh is None else round(mwh, 1), "mazar_mwh_celec": x.get("maz"),
                   "horas_bloque": bl, "horas_turbinando": tu, "horas_cenace_cubiertas": cub, "reparto_pct": rep,
                   "amaluza_cierre": x.get("am"), "caudal_00_05": round(sum(qn) / len(qn), 1) if len(qn) >= 4 else None,
                   "caudal_dia_celec": x.get("q"), "registrado": ts}
        log(f"Laboratorio: operacion_bajo_2116 {d}: cierre {cierre}, mínimo {horas[hmin]:.2f} a las {hmin} h")
    _escribir(F_OP_BAJO_2116, reg)


# ───────────── Ideas de los cerebros del 2 dic y lección del comité (auditor 2 dic; aprobación permanente de Luis, 7 nov) ─────────────
_OR_C2D = "cerebro 2026-12-02"
_PISO_COMPLEJO_MW = 367.0   # mínimo medido del complejo Paute en 21 días (27 nov, con cortes); el líder pedía 480 (mediana de descansos)


def c_piso_complejo_paute(P, ctx, mod):
    """Líder de Mazar 2 dic ('piso_complejo_paute'), AJUSTADO por el reparo del retador (el piso de 480 MW salió de 21 días con
    Coca Codo en 612–873 MW: la muestra no tiene el caso que quiere corregir). En los días 1–14 en que el Paute medio del titular
    baja de 367 MW (el mínimo MEDIDO del complejo en esos 21 días, no la mediana de los descansos), Mazar turbina al menos su
    cuota media (7,79 %, la de reparto_amaluza_20d) de ese piso: 0,0779 × 367 × 24 ≈ 686 MWh. Solo sube el turbinado de Mazar
    (nunca lo baja); los demás días = titular. CONGELADO 2026-12-02."""
    pa = mod.get("_tit_paute15_media"); qt = mod.get("_tit_qt15_media"); k_mw = _kmz(ctx, mod)
    if not pa or not qt or not k_mw:
        return None
    piso_mwh = _REPARTO_MEDIA / 100.0 * _PISO_COMPLEJO_MW * 24.0
    obj = {}
    for k in range(1, min(15, len(pa), len(qt))):
        if float(pa[k]) < _PISO_COMPLEJO_MW and float(qt[k]) * k_mw * 24.0 < piso_mwh:
            obj[k] = piso_mwh
    if not obj:
        return P, ctx, {"memoria": list(ctx.get("memoria") or []), "aplicado": False}
    r = _fijar_mazar(ctx, mod, obj)
    if not r:
        return None
    m, d = r
    return P, ctx, {"memoria": m, "aplicado": True, "dias_con_piso": sorted(obj), "mazar": d}


def c_filo_coca_subida_medida(P, ctx, mod):
    """Líder de Mazar 2 dic ('filo_coca_subida_medida'): cenace_filo_semana + coca_subida_medida, sin otras piezas. Ojo: el líder
    pedía el filo solo en los días 0–1, pero el motor aplica pauteFilo en todo el horizonte (como en cenace_filo_semana); en los
    días en que el titular ya deja al Paute bajo el tope (5–10 dic) el filo no cambia nada. Estricta: si el filo no corre
    (Celec de ayer sin llegar), no se mide. Reparo del retador: las dos piezas se eligieron mirando el marcador (3–4 días)."""
    return _combinar(P, ctx, mod, c_coca_subida_medida, c_cenace_filo_semana)


def _errores_1d_por_dia(mod, n=2, min_casos=12):
    """Error medio a 1 día (predicho − real, m) de los últimos n días-objetivo YA CERRADOS (anteriores al día de la corrida),
    con ≥ min_casos verificaciones cada uno (registro/verificacion.json). Sin datos del futuro."""
    ver = _leer_json_lab(os.path.join("registro", "verificacion.json"))
    ts = mod.get("_ts")
    if not isinstance(ver, list) or not ts:
        return []
    hoy = str(ts)[:10]; ahora = str(ts)[:16]
    por = {}
    for x in ver:
        try:
            if int(x["h"]) != 1 or not isinstance(x.get("err"), (int, float)): continue
            o = str(x["obj_ts"])
            if o[:16] > ahora or o[:10] >= hoy: continue
            por.setdefault(o[:10], []).append(float(x["err"]))
        except Exception:
            continue
    dias = [d for d in sorted(por) if len(por[d]) >= min_casos][-n:]
    return [(d, sum(por[d]) / len(por[d])) for d in dias]


def c_memoria_signo_alterno(P, ctx, mod):
    """leccion_20261201_6 (comité 1 dic, problema mazar_sesgo_error; espera +3 % a 1 día): el error a 1 día cambia de signo entre
    días seguidos (−0,96, −0,46 y +0,36 a +0,45 m del 27 al 29 nov) y un sesgo fijo no lo corrige. La memoria de 48 h arrastra el
    error del régimen anterior. Si anteayer y ayer (días cerrados seguidos) tienen error medio a 1 día de signo contrario y ambos
    ≥ 0,15 m (cambio de régimen), la memoria no actúa en los días 0 y 1 y ese caudal se devuelve en los días 2–3
    (c_memoria_desde_dia3); si no, igual al titular. CONGELADO 2026-12-02."""
    mem = list(ctx.get("memoria") or [])
    e = _errores_1d_por_dia(mod)
    if len(e) < 2:
        return None
    (d1, e1), (d2, e2) = e
    hoy = datetime.fromisoformat(str(mod.get("_ts"))[:10]).date()
    if d2 != (hoy - timedelta(days=1)).isoformat() or d1 != (hoy - timedelta(days=2)).isoformat():
        return None   # revisor 2 dic: solo anteayer y ayer seguidos; si falta uno, no se mide
    alterna = e1 * e2 < 0 and abs(e1) >= 0.15 and abs(e2) >= 0.15
    info = {d1: round(e1, 2), d2: round(e2, 2)}
    if not alterna or not mem:
        return P, ctx, {"memoria": mem, "aplicado": False, "errores_1d": info}
    r = c_memoria_desde_dia3(P, ctx, mod)   # revisor 2 dic: el caudal quitado en los días 0–1 se devuelve en los días 2–3
    if not r:
        return None
    P, ctx, c = r
    return P, ctx, {**c, "aplicado": True, "errores_1d": info}


_cand_3nov("piso_complejo_paute", c_piso_complejo_paute, "Piso del complejo Paute (367 MW medidos) para el turbinado de Mazar",
           "Líder de Mazar 2 dic (espera +25 % a 7 días; aquí se espera +8 % a 7 días): el titular supone el complejo Paute en 0–127 MW "
           "del 5 al 10 dic y Mazar en 0 MWh ocho días, algo que no pasó en 21 días (mínimo medido 367 MW, 27 nov con cortes). "
           "AJUSTADO por el retador (Fable): el piso de 480 MW salía de días con Coca Codo en 612–873 MW; se usa el mínimo medido "
           "(367 MW) y solo se sube el turbinado de Mazar a su cuota media 7,79 % de ese piso (≈ 686 MWh/día) en los días 1–14 en "
           "que el titular deja al Paute por debajo. Molino tiene que pasar los ríos intermedios. CONGELADO 2026-12-02.", origen=_OR_C2D)
_cand_3nov("filo_coca_subida_medida", c_filo_coca_subida_medida, "Paute a filo de agua (Cenace) + Coca solo con la subida medida",
           "Líder de Mazar 2 dic (espera +12 % a 1 día y +50 % a 7; aquí se espera +5 % a 1 día): cenace_filo_semana (mediana de 5 "
           "días de Paute real ÷ filo de agua) junto a coca_subida_medida (el Coca sube solo lo que llegó de verdad en corridas "
           "verificadas). Reparos del retador (Fable): las dos piezas se eligieron mirando el marcador con 3–4 días medidos, y cuando "
           "el filo no actúa el combo no corre (estricto). El motor aplica el filo en todo el horizonte, no solo en los días 0–1.",
           origen=_OR_C2D)
_cand_3nov("memoria_signo_alterno", c_memoria_signo_alterno, "Sin memoria en los días 0–1 cuando el error de ayer cambió de signo",
           "leccion_20261201_6 (lección del comité 1 dic, problema mazar_sesgo_error; espera +3 % a 1 día): el error a 1 día cambia de "
           "signo entre días seguidos y un sesgo fijo no lo corrige (media diaria en registro/verificacion.json: 27 nov −0,56, 28 nov "
           "−0,81, 29 nov +0,18 m; el comité citaba −0,96, −0,46 y +0,36 a +0,45 de corridas sueltas). Si anteayer y ayer tienen error "
           "medio a 1 día de signo contrario y ≥ 0,15 m, la memoria de 48 h no actúa en los días 0–1 y ese caudal se devuelve en los días "
           "2–3 (como memoria_desde_dia3, retirado: aquí solo en cambios de régimen); si no, = titular. Del 15 al 30 nov se habría "
           "activado 3 veces (22, 28 y 30 nov). Distinto de sin_memoria (siempre) y memoria_mitad (siempre a la mitad). "
           "CONGELADO 2026-12-02.", origen="comité 2026-12-01 (leccion_20261201_6)")

# Registro desglose_vs_real (líder de Mazar 2 dic): lo que el titular supuso a 1, 3 y 7 días en la corrida de 05–07 h
# (laboratorio/desglose_7d.json, que ya guarda los días 0–7 desde el 14 nov) junto a lo que después midieron Celec, Cenace y el
# balance diario. Para repartir el sesgo de +1,8 m a 7 días entre piezas (Paute, Coca, otras, caudal, Mazar). Solo registro.
F_DESGLOSE_REAL = os.path.join(DIR, "desglose_vs_real.json")


def _registrar_desglose_real(ts, log=print):
    hoy = str(ts)[:10]
    des = _leer(F_DESGLOSE, {}) or {}
    cel = _leer_json_lab(F_CELEC_DIA) or {}
    bal = _leer(os.path.join("registro", "balance_diario.json"), {}) or {}
    reg = _leer(F_DESGLOSE_REAL, {"casos": {}})
    reg["nota"] = ("Líder de Mazar 2 dic (registro desglose_vs_real): por cada corrida de 05–07 h (desglose_7d.json) y plazo 1, 3 y 7 "
                   "días, lo supuesto por el titular (modelo) y lo medido (real) del día objetivo ya cerrado. La cota del modelo es la del inicio del "
                   "día objetivo (~05 h): compárese con cota_00h (cierre de Celec del día anterior, ~00 h); cota_cierre = ~24 h. Paute = "
                   "(Mazar+Molino+Sopladora)/24 y MWh de Mazar (Celec diario), caudal de entrada (Celec), Coca Codo (ccs_rendimiento), "
                   "otras hidro ≈ hidro del balance − Paute − Coca Codo (aprox.: el 'otras' del modelo incluye más) y generación total del "
                   "balance. El modelo es el valor al inicio del día (paso de 6 h). Solo registro.")
    casos = reg.setdefault("casos", {})
    for d, x in des.items():
        for f in (x.get("dias") or []):
            k = f.get("dia")
            if k not in (1, 3, 7): continue
            obj = f.get("fecha") or (datetime.fromisoformat(d) + timedelta(days=k)).date().isoformat()
            clave = f"{d}+{k}"
            viejo = casos.get(clave)
            if viejo and None not in (viejo.get("real") or {}).values(): continue   # revisor 2 dic: se rellenan los null
            if obj >= hoy or not isinstance(cel.get(obj), dict): continue
            c = cel[obj]
            antes = cel.get((datetime.fromisoformat(obj) - timedelta(days=1)).date().isoformat()) or {}
            try:
                paute = (float(c["maz"]) + float(c["mol"]) + float(c["sop"])) / 24.0
            except Exception:
                continue
            coca = _coca_real_mw(obj)
            b = bal.get(obj) or {}
            otras = round(float(b["hidro"]) - paute - coca, 1) if isinstance(b.get("hidro"), (int, float)) and coca is not None else None
            casos[clave] = {"corrida": x.get("ts"), "plazo": k, "objetivo": obj,
                            "modelo": {"cota": f.get("cota"), "paute_mw": f.get("paute_mw"), "mazar_mwh": f.get("mazar_mwh_aprox"),
                                       "q_entrada": f.get("q_entrada_m3s"), "coca_mw": f.get("coca_mw_aprox"),
                                       "otras_mw": f.get("otras_mw_aprox"), "demanda_mw": x.get("demanda_mw")},
                            "real": {"cota_00h": antes.get("c"), "cota_cierre": c.get("c"), "paute_mw": round(paute, 1), "mazar_mwh": c.get("maz"), "q_entrada": c.get("q"),
                                     "coca_mw": coca, "otras_hidro_mw_aprox": otras,
                                     "generacion_total_mw": b.get("total")}}
    lim = (datetime.fromisoformat(hoy) - timedelta(days=120)).date().isoformat()
    reg["casos"] = {k: v for k, v in sorted(casos.items()) if v.get("objetivo", "") >= lim}
    _escribir(F_DESGLOSE_REAL, reg)


# ───────────── Segundo auditor (Gemini) 1 y 2 dic, revisados por el Claude independiente (auditor 2 dic) ─────────────
def c_memoria_25(P, ctx, mod):
    """Pieza: la memoria de 48 h al 25 % (como c_memoria_mitad con 0,25)."""
    mem = ctx.get("memoria")
    if not mem:
        return None
    nueva = [round(float(x) * 0.25, 2) for x in mem]
    ctx["memoria"] = nueva
    return P, ctx, {"memoria": nueva}


def c_memoria_desde_dia3_coca_dia2(P, ctx, mod):
    return _combinar(P, ctx, mod, c_memoria_desde_dia3, _coca_real_desde_dia2)


def c_memoria_25_coca_dia2(P, ctx, mod):
    return _combinar(P, ctx, mod, c_memoria_25, _coca_real_desde_dia2)


def c_sin_mem_sin_auto_coca_dia2(P, ctx, mod):
    return _combinar(P, ctx, mod, c_sin_memoria, c_sin_autoajuste, _coca_real_desde_dia2)


_cand_3nov("memoria_desde_dia3_coca_dia2", c_memoria_desde_dia3_coca_dia2, "Memoria desde el día 3 + río Coca real desde el día 2",
           "Gemini 1 dic: la memoria no actúa los días 0–1 y se devuelve en los días 2–3 (memoria_desde_dia3, RETIRADO el 14 nov con "
           "−0,6 % a 1 día), más el río Coca real desde el día 2. A 1 día es igual a sin_memoria (+9,7 %, 0,433 vs 0,480 m, 138 casos; "
           "Gemini decía +10 %), así que no puede pasar del +9,7 % a 1 día; lo nuevo se mide a 2–3 días, donde se devuelve el caudal y "
           "la regla no deja empeorar. Revisor (Claude independiente): APROBADO CON CAMBIOS (armado con _combinar, cifras corregidas).",
           origen="Gemini 2026-12-01")
_cand_3nov("memoria_25_coca_dia2", c_memoria_25_coca_dia2, "Memoria al 25 % + río Coca real desde el día 2",
           "Gemini 1 dic: la fuerza intermedia entre sin_memoria (+9,7 % a 1 día pero −26 % a 3 días: 0,988 vs 0,782 m) y "
           "memoria_mitad_coca_dia2 (memoria a la mitad: +5,4 % a 1 día). Lo esperable es ~+7 % a 1 día: es poco probable que llegue "
           "al 10 %. Revisor: APROBADO CON CAMBIOS (pieza c_memoria_25 + _combinar).", origen="Gemini 2026-12-01")
_cand_3nov("sin_mem_sin_auto_coca_dia2", c_sin_mem_sin_auto_coca_dia2, "Sin memoria ni autoajuste + río Coca real desde el día 2",
           "Gemini 2 dic: sin memoria (+9,7 % a 1 día, error medio 0,433 vs 0,480 m) y sin autoajuste (mediana 0,362 vs 0,380 m, pero "
           "error medio −1,8 % a 1 día y −2,8 % a 14) con el Coca real desde el día 2. El autoajuste solo actúa cuando Mazar baja "
           "(robot.py: multiplica dq < 0), así que mientras Mazar suba mide igual que fresca_lunes_coca2. Revisor: APROBADO CON CAMBIOS "
           "(armado con _combinar, cifras corregidas con el marcador). La regla de reemplazo usa el error medio, no la mediana.",
           origen="Gemini 2026-12-02")


def c_sin_mem_coca_real(P, ctx, mod):
    """Sin la memoria de 48 h + río Coca real desde el día 0 (Gemini 3 dic, armado con las piezas existentes)."""
    return _combinar(P, ctx, mod, c_sin_memoria, c_coca_rio_real)


_cand_3nov("sin_mem_coca_real", c_sin_mem_coca_real, "Sin memoria + río Coca real",
           "Gemini 3 dic: une sin_memoria (marcador 3 dic 14:00: +15,2 % pareado a 1 día, 0,433 vs 0,510 m; +17,3 % a 7 días; "
           "−5,9 % a 14) con coca_rio_real (+9,9 % a 1 día; +9,0 % a 14) desde el día 0 (a diferencia de fresca_lunes_coca2 y "
           "sin_mem_sin_auto_coca_dia2, que usan el Coca desde el día 2). Riesgo declarado: a 3 días las dos piezas pierden ~22 % "
           "(1,156 y 1,151 vs 0,945 m) y su hermano memoria_mitad_coca_real se retiró el 22 nov (−11 % a 1 día). Espera +5 % a 1 "
           "día. Revisor Claude: APROBADO CON CAMBIOS (armado con _combinar, cifras del marcador de las 14:00).",
           origen="Gemini 2026-12-03")


# ───────────── Auditor 3 dic: encargos de Luis (2 dic) e ideas del cerebro de Mazar (3 dic) ─────────────
# Encargos de Luis 2 dic ("Si dale en sombra quedaría"): la región de proyección salta (días a 2.115 del titular: 1 dic 2 → 21,
# 2 dic 25–29) porque el modelo supone que el agua alta sigue. Dos candidatos y dos medidas, todo en sombra (promoción "luis").
_OR_L2D = "Luis 2026-12-02"
_OR_C3D = "cerebro 2026-12-03"
_REC_R_CONGELADA = 0.475   # razón diaria del exceso, medida el 2026-12-03 con 180 picos del Celec diario desde 2023 (273 razones); CONGELADA
_REC_PICO_MIN, _REC_PICO_DIF = 1.3, 5.0   # pico = ≥ 1,3 × la mediana de los 7 días previos y ≥ 5 m³/s sobre ella, máximo local


def _q_celec_hasta(hoy):
    """[(día, q)] del Celec diario (caudal de entrada a Mazar, m³/s), solo días YA CERRADOS (anteriores a hoy)."""
    cel = _leer_json_lab(F_CELEC_DIA) or {}
    return [(d, float(cel[d]["q"])) for d in sorted(cel)
            if d < hoy and isinstance((cel[d] or {}).get("q"), (int, float))]


def _recesion_medida(serie):
    """Razón diaria de decaimiento del EXCESO sobre el caudal base después de cada pico pasado (mediana de
    (q[p+j] − base)/(q[p+j−1] − base), j = 1..5, mientras el exceso baje). base = mediana de los 7 días previos al pico.
    Solo con la serie que recibe (días cerrados). Devuelve (razón, n_razones, n_picos)."""
    q = [x for _, x in serie]
    rs, picos = [], 0
    for i in range(7, len(q) - 1):
        b = statistics.median(q[i - 7:i])
        if q[i] >= _REC_PICO_MIN * b and q[i] - b >= _REC_PICO_DIF and q[i] >= q[i - 1] and q[i] >= q[i + 1]:
            picos += 1
            for j in range(1, 6):
                if i + j >= len(q):
                    break
                e0, e1 = q[i + j - 1] - b, q[i + j] - b
                if e0 <= 0 or e1 <= 0 or e1 >= e0:
                    break
                rs.append(e1 / e0)
    if len(rs) < 20:
        return None, len(rs), picos
    return max(0.3, min(0.95, statistics.median(rs))), len(rs), picos


def c_luis_recesion(P, ctx, mod):
    """luis_20261202_recesion (Luis, 2 dic; espera +3 % a 3 días). Si en los últimos 5 días cerrados de Celec hubo un pico de
    caudal de entrada (≥ 1,3 × la mediana de los 7 días previos al pico y ≥ 5 m³/s sobre ella) y el caudal de hoy sigue > 1,1 ×
    esa base, el caudal futuro decae exponencialmente hacia la base: q(d) = base + (q0 − base) × r^d, con r medido SOLO con los
    picos pasados del Celec diario hasta el 2 dic y CONGELADO el 3 dic (0,475; el cálculo de cada corrida queda solo como registro en
    los cambios). Reemplaza la serie
    del Paute del titular (incluida la lluvia pronosticada) en los días 1–60. Si no hay pico reciente o la base no se puede
    calcular, no corre (devuelve None)."""
    ts = mod.get("_ts"); s = ctx.get("serieMazar"); q0 = float(P.get("qMazar") or 0)
    if not ts or not s or q0 <= 0:
        return None
    hoy = str(ts)[:10]
    serie = _q_celec_hasta(hoy)
    if len(serie) < 60:
        return None
    r_hoy, n_r, n_p = _recesion_medida(serie)   # solo registro
    r = _REC_R_CONGELADA
    q = [x for _, x in serie]
    pico = None
    for i in range(len(q) - 1, max(7, len(q) - 5) - 1, -1):
        b = statistics.median(q[i - 7:i])
        if q[i] >= _REC_PICO_MIN * b and q[i] - b >= _REC_PICO_DIF and q[i] >= q[i - 1] and (i == len(q) - 1 or q[i] >= q[i + 1]):
            if pico is None or q[i] > q[pico[0]]:
                pico = (i, b)
    if pico is None:
        return None
    base = pico[1]
    if q0 <= 1.1 * base:
        return None
    nueva = [1.0] + [round((base + (q0 - base) * r ** d) / q0, 4) for d in range(1, len(s))]
    ctx["serieMazar"] = nueva
    return P, ctx, {"serieMazar": nueva, "recesion": {"r": r, "r_medida_hoy": None if r_hoy is None else round(r_hoy, 3), "razones": n_r, "picos_pasados": n_p,
                                                       "pico": serie[pico[0]][0], "q_pico": round(q[pico[0]], 2),
                                                       "base": round(base, 2), "q0": round(q0, 2)}}


# luis_20261202_descuento: fracciones CONGELADAS el 2026-12-03 con datos anteriores a hoy (auditor):
#  - Paute: de la subida que prometía la serie BRUTA (registro/paute_predicciones.json) a 3–7 días llegó 14,8 % (30 días antes del
#    3 dic, 20 fechas, 1.540 casos con subida > 2 m³/s, Celec diario); con el mismo freno del titular (n/(n+10), n = 20 fechas):
#    1 + (0,148 − 1) × 20/30 = 0,43. El titular aplica hoy 0,60 a 1–7 días (ajuste_paute, lo reciente pesa más).
#  - Coca: 0,69 = 1/1,45, sesgo del caudal TOTAL del Paute en noviembre (paute_predicciones, DIARIO 29 nov), aplicado al Coca por
#    encargo de Luis; lo medido en el Coca es ≤ 10 % (_coca_f_medido a 5–7 días, 13 fechas, tope inferior), y ese f dinámico ya lo
#    prueba coca_subida_medida.
_DESC_PAUTE_BRUTA, _DESC_COCA = 0.43, 0.69


def c_luis_descuento(P, ctx, mod):
    """luis_20261202_descuento (Luis, 2 dic; espera +4 % a 7 días). Solo una fracción CONGELADA del caudal EXTRA (sobre el de hoy)
    que prometen la lluvia del Paute y GloFAS del Coca: Paute = 1 + 0,43 × (serie bruta − 1) en los días con subida (en vez del
    0,60 dinámico del titular); Coca = 1 + 0,69 × (serie − 1) en los días 1–14 con subida. Bajadas iguales al titular."""
    sb = mod.get("serieMazarBruta"); s = ctx.get("serieMazar"); sc = ctx.get("serieCoca")
    if not sb or not s:
        return None
    nueva = [round(1 + _DESC_PAUTE_BRUTA * (float(b) - 1), 4) if (d >= 1 and float(b) > 1) else float(x)
             for d, (x, b) in enumerate(zip(s, sb))] + [float(x) for x in s[len(sb):]]
    ctx["serieMazar"] = nueva
    cambios = {"serieMazar": nueva, "fraccion_paute_bruta": _DESC_PAUTE_BRUTA, "fraccion_coca": _DESC_COCA, "congelado": "2026-12-03"}
    if sc:
        nc = [round(1 + _DESC_COCA * (float(x) - 1), 4) if 1 <= d <= 14 and float(x) > 1 else float(x) for d, x in enumerate(sc)]
        ctx["serieCoca"] = nc
        cambios["serieCoca"] = nc
    return P, ctx, cambios


# techo_complejo_paute (cerebro de Mazar 3 dic; espera empate o pérdida a 14 días: el titular ya es optimista, sesgo +3,0 m; se mide
# igual por encargo del cerebro). En la corrida del 3 dic 14:00 los días 2–14 del titular llegan a 1.281 MW y 2.844 MWh (los 1.299 MW
# y 3.010 MWh que citó el líder son de los días 14–20, que este candidato no toca); solo actúa en los días 11–14 (a 14 días
# 2.121,92 → 2.122,17). Techos = máximos de Celec del 12 nov al 2 dic, 1.191 MW y 2.602 MWh, que salen de un solo día (12 nov); sin
# él serían 1.133 MW y 2.319 MWh. CONGELADO 2026-12-03. Reparo de Gemini: coherente con robot.py, qt = max(0, (paute − kms·inter)/(kmz + kms)):
# con el Paute topado, el turbinado de Mazar baja (paute − 1.191)/(kmz + kms) m³/s. Reparo del retador: sube la cota cuando el
# titular ya viene optimista (se mide igual; la regla no deja que gane por suerte). Días 15–30: el motor no guarda el turbinado
# medio del titular más allá del día 14 (_TIT_QT_DIAS), así que el techo solo actúa en los días 2–14.
_TECHO_PAUTE_MW, _TECHO_MAZAR_MWH = 1191.0, 2602.0


def c_techo_complejo_paute(P, ctx, mod):
    pa = mod.get("_tit_paute15_media"); qt = mod.get("_tit_qt15_media"); k_mw = _kmz(ctx, mod)
    kms = float(((mod.get("_par") or {}).get("k_molino_sopladora")) or 0)
    if not pa or not qt or not k_mw or kms <= 0:
        return None
    obj = {}
    for k in range(2, min(15, len(pa), len(qt))):
        q_t = float(qt[k])
        q_c = q_t - max(0.0, float(pa[k]) - _TECHO_PAUTE_MW) / (k_mw + kms)
        mwh = min(max(0.0, q_c) * k_mw * 24.0, _TECHO_MAZAR_MWH)
        if mwh < q_t * k_mw * 24.0 - 1.0:
            obj[k] = mwh
    if not obj:
        return P, ctx, {"memoria": list(ctx.get("memoria") or []), "aplicado": False}
    r = _fijar_mazar(ctx, mod, obj)
    if not r:
        return None
    m, d = r
    return P, ctx, {"memoria": m, "aplicado": True, "dias_con_techo": sorted(obj), "mazar": d}


_cand_3nov("luis_20261202_recesion", c_luis_recesion, "Recesión medida del pulso hacia el caudal base",
           "luis_20261202_recesion (encargo de Luis, 2 dic): después de un pico de caudal de entrada, el caudal decae exponencialmente "
           "hacia el caudal base (mediana de los 7 días previos al pico), con la razón diaria medida solo con los picos pasados del "
           "Celec diario hasta el 2 dic y CONGELADA el 3 dic (0,475: el exceso se reduce a la mitad cada día). Reemplaza la serie del titular, que supone que el agua alta "
           "sigue (GloFAS + lluvia; en noviembre el caudal predicho fue 1,45× el real a 3–7 días). Distinto de recesion_paute_piso "
           "(piso fijo de 26 m³/s y caída fija de 19 %/día, sin pico ni base medidos). Espera +3 % a 7 días (a 3 días el titular ya es pesimista).", origen=_OR_L2D)
_cand_3nov("luis_20261202_descuento", c_luis_descuento, "Fracción congelada del caudal extra pronosticado (Paute 0,43 y Coca 0,69)",
           "luis_20261202_descuento (encargo de Luis, 2 dic): del caudal EXTRA sobre el de hoy que prometen la lluvia del Paute y GloFAS "
           "del Coca se cuenta solo una fracción CONGELADA el 3 dic con datos anteriores: Paute 0,43 de la subida bruta (a 3–7 días llegó "
           "14,8 %, 20 fechas, con el freno n/(n+10) del titular; el titular aplica hoy 0,60) y Coca 0,69 = 1/1,45 de la subida del "
           "titular (1/1,45 = sesgo del caudal TOTAL del Paute en noviembre, paute_predicciones, DIARIO 29 nov, aplicado al Coca por encargo de "
           "Luis; lo medido en el Coca es ≤ 10 %). Espera +4 % a 7 días.", origen=_OR_L2D)
_cand_3nov("techo_complejo_paute", c_techo_complejo_paute, "Techo del complejo Paute (1.191 MW) y de Mazar (2.602 MWh/día)",
           "Cerebro de Mazar 3 dic (el líder espera +5 % a 14 días; aquí espera empate o pérdida a 14 días: el titular ya es optimista, "
           "sesgo +3,0 m; se mide igual por encargo del cerebro). En la corrida del 3 dic 14:00 los días 2–14 del titular llegan a 1.281 MW "
           "y 2.844 MWh (los 1.299 MW y 3.010 MWh eran de los días 14–20, que no toca): solo actúa en los días 11–14 (a 14 días 2.121,92 → "
           "2.122,17). Techos CONGELADOS el 3 dic = máximos de Celec del 12 nov al 2 dic, 1.191 MW y 2.602 MWh, de un solo día (12 nov); "
           "sin él serían 1.133 MW y 2.319 MWh. Con el Paute topado, Mazar turbina (paute − 1.191)/(kmz + kms) m³/s menos (fórmula de "
           "robot.py, reparo de Gemini) y nunca más de 2.602 MWh; lo que sobra no se reparte. Reparo del retador: sube la cota cuando el "
           "titular ya viene optimista. Días 15–30 sin techo (el turbinado del titular solo se guarda hasta el día 14).", origen=_OR_C3D)



# ───────────── Ideas de los cerebros del 4 dic (auditor 4 dic; aprobación permanente de Luis, 7 nov) ─────────────
_OR_C4D = "cerebro 2026-12-04"
_CONV_A, _CONV_B, _CONV_COTA = 2.1, 0.053, 2125.0   # líder de Mazar 4 dic: ajuste del residuo de balance_crecida (11 oct–3 dic), CONGELADO 2026-12-04


def _qturb_reciente(hoy, n=7):
    """Mediana del caudal turbinado de Mazar (m³/s) de los últimos n días YA CERRADOS (laboratorio/balance_crecida.json, Celec diario
    con la conversión del modelo). Sin datos del futuro: solo días anteriores a hoy."""
    bc = _leer(F_BALANCE_CRECIDA, {}) or {}
    fs = [f for f in (bc.get("dias") or []) if str(f.get("dia", "")) < hoy and isinstance(f.get("q_turb"), (int, float))][-n:]
    try:   # revisor 4 dic: si el Celec diario dejó de llegar, no se mide con turbinados viejos
        if not fs or (datetime.fromisoformat(hoy).date() - datetime.fromisoformat(str(fs[-1]["dia"])).date()).days > 3:
            return None
    except Exception:
        return None
    xs = [float(f["q_turb"]) for f in fs]
    return statistics.median(xs) if len(xs) >= 4 else None


def c_conversion_cota_baja(P, ctx, mod):
    """Líder de Mazar 4 dic ('conversion_cota_baja'): con la cota de la corrida bajo 2.125 m, a la entrada de cada día se le restan
    2,1 + 0,053 × turbinado de Mazar (m³/s), el faltante sistemático del balance diario de Celec con la conversión del modelo
    (balance_crecida: residuo mediano −0,11 m/día en 30 días, estable en las dos mitades). El turbinado es la mediana de los 7 días
    cerrados previos (no el de cada día proyectado; si el último tiene > 3 días, no se mide). La resta a la entrada se divide por
    1 + kms·beta/(kmz + kms) porque esa entrada también alimenta la cuenca intermedia: así el faltante sobre Mazar es el del
    registro (revisor 4 dic). En las bajadas el autoajuste (kA) escala la resta. Parámetros CONGELADOS el 2026-12-04. Si la cota
    está en 2.125 m o más, o hay un manual del Paute activo, no se mide."""
    s = ctx.get("serieMazar"); q0 = float(P.get("qMazar") or 0)
    try:
        cota = float(mod.get("_cota_obs") or ctx.get("cota"))
    except (TypeError, ValueError):
        return None
    ts = str(mod.get("_ts") or "")
    if not s or q0 <= 0 or len(ts) < 10 or cota >= _CONV_COTA:
        return None
    if str(P.get("wPaute", "auto")) != "auto":
        return None                                   # revisor 4 dic: con un manual activo el motor no usa serieMazar
    qt = _qturb_reciente(ts[:10])
    par = mod.get("_par") or {}
    k_mw = _kmz(ctx, mod)
    try:
        kms, beta = float(par["k_molino_sopladora"]), float(par["beta_cuenca_intermedia"])
    except (KeyError, TypeError, ValueError):
        return None
    if qt is None or not k_mw or kms <= 0:
        return None
    dq_mazar = _CONV_A + _CONV_B * qt
    # revisor 4 dic: en el motor la entrada también alimenta la cuenca intermedia (beta × qin); al bajarla, Mazar turbina
    # kms·beta/(kmz+kms) más por cada m³/s. Se compensa para que el faltante sobre MAZAR sea 2,1 + 0,053 × turbinado.
    dq = dq_mazar / (1.0 + kms * beta / (k_mw + kms))
    nueva = [round(max(0.0, float(x or 0) - dq / q0), 4) for x in s]
    ctx["serieMazar"] = nueva
    # descuento_m3s, faltante_mazar_m3s y qturb_ref: solo diagnóstico (modelo.js no los lee)
    return P, ctx, {"serieMazar": nueva, "descuento_m3s": round(dq, 2), "faltante_mazar_m3s": round(dq_mazar, 2), "qturb_ref": round(qt, 2)}


def c_conversion_sin_autoajuste(P, ctx, mod):
    """conversion_cota_baja + sin_autoajuste (líder 4 dic: el autoajuste puede tapar el mismo faltante). Estricta."""
    return _combinar(P, ctx, mod, c_conversion_cota_baja, c_sin_autoajuste)


_cand_3nov("conversion_cota_baja", c_conversion_cota_baja, "Faltante del balance de Mazar con la cota baja (2,1 + 0,053 × turbinado)",
           "Cerebro de Mazar 4 dic: el balance diario de Celec con la conversión del modelo deja un faltante sistemático (balance_crecida, "
           "residuo mediano −0,11 m/día en 30 días, igual con y sin crecida: es de conversión, no de crecida). Con la cota bajo 2.125 m se "
           "resta a Mazar cada día 2,1 + 0,053 × turbinado medio de Mazar de los 7 días cerrados previos (≈ 3,8 m³/s hoy; a la "
           "entrada se le quita ≈ 2,7 para compensar la cuenca intermedia; parámetros congelados el 4 dic; en las bajadas el autoajuste la escala). El líder esperaba +5 % a 7 días (el titular sobrestima la cota a 7 días, sesgo +1,7 m); "
           "aquí espera +3 % a 7 días. Reparo de Gemini: a 1–3 días el titular ya subestima (sesgo −0,36 a −0,96 m), así que puede "
           "empeorar los plazos cortos. Variante del retador (residuo −0,047 − 0,0012 × turbinado, en m/día) = misma forma.", origen=_OR_C4D)
_cand_3nov("conversion_sin_autoajuste", c_conversion_sin_autoajuste, "Faltante del balance con la cota baja + sin autoajuste",
           "Cerebro de Mazar 4 dic: conversion_cota_baja + sin_autoajuste (2 piezas, las dos ya en sombra por separado): el autoajuste "
           "puede estar tapando el mismo faltante y sumarlos lo contaría dos veces. Reparo de Gemini: el autoajuste solo actúa en las "
           "bajadas, así que mientras Mazar sube es igual a conversion_cota_baja. Espera +3 % a 7 días (el líder: +6 %).", origen=_OR_C4D)

# ───────────── Registros (solo medida, nunca tocan el número) ─────────────
F_REGION_PROY = os.path.join(DIR, "region_proyeccion.json")
F_BALANCE_CRECIDA = os.path.join(DIR, "balance_crecida.json")


def _banda_py(cota0, cotas_v, cuant, h):
    """Banda publicada a h días (misma fórmula que rango_py / modelo.js: cota0 − ratio × (cota0 − cotaV(h)), ratio del horizonte
    más cercano de rango_cuantiles). Devuelve [baja, alta] en m."""
    hs = sorted(int(x) for x in cuant)
    hh = min(hs, key=lambda x: abs(x - h))
    r0, r1 = cuant[str(hh)][0], cuant[str(hh)][1]
    c0, c1 = cota0 - r0 * (cota0 - cotas_v[h]), cota0 - r1 * (cota0 - cotas_v[h])
    return [round(min(c0, c1), 3), round(max(c0, c1), 3)]


def _registrar_region_proyeccion(ts, d_tit, mod, cota0, log=print, par=None):
    """luis_20261202 (Luis, 2 dic): dos medidas de la región de proyección, sin tocar la página.
    (a) Cambio de un día a otro de los días a 2.116 y 2.115 del titular (registro/predicciones.json: dias_critica y dias, última
        corrida de cada día): mediana y máximo de |cambio| en los últimos 7 días y en todo el registro.
    (b) Fracción de veces que la cota real (registro/mazar_cota_horas.json) a 3, 7 y 14 días cayó dentro de la banda publicada.
        Desde hoy se guarda la banda de cada corrida (con la trayectoria cotaV del titular del laboratorio y rango_cuantiles de
        esa corrida); hacia atrás, reconstrucción APROXIMADA con la trayectoria guardada (cota con piso, no cotaV) y los cuantiles
        que tocaban a esa corrida según su rasgo q_mazar (< 35 m³/s → rango_cuantiles_caudal_bajo; si no, rango_cuantiles), "aprox"."""
    reg = _leer(F_REGION_PROY, {}) or {}
    cuant = mod.get("rango_cuantiles")
    bandas = reg.get("bandas") or {}
    if cuant:
        cv = [float(x["cotaV"]) for x in d_tit]
        bandas[ts] = {"cota0": round(float(cota0), 3), "rango_base": mod.get("rango_base"),
                      **{str(h): _banda_py(float(cota0), cv, cuant, h) for h in (3, 7, 14) if h < len(cv)}}
    lim = (datetime.fromisoformat(ts) - timedelta(days=45)).isoformat()
    bandas = {k: v for k, v in bandas.items() if k >= lim}
    preds = _leer(os.path.join("registro", "predicciones.json"), []) or []
    par = par or {}
    q_por_ts = {x.get("ts"): (x.get("rasgos") or {}).get("q_mazar") for x in (_leer(F_PRED, {}) or {}).get("corridas", [])}
    def _cuant_de(t):
        qm = q_por_ts.get(t)
        if isinstance(qm, (int, float)) and qm < 35 and par.get("rango_cuantiles_caudal_bajo"):
            return par["rango_cuantiles_caudal_bajo"]
        return par.get("rango_cuantiles") or cuant
    horas = _leer(os.path.join("registro", "mazar_cota_horas.json"), {}) or {}
    # (a) días a 2.116/2.115 (última corrida de cada día)
    ult = {}
    for p in preds:
        if p.get("ts", "") <= ts and p.get("fecha"):
            ult[p["fecha"]] = p
    dias = sorted(ult)
    camb = {"2116": [], "2115": []}
    for d0, d1 in zip(dias, dias[1:]):
        for u, k in (("2116", "dias_critica"), ("2115", "dias")):
            a, b = ult[d0].get(k), ult[d1].get(k)
            gap = (datetime.fromisoformat(d1) - datetime.fromisoformat(d0)).days
            if isinstance(a, (int, float)) and isinstance(b, (int, float)) and gap == 1:
                camb[u].append((d1, round(b - (a - 1), 2)))   # se descuenta el día que pasó: una fecha fija da 0
    def _res(xs):
        v = sorted(abs(x) for _, x in xs)
        if not v:
            return None
        return {"n": len(v), "mediana": round(statistics.median(v), 2), "maximo": round(max(v), 2)}
    hoy = ts[:10]; sem = (datetime.fromisoformat(hoy) - timedelta(days=7)).date().isoformat()
    a_out = {u: {"ultimos_7_dias": _res([x for x in camb[u] if x[0] > sem]), "todo": _res(camb[u]),
                 "serie": [{"dia": d, "cambio": c} for d, c in camb[u][-30:]]} for u in camb}
    # (b) dentro de la banda
    def _real(t):
        return horas.get(t.strftime("%Y-%m-%dT%H"))
    ahora = datetime.fromisoformat(ts)
    b_out = {}
    for fuente, items in (("guardada", [(k, v) for k, v in bandas.items()]),
                          ("aprox", [(p["ts"], p) for p in preds if p.get("traj") and p.get("ts", "") <= ts])):
        res = {}
        for h in (3, 7, 14):
            dentro = tot = 0; dias_set = set()
            for k, v in items:
                try:
                    t0 = datetime.fromisoformat(k)
                except Exception:
                    continue
                obj = t0 + timedelta(days=h)
                if obj > ahora:
                    continue
                rv = _real(obj)
                if rv is None:
                    continue
                if fuente == "guardada":
                    bd = v.get(str(h))
                else:
                    cq = _cuant_de(k)
                    if not cq or len(v["traj"]) < h:
                        continue
                    cotas = [float(v["cota"])] + [float(x) for x in v["traj"]]
                    bd = _banda_py(float(v["cota"]), cotas, cq, h)
                if not bd:
                    continue
                tot += 1; dias_set.add(k[:10])
                dentro += 1 if bd[0] - 0.005 <= float(rv) <= bd[1] + 0.005 else 0
            res[str(h)] = {"casos": tot, "dias": len(dias_set), "dentro": round(dentro / tot, 3) if tot else None,
                           "estado": "midiendo" if len(dias_set) < 7 else "medido"}
        b_out[fuente] = res
    reg = {"actualizado": ts, "que_es": "luis_20261202: (a) cuánto cambian de un día a otro los días a 2.116/2.115 del titular "
                                         "(descontado el día que pasa; 0 = la fecha no se movió); (b) fracción de veces que la cota "
                                         "real a 3/7/14 días cayó dentro de la banda publicada. 'aprox' = reconstrucción con la "
                                         "trayectoria guardada y los cuantiles de cada corrida según su q_mazar (< 35 m³/s → "
                                         "rango_cuantiles_caudal_bajo; si no, rango_cuantiles). Solo medida.",
           "cambio_dias": a_out, "dentro_banda": b_out, "bandas": bandas}
    _escribir(F_REGION_PROY, reg, compacto=True)
    a7 = a_out["2115"]["ultimos_7_dias"] or {}
    log(f"Laboratorio: región de proyección: días a 2.115 cambian {a7.get('mediana')} (máx. {a7.get('maximo')}) por día (7 días); "
        f"dentro de la banda a 7 días (aprox.) {b_out['aprox']['7']['dentro']}")


def _registrar_balance_crecida(ts, par, log=print):
    """balance_crecida (cerebro de Mazar 3 dic, ajustado por Gemini y el retador): por cada día cerrado del Celec diario,
    residuo = Δcota real − Δcota del balance, con la conversión del PROPIO modelo (MWh → m³/s con kmz = 0,00981 × η × (cota − Amaluza),
    η de parametros_modelo, no 26,5) y el área de curva_mazar a la cota media del día. Junto a q/mediana de 7 días previos y MWh de
    Mazar. Solo medida: si el residuo con crecida es sistemático, la entrada del día 0 debería descontarse."""
    cel = _leer_json_lab(F_CELEC_DIA) or {}
    a, b = float(par["curva_mazar"]["a"]), float(par["curva_mazar"]["b"]); eta = float(par["eficiencia_mazar"])
    hoy = str(ts)[:10]
    ks = [d for d in sorted(cel) if d < hoy and all(isinstance((cel[d] or {}).get(x), (int, float)) for x in ("c", "q", "maz"))]
    filas = []
    for i in range(1, len(ks)):
        d0, d1 = ks[i - 1], ks[i]
        if (datetime.fromisoformat(d1) - datetime.fromisoformat(d0)).days != 1:
            continue
        x0, x1 = cel[d0], cel[d1]
        cm = (float(x0["c"]) + float(x1["c"])) / 2
        am = x1.get("am") if isinstance(x1.get("am"), (int, float)) else x0.get("am")
        if not isinstance(am, (int, float)):
            continue
        kmz = 0.00981 * eta * max(20.0, cm - float(am))
        qt = float(x1["maz"]) / 24.0 / kmz
        area = max(0.5, a + b * (cm - 2115))
        d_bal = (float(x1["q"]) - qt) * 0.0864 / area
        d_real = float(x1["c"]) - float(x0["c"])
        prev = [float(cel[k]["q"]) for k in ks[max(0, i - 7):i]]
        med7 = statistics.median(prev) if len(prev) >= 5 else None
        filas.append({"dia": d1, "dcota_real": round(d_real, 3), "dcota_balance": round(d_bal, 3), "residuo_m": round(d_real - d_bal, 3),
                      "q": round(float(x1["q"]), 2), "q_sobre_med7": round(float(x1["q"]) / med7, 2) if med7 else None,
                      "maz_mwh": round(float(x1["maz"]), 1), "q_turb": round(qt, 2), "mwh_por_m3s_dia": round(24 * kmz, 2)})
    filas = filas[-120:]
    def _res(xs):
        v = [f["residuo_m"] for f in xs]
        return {"dias": len(v), "mediana_m": round(statistics.median(v), 3), "media_m": round(sum(v) / len(v), 3)} if v else None
    ult30 = filas[-30:]
    out = {"actualizado": ts, "que_es": "Residuo del balance diario de Celec con la conversión del modelo (solo medida; cerebro 3 dic).",
           "resumen_30d": {"todos": _res(ult30), "crecida_q_ge_1_5_med7": _res([f for f in ult30 if (f["q_sobre_med7"] or 0) >= 1.5]),
                           "sin_crecida": _res([f for f in ult30 if f["q_sobre_med7"] is not None and f["q_sobre_med7"] < 1.5]),
                           "mazar_bajo_900_mwh": _res([f for f in ult30 if f["maz_mwh"] < 900])},
           "dias": filas}
    _escribir(F_BALANCE_CRECIDA, out, compacto=True)
    r = out["resumen_30d"]
    log(f"Laboratorio: balance_crecida (30 días): residuo mediano {(r['todos'] or {}).get('mediana_m')} m; con crecida "
        f"{(r['crecida_q_ge_1_5_med7'] or {}).get('mediana_m')} m")


# ───────────── Ideas de los cerebros del 6 dic (auditor 6 dic; aprobación permanente de Luis, 7 nov) ─────────────
_OR_C6D = "cerebro 2026-12-06"
_RCB_REF, _RCB_MIN, _RCB_MAX = 30.0, 0.8, 1.5   # líder de Mazar 6 dic (ref 30 m³/s, 0,8–2,0); tope 1,5 por el reparo de Gemini Neon. CONGELADO 2026-12-06


def c_respuesta_caudal_base(P, ctx, mod):
    """Líder de Mazar 6 dic ('respuesta_caudal_base'): la misma lluvia sube más el caudal con la cuenca mojada (27,0 mm el 30 nov
    dieron +28 m³/s con base 21–26; 27,4 mm el 4 dic dieron +57 con base 40–55). Días 0–2: la subida prometida por la lluvia
    (serie bruta del robot, solo donde b > 1) se escala con f = Qbase/30 recortado a [0,8; 1,5], con Qbase = media del caudal
    Celec de los 3 días cerrados previos. Reparo de Gemini Neon (duplicaba ajuste_paute hasta 2,13×): f REEMPLAZA al factor
    ajuste_paute en esos días (no se multiplican) y el tope baja de 2,0 a 1,5. Días 3+ y días sin subida: como el titular.
    Si el Celec diario tiene más de 3 días de atraso o hay un manual del Paute activo, no se mide. CONGELADO 2026-12-06."""
    bruta, s = mod.get("serieMazarBruta"), ctx.get("serieMazar")
    ts = str(mod.get("_ts") or "")
    if not bruta or not s or len(ts) < 10 or str(P.get("wPaute", "auto")) != "auto":
        return None
    hoy = ts[:10]
    cel = [(k, v) for k, v in _celec_dias(10) if k < hoy and isinstance((v or {}).get("q"), (int, float))][-3:]
    try:
        if len(cel) < 3 or (datetime.fromisoformat(hoy).date() - datetime.fromisoformat(cel[-1][0]).date()).days > 3:
            return None
    except Exception:
        return None
    qbase = sum(float(v["q"]) for _, v in cel) / 3.0
    f = max(_RCB_MIN, min(_RCB_MAX, qbase / _RCB_REF))
    serie = list(s)
    for d in range(min(3, len(serie), len(bruta))):
        b = float(bruta[d] or 0)
        if b > 1:
            serie[d] = round(1 + (b - 1) * f, 4)
    if max(abs(float(a or 0) - float(b or 0)) for a, b in zip(serie, s)) < 0.002:
        return None
    ctx["serieMazar"] = serie
    return P, ctx, {"serieMazar": serie, "qbase_3d": round(qbase, 2), "f_caudal_base": round(f, 3)}


_cand_3nov("respuesta_caudal_base", c_respuesta_caudal_base, "Lluvia × caudal base (cuenca mojada), días 1–2",
           "Cerebro de Mazar 6 dic (líder Opus): con la cuenca mojada la misma lluvia sube más el caudal. Días 0–2, la subida prometida "
           "por la lluvia se escala con f = Qbase/30 en [0,8; 1,5] (Qbase = media Celec de los 3 días cerrados previos), en vez del "
           "factor ajuste_paute (reparo de Gemini Neon: no multiplicar los dos). Elegida mirando dos casos (30 nov: f 0,79; 4 dic: 1,63): "
           "sesgo de selección declarado. Revisor independiente: el modelo del robot (serie_caudal_paute) ya es log-lineal en el caudal "
           "previo, así que la subida en m³/s ya crece con la base (30 nov ×2,1–2,4; 4 dic ×2,0–2,5: misma subida relativa); escalar "
           "por Qbase puede contar dos veces la base. Solo actúa en los días 1–2 (el día 0 vale 1). Prueba barata: espera 0 % a 1 día "
           "(puede perder). CONGELADO 2026-12-06.", origen=_OR_C6D)


F_LLUVIA_CORRIDA = os.path.join(DIR, "lluvia_hasta_corrida.json")


def _registrar_lluvia_hasta_corrida(ts, log=print):
    """Cerebro de Mazar 6 dic ('lluvia_12h_cuenca') + investigador 6 dic ('registro_lluvia_hasta_corrida'). Solo registro: en cada
    corrida guarda la lluvia horaria de las 6 y 12 h YA CERRADAS antes de la hora de la corrida en los 2 puntos del Paute del robot
    (Open-Meteo, past_days=1: es modelo/análisis, no medición; queda congelada a la hora de la corrida). No toca trayectorias.
    Para cruzarla después con el error a 1 día (laboratorio/predicciones.json). Una sola consulta con 10 s de espera."""
    import urllib.request
    url = ("https://api.open-meteo.com/v1/forecast?latitude=-2.75,-2.55&longitude=-78.85,-78.60&hourly=precipitation"
           "&past_days=1&forecast_days=1&timezone=America%2FGuayaquil")
    j = json.loads(urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "DataLab Ec"}), timeout=10).read())
    j = j if isinstance(j, list) else [j]
    t0 = datetime.fromisoformat(str(ts)[:16]).replace(minute=0, tzinfo=None)
    pts = []
    for loc in j:
        h = loc.get("hourly") or {}
        # en Open-Meteo, la lluvia de la hora T es la de (T − 1 h, T]: cerrada si T ≤ hora de la corrida
        xs = [v for t, v in zip(h.get("time") or [], h.get("precipitation") or []) if datetime.fromisoformat(t) <= t0]
        if len(xs) >= 12:   # revisor: alineado por hora; los None no corren la ventana (cuentan 0 y se anotan)
            pts.append({"l6": round(sum(float(v or 0) for v in xs[-6:]), 2), "l12": round(sum(float(v or 0) for v in xs[-12:]), 2),
                        "horas_sin_dato": sum(1 for v in xs[-12:] if v is None)})
    if not pts:
        return
    R = _leer(F_LLUVIA_CORRIDA, {}) or {}
    filas = [f for f in (R.get("filas") or []) if f.get("ts") != ts]
    filas.append({"ts": ts, "lluvia_6h_mm": round(sum(p["l6"] for p in pts) / len(pts), 2),
                  "lluvia_12h_mm": round(sum(p["l12"] for p in pts) / len(pts), 2), "n_puntos": len(pts), "puntos": pts,
                  "consulta": datetime.now().isoformat(timespec="minutes")})
    out = {"que_es": ("Lluvia de las 6 y 12 h ya cerradas antes de cada corrida en la cuenca alta del Paute (media de 2 puntos, "
                      "Open-Meteo past_days=1, modelo por defecto best_match, no el ecmwf_ifs025 de la serie del robot; modelo, no medición; "
                      "ts = hora de la cota de Celec, consulta = hora real). Solo registro (cerebro e investigador 6 dic): se cruza después "
                      "con el error a 1 día. Sin ajuste hasta tener eventos."),
           "actualizado": ts, "filas": sorted(filas, key=lambda f: f["ts"])[-1500:]}
    _escribir(F_LLUVIA_CORRIDA, out, compacto=True)


# ───────────── Propuestas de Gemini del 5 dic (auditor 6 dic; revisor Claude independiente: 2 APROBADOS CON CAMBIOS, 1 RECHAZADO) ─────────────
def c_patron_original(P, ctx, mod):
    """Gemini 5 dic: patrón semanal entero sobre el titular actual. OJO: el ×2 deshace el ×0,5 de dia_semana_suave_coca_real
    (promovido); solo es correcto mientras ese id siga en titular.json antes que este (si se quita, el patrón quedaría al doble)."""
    dd = ctx.get("deltaDia")
    if not dd:
        return None
    v = [round(float(x) * 2.0, 1) for x in dd]
    ctx["deltaDia"] = v
    return P, ctx, {"deltaDia": v}


CANDIDATOS["patron_original"] = {"f": c_patron_original, "promocion": "auto", "origen": "Gemini 2026-12-05", "nombre": "Patrón semanal original (sin suavizar)",
    "hipotesis": "Gemini 5 dic: sobre el titular actual (Coca real + patrón a la mitad), el patrón semanal entero (×2, ±0,1 MW del "
                 "original) corrige los errores a 2–3 días. Revisor: es lo que calculaba coca_rio_real antes del 4 dic (hoy coca_rio_real "
                 "= titular); las cifras de Gemini (0,86 vs 1,33 m a 3 días) mezclan titulares, no son pareadas. coca_rio_real iba "
                 "−1,1 % pareado a 1 día: espera 0 % a 1 día y +3 % a 3 días (probable solo medida)."}


def c_sin_mem_patron_orig(P, ctx, mod):
    return _combinar(P, ctx, mod, c_sin_memoria, c_patron_original)


CANDIDATOS["sin_mem_patron_orig"] = {"f": c_sin_mem_patron_orig, "promocion": "luis", "origen": "Gemini 2026-12-05", "nombre": "Sin memoria + patrón semanal original",
    "hipotesis": "Gemini 5 dic: sin memoria de 48 h + patrón semanal entero sobre el titular (armado con _combinar de c_sin_memoria y "
                 "c_patron_original, revisor). Es lo que calculaba sin_mem_coca_real antes del 4 dic (hoy = sin_memoria). Revisor: "
                 "sin_memoria va −0,2 % pareado a 1 día y sin_mem_coca_real −9,4 % (46 casos): espera −3 % a 1 día; se mide 3–14 días."}


# ───────────── Auditor 7 dic: lote de Gemini del 6 dic (revisor Claude independiente: 2 RECHAZADOS por duplicados exactos,
# 1 APROBADO CON CAMBIOS), cerebros del 7 dic (aprobación permanente de Luis, 7 nov) ─────────────
def _paute_desc_desde_dia3(P, ctx, mod):
    """Pieza: la parte del Paute de luis_20261202_descuento (0,43 congelado el 3 dic) solo desde el día 3; Coca igual al titular.
    Conserva la cola de la serie si la bruta es más corta (revisor 7 dic)."""
    sb = mod.get("serieMazarBruta"); s = ctx.get("serieMazar")
    if not sb or not s:
        return None
    nueva = [round(1 + _DESC_PAUTE_BRUTA * (float(b) - 1), 4) if (d >= 3 and b is not None and float(b) > 1) else float(x)
             for d, (x, b) in enumerate(zip(s, sb))] + [float(x) for x in s[len(sb):]]
    ctx["serieMazar"] = nueva
    return P, ctx, {"serieMazar": nueva, "fraccion_paute_bruta": _DESC_PAUTE_BRUTA, "desde_dia": 3}


def c_memoria_mitad_paute_descuento_largo(P, ctx, mod):
    return _combinar(P, ctx, mod, c_memoria_mitad, _paute_desc_desde_dia3)


CANDIDATOS["memoria_mitad_paute_descuento_largo"] = {"f": c_memoria_mitad_paute_descuento_largo, "promocion": "luis", "origen": "Gemini 2026-12-06",
    "nombre": "Memoria a la mitad + descuento del Paute desde el día 3",
    "hipotesis": "Gemini 6 dic, armado por el auditor con piezas (_combinar de c_memoria_mitad y la parte del Paute de "
                 "luis_20261202_descuento, 0,43 congelado el 3 dic, solo desde el día 3). Revisor: con demanda_real_mem en el titular la "
                 "memoria ya llega a la mitad, así que aquí queda al 25 % de la cruda; las cifras de Gemini (+1,20 m a 7 días) no cuadran "
                 "con el marcador (+0,55 m) y de 1 a 5 días el titular es pesimista, así que el descuento puede empeorar 3–7 días. "
                 "Espera +3 % a 1 día (memoria_mitad va +8 % con otro titular) y empate o pérdida a 3–7 días."}


def c_otras_tope_105(P, ctx, mod):
    """Retador del cerebro de Mazar 7 dic ('desacoplar otras_mw_aprox del caudal del Coca, rf_otras con techo 1,05'): la parte de
    las 'otras' centrales que sigue al río Coca no sube más de 5 % aunque GloFAS prometa más agua (el 7 dic el titular infló las
    'otras' en +246 MW en los días 2–5 cuando el Coca pasaba de 156 a 187 m³/s). Bajadas iguales al titular. Clave solo de
    laboratorio en simular_py (otrasTopeRf); el titular no la usa."""
    if ctx.get("otrasTopeRf") is not None:
        return None
    if not (ctx.get("otrasRios") or {}).get("serie"):   # revisor 7 dic: sin la serie de los cuatro ríos el techo tocaría todas las 'otras'
        return None
    ctx["otrasTopeRf"] = 1.05
    return P, ctx, {"otras_tope_rf": 1.05}


CANDIDATOS["otras_tope_105"] = {"f": c_otras_tope_105, "promocion": "luis", "origen": "cerebro 2026-12-07",
    "nombre": "Otras hidroeléctricas: subida con el Coca topada en 5 %",
    "hipotesis": "Retador del cerebro de Mazar 7 dic: si el pronóstico del Coca sube, las 'otras' centrales sin serie propia suben a lo "
                 "sumo 5 % (rf_otras ≤ 1,05; el titular deja hasta 1,35), así Paute y Mazar no se descargan de más en los días 2–7. "
                 "Hoy actúa en los días con Coca > 1,05 × el de hoy. Espera +2 % a 3 y 7 días y empate a 1 día (prudente)."}


# Cerebro de Mazar 7 dic ('marcador_por_regimen', ficha 13: los errores grandes llegan con el cambio de caudal): mejora pareada de
# cada candidato frente al titular separada en verificaciones con |caudal de entrada Celec en la fecha objetivo − el de la corrida|
# > 10 m³/s ("cambio") o ≤ 10 ("estable"). Caudal = rasgo q_mazar de las corridas (el que usó el robot). Solo registro: el
# veredicto sigue siendo el de siempre. CONGELADO 2026-12-07.
F_POR_REGIMEN = os.path.join(DIR, "marcador_por_regimen.json")
_REGIMEN_DQ = 10.0


def _registrar_por_regimen(reg, conf, ts, log=print):
    real = _reales(reg)
    q = {x["ts"]: (x.get("rasgos") or {}).get("q_mazar") for x in reg["corridas"]}
    t_ahora = datetime.fromisoformat(ts)
    pares = {}   # pares[modelo][h][regimen] = [(|e modelo|, |e titular|, día)]
    for x in reg["corridas"]:
        t0 = datetime.fromisoformat(x["ts"]); q0 = q.get(x["ts"])
        if "titular" not in x["tray"] or not isinstance(q0, (int, float)):
            continue
        for i, h in enumerate(HORIZ):
            if h not in (1, 3, 7, 14):
                continue
            obj = (t0 + timedelta(days=h)).isoformat(timespec="minutes")
            q1 = q.get(obj)
            lim = t_ahora - timedelta(days=conf.get("ventana_largo_dias", 14) if h >= 7 else conf["ventana_dias"])
            if obj not in real or not isinstance(q1, (int, float)) or datetime.fromisoformat(obj) < lim:
                continue
            rg = "cambio" if abs(q1 - q0) > _REGIMEN_DQ else "estable"
            et = abs(x["tray"]["titular"][i] - real[obj])
            for m, tr in x["tray"].items():
                if m == "titular":
                    continue
                pares.setdefault(m, {}).setdefault(h, {}).setdefault(rg, []).append((abs(tr[i] - real[obj]), et, obj[:10]))
    out = {}
    for m, porh in pares.items():
        o = {}
        for h, porr in sorted(porh.items()):
            for rg, v in porr.items():
                st_ = sum(b for _, b, _ in v)
                o.setdefault(str(h), {})[rg] = {"casos": len(v), "dias": len({d for _, _, d in v}),
                                               "mejora": round(1 - sum(a for a, _, _ in v) / st_, 3) if st_ > 0 else None}
        out[m] = o
    _escribir(F_POR_REGIMEN, {"actualizado": ts, "umbral_m3s": _REGIMEN_DQ, "congelado": "2026-12-07",
                              "nota": "Cerebro de Mazar 7 dic: mejora pareada frente al titular (1 − Σ|e cand| / Σ|e tit|) separada en "
                                      "'cambio' (|Δ caudal Celec entre la corrida y la fecha objetivo| > 10 m³/s) y 'estable'. Solo registro.",
                              "modelos": out}, compacto=True)



# ───────────── Auditor 8 dic: cerebros del 8 dic (aprobación permanente de Luis, 7 nov) y comité del 7 dic (paso 4b) ─────────────
_OR_C8D = "cerebro 2026-12-08"
F_GENERACION = os.path.join("registro", "generacion.json")


def _horas_mazar(ts):
    """[(hora local, m³/s)] de registro/generacion.json (mazar_horas.serie, caudal horario de entrada de Celec) con hora ≤ la
    de la corrida: solo datos ya conocidos al correr."""
    s = (((_leer_json_lab(F_GENERACION) or {}).get("mazar_horas") or {}).get("serie")) or []
    t = _ts_dt(ts)
    out = []
    for x in s:
        try:
            h = datetime.strptime(str(x[0])[:13], "%Y-%m-%dT%H"); q = float(x[1])
        except Exception:
            continue
        if h <= t and q >= 0:
            out.append((h, q))
    return sorted(out)


def _es_finde_o_feriado(ctx, k):
    return (ctx.get("diaSemana0", 1) + k) % 7 in (0, 6) or _es_feriado_futuro(ctx, k)


def c_crecida_horaria(P, ctx, mod):
    """leccion_20261207_2 (comité 7 dic, mazar_tendencia): en las crecidas rápidas (4→5 dic: 58 → 115 m³/s) la memoria y el
    Celec diario de las 08:00 congelaron la subida y el titular quedó corto 1,1–1,5 m. Aquí, si la media de las 6 últimas horas
    del caudal horario de Celec (≤ hora de la corrida) supera en ≥ 20 m³/s y en ≥ 25 % al caudal del titular de los días 0 y 1
    (sin memoria + memoria), ese día se lleva a medio camino hacia la media horaria. Solo sube (la madrugada exagera ~30 m³/s
    en régimen húmedo: por eso media de 6 h y medio camino). Si no hay crecida = titular."""
    sin_cambio = (P, ctx, {"memoria": list(ctx.get("memoria") or []), "aplicado": False})
    ts = mod.get("_ts"); qin = mod.get("_tit_qin")
    if not ts or not qin:
        return None
    hs = _horas_mazar(ts)
    t = _ts_dt(ts)
    ult = [q for h, q in hs if (t - h).total_seconds() <= 6 * 3600]
    if len(ult) < 4:
        return sin_cambio
    q6 = sum(ult) / len(ult)
    mem = list(ctx.get("memoria") or [])
    corr = [0.0] * 60; usados = {}
    for k in (0, 1):
        if k >= len(qin):
            continue
        q_mod = float(qin[k]) + (float(mem[k]) if k < len(mem) and isinstance(mem[k], (int, float)) else 0.0)
        if q6 - q_mod >= 20.0 and q6 >= 1.25 * max(q_mod, 1.0):
            corr[k] = (q6 - q_mod) / 2.0; usados[str(k)] = round(q_mod, 1)
    if not usados:
        return (P, ctx, {"memoria": mem, "aplicado": False, "q6h_m3s": round(q6, 1)})
    m = _sumar_memoria(ctx, corr)
    return P, ctx, {"memoria": m, "aplicado": True, "q6h_m3s": round(q6, 1), "q_titular_m3s": usados}


def c_finde_mazar_minimo_caudal_alto(P, ctx, mod):
    """comite_20261207_1 (idea del comité 7 dic, mazar_noche_cortes): en sábados, domingos y feriados de los días 0–7, Mazar
    turbina el mínimo (0 MWh) SOLO si el caudal de entrada al Paute supera 50 m³/s (media de las últimas 24 h del caudal
    horario de Celec, ≤ hora de la corrida; si faltan, el último Celec diario) y Amaluza está sobre 1.971 m (cota de la corrida).
    Umbrales de prueba del comité, CONGELADOS el 2026-12-08. Con Amaluza en el piso (29 nov: 1.969,85 m, Mazar 1.341 MWh) o
    caudal bajo = titular. Vía memoria con _fijar_mazar (conversión del titular)."""
    ts = mod.get("_ts")
    if not ts:
        return None
    hs = _horas_mazar(ts); t = _ts_dt(ts)
    u24 = [q for h, q in hs if (t - h).total_seconds() <= 24 * 3600]
    if len(u24) >= 12:
        q = sum(u24) / len(u24); fuente = "horario_24h"
    else:
        cel = _leer_json_lab(F_CELEC_DIA) or {}
        hoy = t.date().isoformat()
        prev = [d for d in sorted(cel) if d < hoy and isinstance((cel[d] or {}).get("q"), (int, float))]
        if not prev:
            return None
        q = float(cel[prev[-1]]["q"]); fuente = "celec_" + prev[-1]
    am = ctx.get("amaluzaCota")
    if not isinstance(am, (int, float)):
        return None
    info = {"q_entrada_m3s": round(q, 1), "fuente_q": fuente, "amaluza_m": round(float(am), 2), "umbral_q": 50.0, "umbral_amaluza": 1971.0}
    dias = [k for k in range(8) if _es_finde_o_feriado(ctx, k)]
    if q <= 50.0 or float(am) <= 1971.0 or not dias:
        return P, ctx, dict(info, memoria=list(ctx.get("memoria") or []), dias_objetivo=[])
    r = _fijar_mazar(ctx, mod, {k: 0.0 for k in dias})
    if not r:
        return None
    m, det = r
    return P, ctx, dict(info, memoria=m, dias_objetivo=det)


def c_mazar_rearranque_por_subida(P, ctx, mod):
    """Investigador (Fable) 8 dic ('mazar_rearranque_por_subida'): si Mazar estuvo en 0 MWh (Celec) los dos últimos días
    cerrados y la cota de cierre subió ≥ 1,5 m/día en ambos, el primer día laborable de los días 0–3 Mazar turbina la mediana
    de los últimos 5 laborables con Mazar > 0 (Celec, sin feriados ni cortes, hasta 30 días atrás). Se dispara por la cota, no
    por el calendario. Si no se cumple = titular."""
    ts = mod.get("_ts")
    if not ts:
        return None
    hoy = _ts_dt(ts).date().isoformat()
    cel = _leer_json_lab(F_CELEC_DIA) or {}
    dias = [d for d in sorted(cel) if d < hoy]
    if len(dias) < 3:
        return None
    d2, d1, d0 = dias[-3], dias[-2], dias[-1]
    x2, x1, x0 = cel[d2] or {}, cel[d1] or {}, cel[d0] or {}
    try:
        apagado = float(x1["maz"]) <= 0.0 and float(x0["maz"]) <= 0.0
        sube = (float(x1["c"]) - float(x2["c"]) >= 1.5) and (float(x0["c"]) - float(x1["c"]) >= 1.5)
    except Exception:
        return None
    info = {"dias_cerrados": [d1, d0], "apagado": apagado, "sube_1_5": sube}
    sin_cambio = (P, ctx, dict(info, memoria=list(ctx.get("memoria") or []), dias_objetivo=[]))
    if not (apagado and sube):
        return sin_cambio
    manual = (_leer_json_lab("datos.json") or {}).get("manual") or {}
    lab = [(d, x) for d, x in _laborales_previos(hoy, manual, 30, atras=30) if float(x["maz"]) > 0][:5]
    if len(lab) < 3:
        return sin_cambio
    mwh = statistics.median(float(x["maz"]) for _, x in lab)
    k = next((k for k in range(4) if not _es_finde_o_feriado(ctx, k)), None)
    if k is None:
        return sin_cambio
    r = _fijar_mazar(ctx, mod, {k: mwh})
    if not r:
        return None
    m, det = r
    return P, ctx, dict(info, memoria=m, mediana_mwh=round(mwh, 1), laborables=[d for d, _ in lab], dias_objetivo=det)


def c_mazar_piso_laborable(P, ctx, mod):
    """Líder de Mazar 8 dic ('mazar_piso_laborable_450'), ajustada por el reparo del retador (el 450 salía del 3 dic, con la
    cota bajo 2.117,5 m: fuera de su propia condición) y de Gemini Neon: el piso ya no es un número fijo sino el MÍNIMO Celec de
    Mazar de los laborables con cota de cierre ≥ 2.117,5 m y Mazar > 0 (últimos 14 días; exige ≥ 3 días, si no = titular).
    Días 1–7 laborables con la cota de la corrida ≥ 2.117,5 m: Mazar = máx(titular, piso). Solo sube el turbinado; vía memoria."""
    ts = mod.get("_ts"); qt = mod.get("_tit_qt15_media"); k_mw = _kmz(ctx, mod)
    if not ts or not qt or not k_mw:
        return None
    hoy = _ts_dt(ts).date().isoformat()
    manual = (_leer_json_lab("datos.json") or {}).get("manual") or {}
    lab = [(d, x) for d, x in _laborales_previos(hoy, manual, 14, atras=14)
           if float(x["maz"]) > 0 and isinstance(x.get("c"), (int, float)) and float(x["c"]) >= 2117.5]
    info = {"laborables_ref": [d for d, _ in lab]}
    if len(lab) < 3 or float(ctx.get("cota") or 0) < 2117.5:
        return P, ctx, dict(info, memoria=list(ctx.get("memoria") or []), dias_objetivo=[])
    piso = min(float(x["maz"]) for _, x in lab)
    obj = {}
    for k in range(1, 8):
        if k >= len(qt) or _es_finde_o_feriado(ctx, k):
            continue
        if float(qt[k]) * k_mw * 24.0 < piso:
            obj[k] = piso
    if not obj:
        return P, ctx, dict(info, piso_mwh=round(piso, 1), memoria=list(ctx.get("memoria") or []), dias_objetivo=[])
    r = _fijar_mazar(ctx, mod, obj)
    if not r:
        return None
    m, det = r
    return P, ctx, dict(info, piso_mwh=round(piso, 1), memoria=m, dias_objetivo=det)


_cand_3nov("crecida_horaria", c_crecida_horaria, "Crecida rápida: días 0–1 a medio camino del caudal horario de 6 h",
           "leccion_20261207_2 (comité 7 dic, mazar_tendencia): en la crecida del 4→5 dic (58 → 115 m³/s) la memoria y el Celec de "
           "las 08:00 congelaron la subida en +0,80 m y el titular quedó corto 1,1–1,5 m. Si la media horaria de 6 h supera al "
           "titular en ≥ 20 m³/s y ≥ 25 %, días 0–1 a medio camino. Solo sube. Hoy (8 dic 14 h) el horario va en ~200 m³/s. "
           "Espera +3 % a 1 día(s) (prudente: actúa pocos días; la madrugada exagera ~30 m³/s).", origen="comité 2026-12-07 (leccion_20261207_2)")
_cand_3nov("finde_mazar_minimo_caudal_alto", c_finde_mazar_minimo_caudal_alto, "Fin de semana y feriado: Mazar al mínimo si el río viene alto y Amaluza tiene agua",
           "comite_20261207_1 (idea del comité 7 dic): el sábado 5 dic (caudal 114,8 m³/s, Amaluza 1.972,3 → 1.974,0 m) Mazar hizo "
           "0 MWh y el titular suponía ~461 MW en Paute (~0,3 m). A diferencia de mazar_domingo_parado, feriado_como_domingo y "
           "puente_sabado_domingo (calendario fijo, retirados o perdiendo), exige caudal > 50 m³/s (24 h horario) y Amaluza > 1.971 m; "
           "el 29 nov (Amaluza 1.969,85, 1.341 MWh) no se dispara. Espera +4 % a 1 día(s) según el comité; el auditor espera "
           "menos (+2 %): solo actúa en fines de semana.", origen="comité 2026-12-07 (comite_20261207_1)")
_cand_3nov("mazar_rearranque_por_subida", c_mazar_rearranque_por_subida, "Rearranque de Mazar tras dos días apagado con la cota subiendo",
           "Investigador (Fable) 8 dic: el lunes 7 dic Mazar volvió a 606,5 MWh tras 0 el 5 y 6 dic (cota +2,3 y +2,1 m/día) y el "
           "titular suponía ~153 MWh (≈ 0,25–0,30 m del error de +0,54 m). Si los dos últimos días cerrados Mazar = 0 y la cota "
           "subió ≥ 1,5 m/día, el primer laborable de los días 0–3 = mediana de los 5 últimos laborables con Mazar > 0. Espera +2 % "
           "a 1 día(s) (actúa pocas veces).", origen=_OR_C8D + " (investigador)")
_cand_3nov("mazar_piso_laborable", c_mazar_piso_laborable, "Piso de Mazar en laborables con la cota sobre 2.117,5 m (mínimo medido)",
           "Líder de Mazar 8 dic ('mazar_piso_laborable_450'), ajustada por el reparo del retador y de Gemini Neon: el titular pone "
           "Mazar en 0 MWh de miércoles a viernes y los laborables desde el 1 dic dieron 448–885 MWh. Piso = mínimo Celec de los "
           "laborables con cierre ≥ 2.117,5 m y Mazar > 0 (≥ 3 días en 14; hoy solo 2: no actúa hasta tener 3), sin número fijo. "
           "No duplica mazar_cerca_critica (bajo 2.117,5) ni piso_complejo_paute (Paute < 367 MW). Espera +3 % a 1 día(s) y +5 % a 3.", origen=_OR_C8D)


# Cerebro de Mazar 8 dic (registro 'ciclo_noche_dia'): cuánto exagera la madrugada el caudal del día. Por cada día cerrado del
# Celec: media 00–05 h del caudal horario (mazar_horas) − caudal diario de Celec, con el MW de Mazar de madrugada (Cenace,
# laboratorio/noche_mazar.json) para separar las noches con Mazar apagado. Solo registro (la lluvia se cruza después con
# lluvia_hasta_corrida.json).
F_CICLO_NOCHE = os.path.join(DIR, "ciclo_noche_dia.json")


def _registrar_ciclo_noche_dia(ts, log=print):
    hs = _horas_mazar(ts)
    if not hs:
        return
    cel = _leer_json_lab(F_CELEC_DIA) or {}
    noche = _leer(_F_NOCHE, {}) or {}
    reg = _leer(F_CICLO_NOCHE, {}) or {}
    filas = reg.get("dias") or {}
    for d in sorted(cel)[-4:]:
        x = cel[d] or {}
        if d in filas or not isinstance(x.get("q"), (int, float)):
            continue
        qs = [q for h, q in hs if h.date().isoformat() == d and 0 <= h.hour <= 5]
        if len(qs) < 5:
            continue
        qn = sum(qs) / len(qs)
        mn = (noche.get(d) or {}).get("mazar_mw")
        filas[d] = {"q_noche_00_05": round(qn, 1), "q_celec_dia": float(x["q"]), "exceso_m3s": round(qn - float(x["q"]), 1),
                    "mazar_noche_mw": mn, "mazar_apagado": (mn is not None and float(mn) <= 5.0), "mazar_mwh_celec": x.get("maz")}
    reg = {"que_es": "Cerebro de Mazar 8 dic: media 00–05 h del caudal horario de Celec menos el caudal diario de Celec (m³/s) por "
                     "día cerrado; mazar_apagado = Cenace ≤ 5 MW de madrugada. Mide cuánto exageran la noche entrada_noche_mazar0 y "
                     "mazar_noche_dia0 según el régimen. Solo registro.", "actualizado": ts,
           "dias": dict(sorted(filas.items())[-90:])}
    _escribir(F_CICLO_NOCHE, reg, compacto=True)


# ───────────── Auditor 8 dic: lotes de Gemini del 7 y 8 dic (revisor Claude independiente: 5 APROBADOS CON CAMBIOS, armados con
# piezas existentes y con las cifras corregidas contra el marcador del 8 dic 14:00; RECHAZADO sin_mem_recesion_rapida) ─────────
def c_sin_mem_paute_obs(P, ctx, mod):
    return _combinar(P, ctx, mod, c_sin_memoria, c_paute_ajuste_completo)


def c_mem_25_patron_orig(P, ctx, mod):
    return _combinar(P, ctx, mod, c_memoria_mitad, c_patron_original)


def c_sin_mem_paute_descuento_largo(P, ctx, mod):
    return _combinar(P, ctx, mod, c_sin_memoria, _paute_desc_desde_dia3)


def c_patron_orig_otras_tope_105(P, ctx, mod):
    return _combinar(P, ctx, mod, c_patron_original, c_otras_tope_105)


CANDIDATOS["sin_mem_paute_obs"] = {"f": c_sin_mem_paute_obs, "promocion": "luis", "origen": "Gemini 2026-12-07",
    "nombre": "Sin memoria + Paute con el ajuste observado entero",
    "hipotesis": "Gemini 7 dic, armado por el auditor (sin_memoria + paute_ajuste_completo). Revisor: hoy el observado del Paute (1,35) es "
                 "MAYOR que el factor del titular (1,13): en las subidas mete más agua y puede empeorar el optimismo a 14 días (sesgo "
                 "+4,5 m). sin_memoria va +0,4 % pareado a 1 día (mediana 0,339 frente a 0,454 m). Espera +0 % a 1 día; se mide a 3–14."}
CANDIDATOS["mem_25_patron_orig"] = {"f": c_mem_25_patron_orig, "promocion": "luis", "origen": "Gemini 2026-12-07",
    "nombre": "Memoria al 25 % + patrón semanal entero",
    "hipotesis": "Gemini 7 dic, armado por el auditor (memoria_mitad + patron_original; con demanda_real_mem en el titular la memoria "
                 "queda al 25 % de la cruda). El ×2 del patrón solo vale mientras dia_semana_suave_coca_real siga en titular.json. "
                 "memoria_mitad va +5,4 % a 1 día; espera +2 % a 1 día."}
CANDIDATOS["paute_descuento_largo"] = {"f": _paute_desc_desde_dia3, "promocion": "luis", "origen": "Gemini 2026-12-08",
    "nombre": "Descuento del Paute (0,43) desde el día 3 (pieza sola)",
    "hipotesis": "Gemini 8 dic (pieza de memoria_mitad_paute_descuento_largo, para separar efectos). Promoción 'luis' (revisor: cambia el "
                 "ajuste aprendido, hoy 1,13, por una constante congelada). Días 0–2 iguales al titular: a 1 día = 0 %, solo medición; "
                 "el titular es pesimista a 3–5 días (−1,78 y −2,64 m) y optimista a 10–14 (+2,16 y +4,50 m): puede empeorar 3–5. "
                 "Espera +2 % a 14 días."}
CANDIDATOS["sin_mem_paute_descuento_largo"] = {"f": c_sin_mem_paute_descuento_largo, "promocion": "luis", "origen": "Gemini 2026-12-08",
    "nombre": "Sin memoria + descuento del Paute desde el día 3",
    "hipotesis": "Gemini 8 dic, armado por el auditor (sin_memoria + _paute_desc_desde_dia3). A 1 día = sin_memoria (+0,4 % pareado). "
                 "Espera +0 % a 1 día y +2 % a 14 días."}
CANDIDATOS["patron_orig_otras_tope_105"] = {"f": c_patron_orig_otras_tope_105, "promocion": "luis", "origen": "Gemini 2026-12-08",
    "nombre": "Patrón semanal entero + otras centrales topadas en 5 %",
    "hipotesis": "Gemini 8 dic, armado por el auditor (patron_original + otras_tope_105, con su guardia de otrasRios). Revisor: con el tope "
                 "las 'otras' generan menos, Paute cubre más y Mazar baja más: corrige el optimismo a 10–14 días y puede empeorar 1–5 "
                 "(titular pesimista). Combinación prematura (piezas con ≤ 2 días). Espera +1 % a 14 días."}


# ───────────── Auditor 9 dic: cerebro de Mazar 9 dic (aprobación permanente de Luis, 7 nov; revisor Claude independiente) ─────────────
_OR_C9D = "cerebro 2026-12-09"
F_PAUTE_PRON = os.path.join("registro", "paute_pronostico.json")   # lo escribe robot.py (pronostico()) antes del laboratorio
_RHL_LLUVIA, _RHL_Q3, _RHL_CAIDA = 30.0, 80.0, 0.90                 # CONGELADO 2026-12-09 (líder de Mazar 9 dic)


def c_recesion_humeda_lluvia(P, ctx, mod):
    """Líder de Mazar 9 dic ('recesion_humeda_lluvia'): días 1–7, entrada = máx(titular, entrada del día 0 × 0,90^d) si la lluvia
    pronosticada del Paute de los días 1–3 (Open-Meteo, media de los 2 puntos de la cuenca que usa el robot, pronóstico de ESTA
    corrida) suma ≥ 30 mm y la media Celec de los 3 últimos días cerrados es ≥ 80 m³/s. Solo sube; vía serieMazar (la memoria
    queda igual). Del día 8 en adelante = titular. Si no se cumple = titular. Umbrales CONGELADOS el 2026-12-09."""
    ts = mod.get("_ts"); s = ctx.get("serieMazar")
    if not ts or not s or len(s) < 2:
        return None
    hoy = _ts_dt(ts).date()
    pr = _leer_json_lab(F_PAUTE_PRON) or {}
    if str(pr.get("generado") or "")[:10] != hoy.isoformat():   # pronóstico viejo: no se usa
        return None
    por = dict(zip(pr.get("dias") or [], pr.get("lluvia_mm") or []))
    ll = [por.get((hoy + timedelta(days=k)).isoformat()) for k in (1, 2, 3)]
    if not all(isinstance(x, (int, float)) for x in ll):
        return None
    cel = _leer_json_lab(F_CELEC_DIA) or {}
    prev = [d for d in sorted(cel) if d < hoy.isoformat() and isinstance((cel[d] or {}).get("q"), (int, float))][-3:]
    if len(prev) < 3:
        return None
    q3 = sum(float(cel[d]["q"]) for d in prev) / 3.0
    info = {"lluvia_1_3_mm": round(sum(ll), 1), "q_celec_3d_m3s": round(q3, 1), "dias_celec": prev,
            "umbral_lluvia": _RHL_LLUVIA, "umbral_q": _RHL_Q3, "caida": _RHL_CAIDA}
    if sum(ll) < _RHL_LLUVIA or q3 < _RHL_Q3 or P.get("wPaute") != "auto":   # revisor 9 dic: con wPaute a mano la serie no actúa
        return P, ctx, dict(info, aplicado=False)
    s0 = float(s[0] or 0)
    nueva = [float(x or 0) for x in s]
    for d in range(1, min(8, len(nueva))):
        nueva[d] = round(max(nueva[d], s0 * _RHL_CAIDA ** d), 4)
    if max(abs(a - float(b or 0)) for a, b in zip(nueva, s)) < 1e-4:
        return P, ctx, dict(info, aplicado=False)
    ctx["serieMazar"] = nueva
    return P, ctx, dict(info, aplicado=True, serieMazar=nueva)


_CTM_DIAS, _CTM_HORAS = 3, 20.0     # CONGELADO 2026-12-09


def c_coca_tope_medido(P, ctx, mod):
    """Retador de Mazar 9 dic (corrección): el titular supone Coca Codo en ~1.090–1.105 MW de media y el máximo diario real ronda
    1.000 MW (cada madrugada cae a 690–800); los MW de más se le restan al Paute. Aquí Coca Codo de cada día se topa en el MAYOR
    promedio diario medido por el Cenace (MWh/horas, serie_cenace.json, días cerrados con ≥ 20 h) de los 3 últimos días cerrados.
    Solo baja a Coca Codo (vía ccsFactor, que el titular ya usa para el paro); el resto = titular."""
    ts = mod.get("_ts"); qc0 = P.get("qCoca"); sc = ctx.get("serieCoca")
    if not ts or not qc0 or not sc:
        return None
    hoy = _ts_dt(ts).date().isoformat()
    pl = (_leer_json_lab("serie_cenace.json") or {}).get("plantas") or {}
    med = [(d, float(x["Coca Codo"]) / float(x["horas"])) for d, x in sorted(pl.items())
           if d < hoy and isinstance((x or {}).get("Coca Codo"), (int, float)) and float((x or {}).get("horas") or 0) >= _CTM_HORAS]
    med = med[-_CTM_DIAS:]
    if len(med) < _CTM_DIAS:
        return None
    tope = max(m for _, m in med)
    fac = list(ctx.get("ccsFactor") or [])
    info = {"tope_mw": round(tope, 1), "dias_cenace": [d for d, _ in med], "medias_mw": [round(m, 1) for _, m in med]}
    nuevo, cambio, mw = [], False, []
    for d in range(len(sc)):
        qc = float(qc0) * float(sc[d] or 0)
        f = float(fac[min(d, len(fac) - 1)]) if fac else 1.0
        ccs = min(5 * qc, 1200) * (0.5 if qc > 450 else 1) * f
        f2 = f * tope / ccs if ccs > tope > 0 else f
        cambio = cambio or f2 < f - 1e-6
        nuevo.append(round(f2, 4)); mw.append(round(min(ccs, tope), 1))
    if not cambio:
        return P, ctx, dict(info, aplicado=False)
    ctx["ccsFactor"] = nuevo
    return P, ctx, dict(info, aplicado=True, ccsFactor=nuevo, coca_mw_dia=mw[:8])


_cand_3nov("recesion_humeda_lluvia", c_recesion_humeda_lluvia, "Recesión lenta con cuenca mojada y lluvia prevista (días 1–7)",
           "Líder de Mazar 9 dic: tras la crecida del 8 dic (157 m³/s) el titular baja la entrada de 120 a 46,6 m³/s en 7 días y "
           "a 7 días pierde contra la persistencia. Si la lluvia prevista del Paute en los días 1–3 suma ≥ 30 mm y la media Celec "
           "de 3 días cerrados ≥ 80 m³/s, días 1–7 = máx(titular, entrada del día 0 × 0,90^d). El 0,90 sale de 2 casos (0,946 y "
           "0,82). Reparo del retador: no habría actuado en las corridas que fallaron esta semana (cuenca seca al emitir); Gemini "
           "Neon: contrastar con recesion_paute_piso (+5,6 % a 7 d). Espera +2 % a 3 día(s) (prudente; el líder decía +3 %).",
           origen=_OR_C9D)
_cand_3nov("coca_tope_medido", c_coca_tope_medido, "Coca Codo topado en su mayor promedio diario medido (3 días)",
           "Retador de Mazar 9 dic: el titular supone Coca Codo en 1.090–1.105 MW de media y el Cenace midió 853, 752 y 998 MW de "
           "promedio diario el 6, 7 y 8 dic; los ~90 MW de más se le restan al Paute y Mazar turbina menos. Tope = mayor promedio "
           "diario (MWh/horas, ≥ 20 h) de los 3 últimos días cerrados. Distinto de ccs_por_regimen (rendimiento por régimen del "
           "río) y coca_crecida_historia (paro por crecida). Espera +1 % a 1 día(s) (efecto pequeño, del mismo signo que el "
           "riesgo de Mazar en 0).", origen=_OR_C9D + " (retador)")


# ───────────── Auditor 10 dic: lotes de Gemini del 9 y 10 dic (armados con piezas; revisor Claude independiente) ─────────────
def _subidas_mitad_desde_dia2(serie):
    """Desde el día 2, las subidas (> 1) de una serie de factores quedan a la mitad: 1 + 0,5·(x − 1). Bajadas y días 0–1 iguales."""
    return [round(1.0 + 0.5 * (float(x) - 1.0), 4) if (i >= 2 and float(x) > 1.0) else float(x) for i, x in enumerate(serie)]


def c_paute_subida_mitad_coca_tope(P, ctx, mod):
    """Gemini 9 dic: subidas del Paute (serieMazar) y del río Coca (serieCoca) a la mitad desde el día 2."""
    sm, sc = ctx.get("serieMazar"), ctx.get("serieCoca")
    if not sm or not sc:
        return None
    nm, nc = _subidas_mitad_desde_dia2(sm), _subidas_mitad_desde_dia2(sc)
    ctx["serieMazar"], ctx["serieCoca"] = nm, nc
    return P, ctx, {"serieMazar": nm, "serieCoca": nc}


def _coca_desvio_mitad(P, ctx, mod):
    """Gemini 9 dic (pieza): la serie del río Coca a medio camino de 1 (sin cambio): 1 + 0,5·(x − 1) en todos los días."""
    sc = ctx.get("serieCoca")
    if not sc:
        return None
    nc = [round(1.0 + 0.5 * (float(x) - 1.0), 4) for x in sc]
    ctx["serieCoca"] = nc
    return P, ctx, {"serieCoca": nc}


def c_mem_25_coca_mitad(P, ctx, mod):
    return _combinar(P, ctx, mod, c_memoria_mitad, _coca_desvio_mitad)


def c_sin_mem_paute_subida_mitad_coca_tope(P, ctx, mod):
    return _combinar(P, ctx, mod, c_sin_memoria, c_paute_subida_mitad_coca_tope)


def c_mem_25_paute_subida_mitad_coca_tope(P, ctx, mod):
    return _combinar(P, ctx, mod, c_memoria_mitad, c_paute_subida_mitad_coca_tope)


def c_paute_observado_hasta_dia5(P, ctx, mod):
    """Gemini 10 dic: días 1–5, las subidas del Paute con el factor observado entero (tope 1,5, como _paute_fuerza); día 0 y
    días ≥ 6 = titular (factor frenado)."""
    bruta, actual = mod.get("serieMazarBruta"), ctx.get("serieMazar")
    f = (mod.get("ajuste_paute") or {}).get("observado")
    if not bruta or not actual or not isinstance(f, (int, float)):
        return None
    f = max(0.0, min(1.5, float(f)))
    serie = [round(1.0 + (float(b) - 1.0) * f, 4) if (1 <= i <= 5 and float(b) > 1.0) else float(a)
             for i, (a, b) in enumerate(zip(actual, bruta))]
    if all(abs(x - float(y)) < 1e-4 for x, y in zip(serie, actual)):
        return None
    ctx["serieMazar"] = serie
    return P, ctx, {"serieMazar": serie}


_OR_G9D, _OR_G10D = "Gemini 2026-12-09", "Gemini 2026-12-10"
CANDIDATOS["paute_subida_mitad_coca_tope"] = {"f": c_paute_subida_mitad_coca_tope, "promocion": "luis", "origen": _OR_G9D,
    "nombre": "Subidas del Paute y del Coca a la mitad desde el día 2",
    "hipotesis": "Gemini 9 dic: recortar a la mitad las subidas prometidas (> 1) del Paute y del río Coca desde el día 2 corrige el "
                 "optimismo a 10–14 días sin tocar el día 1. Promoción 'luis' (cambia la serie aprendida por una regla fija). Días 0–1 = "
                 "titular: a 1 día ≈ 0 %, así que no puede pasar a titular (solo medición, versión intermedia de subidas_cero y subidas_medidas). Riesgo del revisor: recortar subidas baja la cota y el titular ya es pesimista a 3–5 días (sesgo −1,81 y −3,81 m). Espera +2 % a 14 días."}
CANDIDATOS["mem_25_coca_mitad"] = {"f": c_mem_25_coca_mitad, "promocion": "luis", "origen": _OR_G9D,
    "nombre": "Memoria al 25 % + río Coca a medio camino de 1",
    "hipotesis": "Gemini 9 dic, armado por el auditor (memoria_mitad + serie del Coca 1 + 0,5·(x − 1) en todos los días). "
                 "Corregida por el revisor: con el Coca en bajada (hoy 0,71 a 7 días), acercarlo a 1 sube la cota (+0,52 m a 7 días y +1,65 a 14 frente al titular); ataca el pesimismo a 3–7 días (sesgo −1,81 m a 3 y −1,31 a 7) con riesgo de más optimismo a 14 (+2,57 m). Toca el día 1. Espera +0 % a 1 día y +2 % a 7 días; puede empeorar a 14."}
CANDIDATOS["sin_mem_paute_subida_mitad_coca_tope"] = {"f": c_sin_mem_paute_subida_mitad_coca_tope, "promocion": "luis", "origen": _OR_G10D,
    "nombre": "Sin memoria + subidas del Paute y del Coca a la mitad desde el día 2",
    "hipotesis": "Gemini 10 dic, armado por el auditor (sin_memoria + paute_subida_mitad_coca_tope). sin_memoria pierde hoy −10,9 % a 1 "
                 "día (8 días) y gana +10,6 % a 7 días; el recorte busca quitarle el −5,2 % a 14 días. Combinación de piezas con 0 días "
                 "(la pieza nueva entra hoy). La pieza no toca el día 1: a 1 día ≈ sin_memoria (≈ −11 %), no puede pasar a titular; mide si el recorte le quita el −5,2 % a 14 días (revisor: el sesgo a 14 d de sin_memoria, +2,48 m, es casi el del titular, +2,57). Espera +2 % a 14 días."}
CANDIDATOS["mem_25_paute_subida_mitad_coca_tope"] = {"f": c_mem_25_paute_subida_mitad_coca_tope, "promocion": "luis", "origen": _OR_G10D,
    "nombre": "Memoria al 25 % + subidas del Paute y del Coca a la mitad desde el día 2",
    "hipotesis": "Gemini 10 dic, armado por el auditor (memoria_mitad + paute_subida_mitad_coca_tope; con demanda_real_mem en el titular la memoria queda al 25 % de la cruda). A 1 día ≈ memoria_mitad (hoy −1,7 %, empate). Espera ≈ −2 % a 1 día y +2 % a 14 días."}
CANDIDATOS["paute_observado_hasta_dia5"] = {"f": c_paute_observado_hasta_dia5, "promocion": "luis", "origen": _OR_G10D,
    "nombre": "Paute con el ajuste observado entero en los días 1–5",
    "hipotesis": "Gemini 10 dic: el titular es pesimista a 3–5 días (sesgo −1,81 m a 3 días y −3,81 m a 5 días en el marcador del 10 "
                 "dic); con el factor observado (hoy 1,68, topado en 1,5) en vez del frenado (1,13) en los días 1–5 llega más agua; desde "
                 "el día 6 = titular para no inflar el optimismo a 10–14 días. Promoción 'luis' (como paute_descuento_largo: cambia el "
                 "freno aprendido). Es la versión de días 1–5 de paute_ajuste_completo (retirado el 13 nov: +0,1 % a 1 d, −0,2 % a 7 d, +24 % a 14 d). Espera +2 % a 3 días."}


# ───────────── Auditor 10 dic: cerebro de Mazar 10 dic (investigador; aprobación permanente de Luis, 7 nov) ─────────────
_OR_C10D = "cerebro 2026-12-10"
_APM_TERCILES = (41.0, 68.5)   # m³/s, media Celec de 3 días cerrados, terciles de los 365 días al 9 dic. CONGELADO 2026-12-10
_APM_VENTANA, _APM_MIN_DIAS = 45, 3   # revisor: guardar_paute conserva 45 días


def _apm_estado(celec, d0):
    v = [celec.get((d0 - timedelta(days=i)).isoformat()) for i in (1, 2, 3)]
    if any(x is None for x in v):
        return None
    m = sum(float(x) for x in v) / 3.0
    return 0 if m < _APM_TERCILES[0] else (1 if m < _APM_TERCILES[1] else 2)


def c_ajuste_paute_cuenca_mojada(P, ctx, mod):
    """Investigador 10 dic ('ajuste_paute_cuenca_mojada'): el factor de ajuste_paute (cuánto de la subida que promete la lluvia llega
    de verdad) se calcula solo con los pronósticos guardados cuyo estado de la cuenca (media Celec de los 3 días cerrados antes de
    emitirlos: seca < 41, media < 68,5, mojada ≥ 68,5 m³/s; terciles congelados) es el mismo que hoy. Mismo cálculo que el robot
    (peso mitad cada 3 días, tope 0–1,2, freno n/(n+10)), ventana 45 días, solo días ya medidos (< hoy). Con < 3 días de ese
    estado no corre. Se aplica a las subidas (bruta > 1) como _paute_fuerza."""
    ts, bruta = mod.get("_ts"), mod.get("serieMazarBruta")
    if not ts or not bruta or P.get("wPaute") != "auto":
        return None
    hoy = _ts_dt(ts).date()
    celec = {k: v.get("q") for k, v in (_leer(os.path.join("historial", "celec_diario.json"), {}) or {}).items()
             if isinstance(v, dict) and isinstance(v.get("q"), (int, float)) and k < hoy.isoformat()}
    e_hoy = _apm_estado(celec, hoy)
    if e_hoy is None:
        return None
    num = den = 0.0; dias = set()
    for p in _leer(os.path.join("registro", "paute_predicciones.json"), []) or []:
        try:
            t0 = _ts_dt(p["ts"]); q0 = float(p.get("q0") or 0); serie = p.get("serie") or []
        except Exception:
            continue
        if q0 <= 0 or not serie or t0.date() >= hoy or (hoy - t0.date()).days > _APM_VENTANA:
            continue
        if _apm_estado(celec, t0.date()) != e_hoy:
            continue
        w = 0.5 ** ((hoy - t0.date()).days / 3.0)
        for k in range(1, min(8, len(serie))):
            d = (t0 + timedelta(days=k)).date().isoformat()
            if d not in celec:
                continue
            prom = q0 * float(serie[k]) - q0
            if prom > 2:
                num += w * (float(celec[d]) - q0); den += w * prom; dias.add(t0.date())
    n = len(dias)
    if n < _APM_MIN_DIAS or den <= 0:
        return None
    c = 1 + (max(0.0, min(1.2, num / den)) - 1) * n / (n + 10)
    actual = ctx.get("serieMazar") or bruta
    serie = [round(1 + (float(b) - 1) * c, 4) if float(b) > 1 else float(a) for a, b in zip(actual, bruta)]
    ctx["serieMazar"] = serie
    return P, ctx, {"serieMazar": serie, "estado_cuenca": ["seca", "media", "mojada"][e_hoy], "factor": round(c, 3), "dias": n}


_cand_3nov("ajuste_paute_cuenca_mojada", c_ajuste_paute_cuenca_mojada, "Respuesta del Paute a la lluvia según la humedad de la cuenca",
           "Investigador 10 dic: la misma lluvia da más caudal con la cuenca mojada (8 dic: ~15 mm dieron 157 m³/s; 4 dic: 27 mm sobre "
           "cuenca seca dieron 58 → 115). El titular usa un solo factor (hoy 1,13; observado 1,68 en 19 días). Aquí el factor sale "
           "solo de los pronósticos emitidos con la cuenca en el mismo tercil que hoy (media Celec de 3 días cerrados; terciles 41 y "
           "68,5 m³/s, CONGELADOS 2026-12-10). Ojo del auditor: con los datos al 10 dic la cuenca mojada tiene 2 días y su cociente "
           "sale negativo (recesiones): hoy no corre; seca 0,59 (26 días), media 1,44 (10 días) sin pesos; revisor: con 3 días mojados el factor saldría ~0,77, al revés de la hipótesis (medición válida). Espera +2 % a 3 día(s) (prudente).",
           origen=_OR_C10D + " (investigador)")


# ───────────── Auditor 11 dic: segundo auditor Gemini (lote del 11 dic; revisor Claude independiente: APROBADOS CON CAMBIOS) ─────────────
_OR_G11D = "Gemini 2026-12-11"


def c_paute_subida_50_desde_dia6(P, ctx, mod):
    """Gemini 11 dic: subidas prometidas (> 1) del Paute a la mitad solo desde el día 6; días 0–5 = titular."""
    s = ctx.get("serieMazar")
    if not s or len(s) <= 6:
        return None
    nueva = list(s)
    cambio = False
    for i in range(6, len(nueva)):
        v = float(nueva[i])
        if v > 1.0:
            nueva[i] = round(1.0 + 0.5 * (v - 1.0), 4)
            cambio = True
    if not cambio:
        return None
    ctx["serieMazar"] = nueva
    return P, ctx, {"serieMazar": nueva}


CANDIDATOS["coca_desvio_mitad"] = {"f": _coca_desvio_mitad, "promocion": "luis", "origen": _OR_G11D,
    "nombre": "Variación del río Coca a la mitad",
    "hipotesis": "Gemini 11 dic: la pieza sola de mem_25_coca_mitad (serie del río Coca 1 + 0,5·(x − 1) en todos los días, también 0 y 1), "
                 "para separar su efecto del de la memoria. Marcador del 11 dic: sesgo del titular −1,48 m a 3 días, −1,93 m a 7 y +1,71 m "
                 "a 14. Con el Coca en bajada sube la cota a 7–14 días: ataca el pesimismo a 3–7 días y puede empeorar 14 días (revisor). "
                 "Espera +0 % a 1 día, +2 % a 7 días; puede empeorar a 14 días."}
CANDIDATOS["paute_subida_50_desde_dia6"] = {"f": c_paute_subida_50_desde_dia6, "promocion": "luis", "origen": _OR_G11D,
    "nombre": "Subidas del Paute a la mitad desde el día 6",
    "hipotesis": "Gemini 11 dic: dejar los días 0–5 igual al titular y recortar a la mitad las subidas prometidas (> 1) del Paute desde el "
                 "día 6 frena el optimismo a 14 días (sesgo +1,71 m en el marcador del 11 dic) sin quitar agua a 3–5 días (−1,48 y −3,89 m). "
                 "Complemento de paute_observado_hasta_dia5 y variante de paute_subida_mitad_coca_tope (que recorta desde el día 2 y "
                 "también el Coca). Días 0–5 = titular: a 1 día da 0 %, no puede pasar a titular (solo medición); solo corre cuando hay "
                 "subidas desde el día 6. Espera +2 % a 14 días."}


# ───────────── Auditor 12 dic: segundo auditor Gemini (lote del 12 dic; revisor Claude independiente: APROBADOS CON CAMBIOS) ─────────────
_OR_G12D, _OR_C12D = "Gemini 2026-12-12", "cerebro 2026-12-12"


def c_sin_mem_paute_obs_5d(P, ctx, mod):
    """Gemini 12 dic, armado con piezas (revisor): sin_memoria + paute_observado_hasta_dia5. Solo corre cuando la pieza del Paute
    cambia algo (hay subidas prometidas en los días 1–5 y factor observado)."""
    return _combinar(P, ctx, mod, c_sin_memoria, c_paute_observado_hasta_dia5)


def c_mem_25_paute_obs_5d_subida50_d6(P, ctx, mod):
    """Gemini 12 dic (revisor): memoria_mitad + Paute observado en días 1–5 + subidas a la mitad desde el día 6. Exige factor
    observado y que al menos una de las dos piezas del Paute cambie la serie; si no, no corre (sería un clon de memoria_mitad)."""
    if not isinstance((mod.get("ajuste_paute") or {}).get("observado"), (int, float)):
        return None
    r = c_memoria_mitad(P, ctx, mod)
    if not r:
        return None
    P, ctx, cambios = r
    actua = False
    for f in (c_paute_observado_hasta_dia5, c_paute_subida_50_desde_dia6):
        r = f(P, ctx, mod)
        if r:
            P, ctx, c = r
            cambios.update(c); actua = True
    return (P, ctx, cambios) if actua else None


CANDIDATOS["sin_mem_paute_obs_5d"] = {"f": c_sin_mem_paute_obs_5d, "promocion": "luis", "origen": _OR_G12D,
    "nombre": "Sin memoria + Paute observado hasta el día 5",
    "hipotesis": "Gemini 12 dic, armado con piezas por el revisor (sin_memoria + paute_observado_hasta_dia5): variante 'solo días 1–5' "
                 "de sin_mem_paute_obs. Corregido: quitar la memoria NO equivale hoy a demanda_real (+15,9 %, ganado del 4 al 7 dic con el "
                 "titular viejo); pareado desde el 8 dic sin_memoria da ≈ +1,5 % a 1 día. Solo corre cuando hay subidas prometidas del "
                 "Paute en los días 1–5. Espera +1 % a 1 día; se mide a 3 y 5 días (sesgo del titular −0,93 y −3,46 m)."}
CANDIDATOS["mem_25_paute_obs_5d_subida50_d6"] = {"f": c_mem_25_paute_obs_5d_subida50_d6, "promocion": "luis", "origen": _OR_G12D,
    "nombre": "Memoria al 25 % + Paute observado (días 1–5) y subidas a la mitad desde el día 6",
    "hipotesis": "Gemini 12 dic (revisor: memoria_mitad + paute_observado_hasta_dia5 + paute_subida_50_desde_dia6; la memoria queda al "
                 "25 % de la cruda solo mientras demanda_real_mem siga en el titular). Ataca a la vez el pesimismo de 3–5 días y el "
                 "optimismo de 14 (sesgo del titular −3,46 m a 5 días y +0,59 a 14). Solo corre si una de las piezas del Paute actúa. "
                 "Espera +1 % a 1 día y +2 % a 5 días."}


# ───────────── Cerebro de Mazar 12 dic (retador, aprobación permanente de Luis, 7 nov) ─────────────
_JUB_TOPE_MW = 265.0   # CONGELADO 2026-12-12 (retador): Minas San Francisco "en su tope" (potencia instalada 275 MW)


def c_jubones_en_tope(P, ctx, mod):
    """Idea 'jubones_en_tope' (retador Fable, 12 dic): si Minas San Francisco midió ≥ 265 MW de media en cada uno de los 3 últimos
    días cerrados (Cenace, ≥ 20 h), su parte de 'otras' no baja en los días 1–7: se repone en ctx.otrasRios lo que el titular le
    quita por el pronóstico del río Jubones (misma fórmula que robot.otras_rios, con su aprendizaje). Días 0 y ≥ 8 = titular."""
    ts = mod.get("_ts")
    otr = ctx.get("otrasRios") or {}
    other = float(P.get("other") or 0)
    frac = float(otr.get("frac") or 0); se = list(otr.get("serie") or [])
    info = (mod.get("otras_rios_info") or {}).get("jubones") or {}
    if not ts or other <= 0 or frac <= 0 or len(se) < 8 or not isinstance(info.get("aprendizaje"), (int, float)):
        return None
    hoy = _ts_dt(ts).date().isoformat()
    pl = (_leer_json_lab("serie_cenace.json") or {}).get("plantas") or {}
    cerr = [(d, p) for d, p in sorted(pl.items()) if d < hoy and float(p.get("horas") or 0) >= 20][-3:]
    if len(cerr) < 3:
        return None
    mws = [float(p.get("Minas San Francisco") or 0) / float(p["horas"]) for _, p in cerr]
    base = next((p for d, p in sorted(pl.items(), reverse=True) if d <= hoy and float(p.get("horas") or 0) >= 20), None)   # la del titular
    mw0 = float(base.get("Minas San Francisco") or 0) / float(base["horas"]) if base else 0.0
    det = {"mw_3dias": [round(x, 1) for x in mws], "mw_base": round(mw0, 1)}
    if min(mws) < _JUB_TOPE_MW:
        return P, ctx, dict(det, otrasRios=otr, aplicado=False)
    preds = (_leer_json_lab(os.path.join("registro", "rios_predicciones.json")) or {}).get("jubones") or []
    p_hoy = next((p for p in reversed(preds) if str(p.get("ts", ""))[:10] == hoy), None)   # la que usó el titular en esta corrida
    if not p_hoy or len(p_hoy.get("rel") or []) < 8:
        return None
    c = float(info["aprendizaje"]); k_tot = other * frac
    quitado = []
    for j in range(1, 8):
        r = 1 + (float(p_hoy["rel"][j]) - 1) * c          # w = 1 hasta el día 10, como en robot.otras_rios
        d = mw0 - min(275.0, mw0 * r)
        d = max(0.0, d)                                    # solo se repone lo que baja; las subidas quedan como el titular
        se[j] = round(se[j] + d / k_tot, 4)
        quitado.append(round(d, 1))
    ctx["otrasRios"] = {"frac": frac, "serie": se}
    return P, ctx, dict(det, otrasRios=ctx["otrasRios"], repuesto_mw_dias_1_7=quitado, aplicado=True)


_cand_3nov("jubones_en_tope", c_jubones_en_tope, "Minas San Francisco en su tope: no baja en los días 1–7",
           "Retador de Mazar 12 dic (Fable): Minas San Francisco lleva días en 266–272 MW (tope 275) con lluvias fuertes en El Oro y el "
           "titular le quita 62–201 MW en los días 1–7 (≈ 200 MW los días 4–5, 96 el día 7; revisor) por el pronóstico del Jubones. Si midió ≥ 265 MW (CONGELADO 2026-12-12) en los 3 "
           "días cerrados, su parte de 'otras' no baja en los días 1–7. Distinto de otros_rios_planos: solo actúa con la central "
           "saturada. Retador: el pesimismo del titular a 7–14 días nace sobre todo de bajar las 'otras'. Hoy: +0,30 m a 3 días, +1,14 a 7 y "
           "+1,28 a 14 frente al titular; riesgo de más optimismo a 14 días (sesgo +0,59 m) y escalón en 'otras' entre los días 7 y 8 "
           "(revisor). Espera +2 % a 7 días.",
           origen=_OR_C12D + " (retador)")


# Registro desglose_vs_real: columnas en metros (líder y retador de Mazar 12 dic; en vez de un registro nuevo cierre_desglose_simple)
_M3S_POR_M_DIA, _MWH_POR_M3S = 61.0, 28.4   # curva del modelo (parametros_modelo.json): 60,6–61,5 m³/s por m/día a 2.127,6–2.128,2 m (revisor 12 dic)


def _columnas_desglose_m(reg):
    for v in (reg.get("casos") or {}).values():
        mo, re_ = v.get("modelo") or {}, v.get("real") or {}
        try:
            v["error_entrada_m"] = round((float(mo["q_entrada"]) - float(re_["q_entrada"])) / _M3S_POR_M_DIA, 3)
        except Exception:
            v["error_entrada_m"] = None
        try:
            v["error_mazar_m"] = round((float(re_["mazar_mwh"]) - float(mo["mazar_mwh"])) / _MWH_POR_M3S / _M3S_POR_M_DIA, 3)
        except Exception:
            v["error_mazar_m"] = None
    reg["nota_columnas_m"] = ("Cerebro de Mazar 12 dic: error_entrada_m = (q cargado − q real)/61 y error_mazar_m = (MWh real − MWh "
                              "cargado)/28,4/61, en m de cota por día (+ = el modelo deja la cota más alta). 61 m³/s por m/día sale de "
                              "la curva del modelo cerca de 2.128 m (aproximado a otras cotas). q cargado = qin de simular_py, sin la "
                              "memoria ni el autoajuste: esa parte del error no está en error_entrada_m. Ejemplo (revisor): corrida "
                              "del 10 dic a 1 día, entrada −0,22 m y Mazar +0,72 m.")
    return reg


_registrar_desglose_real_base = _registrar_desglose_real


def _registrar_desglose_real(ts, log=print):
    _registrar_desglose_real_base(ts, log)
    _escribir(F_DESGLOSE_REAL, _columnas_desglose_m(_leer(F_DESGLOSE_REAL, {"casos": {}})))


# ---------------------------------------------------------------- Gemini 13 dic (segundo auditor; revisor Claude independiente: aprobados con cambios)
_OR_G13D = "Gemini 2026-12-13"


def _coca_desvio_25(P, ctx, mod):
    """Gemini 13 dic (pieza): la serie del río Coca conserva el 75 % de su desvío respecto de 1 (un cuarto del camino hacia 1):
    1 + 0,75·(x − 1) en todos los días (variante más suave de _coca_desvio_mitad)."""
    sc = ctx.get("serieCoca")
    if not sc:
        return None
    nc = [round(1.0 + 0.75 * (float(x) - 1.0), 4) for x in sc]
    ctx["serieCoca"] = nc
    return P, ctx, {"serieCoca": nc}


def c_mem_25_coca_desvio_25(P, ctx, mod):
    return _combinar(P, ctx, mod, c_memoria_mitad, _coca_desvio_25)


def c_sin_mem_coca_desvio_25(P, ctx, mod):
    return _combinar(P, ctx, mod, c_sin_memoria, _coca_desvio_25)


CANDIDATOS["mem_25_coca_desvio_25"] = {"f": c_mem_25_coca_desvio_25, "promocion": "luis", "origen": _OR_G13D,
    "nombre": "Memoria al 25 % + desvío del Coca al 75 %",
    "hipotesis": "Gemini 13 dic, armado con piezas por el revisor (memoria_mitad + serie del Coca 1 + 0,75·(x − 1)); variante de fuerza "
                 "de mem_25_coca_mitad. La memoria queda al 25 % de la cruda solo mientras demanda_real_mem siga en el titular. Sesgo del "
                 "titular (marcador del 13 dic 14:00): +0,21 m a 1 día, −0,43 a 3, −2,56 a 5, −3,20 a 7 y −0,89 a 14 (pesimista a 14, "
                 "no equilibrado). Hoy frente al titular: +0,04 m a 1 día, +0,69 a 7 y +1,79 a 14. Espera ≈ −3 % a 1 día (no puede pasar "
                 "a titular; mem_25_coca_mitad va −10,4 %); se mide a 5–14 días."}
CANDIDATOS["sin_mem_coca_desvio_25"] = {"f": c_sin_mem_coca_desvio_25, "promocion": "luis", "origen": _OR_G13D,
    "nombre": "Sin memoria + desvío del Coca al 75 %",
    "hipotesis": "Gemini 13 dic, armado con piezas por el revisor (sin_memoria + serie del Coca 1 + 0,75·(x − 1)). Corregida: sin_memoria "
                 "NO gana a 1 día (−1,1 %, 165 casos; +8,2 % a 7 y +1,4 % a 14; sesgo +0,32 m a 1 día y −1,44 a 14), y subir la cota a "
                 "1 día lo empeora. Hoy frente al titular: +0,07 m a 1 día, +0,88 a 7 y +2,49 a 14. Espera −2 % a 1 día; se mide a 7–14 días."}


# ───────────── Auditor 14 dic: Gemini (lote del 14 dic), cerebros 14 dic y comité 14 dic (revisor Claude independiente) ─────────────
_OR_G14D, _OR_C14D = "Gemini 2026-12-14", "cerebro 2026-12-14"


def _coca_desvio_mitad_desde_dia2(P, ctx, mod):
    """Gemini 14 dic (pieza): la serie del río Coca conserva su desvío respecto de 1 en los días 0–1; el día 2 conserva el 75 % y
    desde el día 3 la mitad: 1 + (1 − w)·(x − 1), w = 0,25 el día 2 y 0,5 después. Si no cambia nada, no corre."""
    s = ctx.get("serieCoca")
    if not s or len(s) < 3:
        return None
    nueva = list(s)
    cambio = False
    for i in range(2, len(nueva)):
        x = float(nueva[i])
        w = 0.25 if i == 2 else 0.5
        v = round(1.0 + (1.0 - w) * (x - 1.0), 4)
        if abs(v - x) > 1e-4:
            cambio = True
        nueva[i] = v
    if not cambio:
        return None
    ctx["serieCoca"] = nueva
    return P, ctx, {"serieCoca": nueva}


def c_mem_25_coca_mitad_dia2(P, ctx, mod):
    return _combinar(P, ctx, mod, c_memoria_mitad, _coca_desvio_mitad_desde_dia2)


CANDIDATOS["coca_desvio_mitad_desde_dia2"] = {"f": _coca_desvio_mitad_desde_dia2, "promocion": "luis", "origen": _OR_G14D,
    "nombre": "Desvío del río Coca a la mitad desde el día 2",
    "hipotesis": "Gemini 14 dic (revisor: promoción 'luis' como coca_desvio_mitad, misma regla fija): la serie del Coca igual al titular "
                 "en los días 0–1, al 75 % de su desvío el día 2 y a la mitad desde el 3. A 1 día es idéntico al titular (0 %): no puede "
                 "pasar a titular, es solo medición de 5–14 días, donde está el pesimismo del titular (sesgo del marcador del 14 dic: "
                 "+0,26 m a 1 día, −0,11 a 3, −1,46 a 5, −3,51 a 7, −2,67 a 14). Referencia: coca_desvio_mitad (todos los días) va "
                 "−0,8 % a 1 día. Espera +2 % a 7 días."}
CANDIDATOS["mem_25_coca_mitad_dia2"] = {"f": c_mem_25_coca_mitad_dia2, "promocion": "luis", "origen": _OR_G14D,
    "nombre": "Memoria al 25 % + desvío del Coca a la mitad desde el día 2",
    "hipotesis": "Gemini 14 dic, armado con piezas por el revisor (memoria_mitad + la pieza anterior; estricto: si el Coca no cambia desde "
                 "el día 2, no corre). La memoria queda al 25 % de la cruda solo mientras demanda_real_mem siga en el titular. A 1 día es "
                 "idéntico a memoria_mitad (−3,3 %, 165 casos), así que no puede pasar a titular; mem_25_coca_mitad (Coca desde el día 0) "
                 "va −9,3 % a 1 día y la pieza del Coca sola, −0,8 %. Se mide a 3–14 días (memoria_mitad_coca_dia2: +16,6 % a 7 días, "
                 "−0,3 % a 14). Espera +2 % a 7 días (a 1 día ≈ −3 %, como memoria_mitad)."}


_RP_PICO, _RP_CAIDA, _RP_LLUVIA = 90.0, 0.75, 30.0   # m³/s, caída diaria, mm en los días 1–3. CONGELADO 2026-12-14 (comité)


def c_recesion_rapida_pico90(P, ctx, mod):
    """comite_20261214_1 (idea del comité 14 dic, mazar_tendencia): si en los 3 últimos días cerrados del Celec diario hubo un
    caudal ≥ 90 m³/s, el caudal de hoy (qMazar) no supera ese pico y la lluvia pronosticada del Paute de los días 1–3 (pronóstico
    de ESTA corrida, la misma que usa recesion_humeda_lluvia) suma < 30 mm, la serie del Paute de los días 1–7 baja al menos 25 %
    por día desde el día 0: s[d] = mín(titular, máx(base, s0 × 0,75^d)); base = mediana Celec de los 7 días antes del pico
    (relativa a qMazar), para no bajar del caudal normal. Solo baja; con wPaute a mano no actúa. Si no se cumple = titular."""
    ts = mod.get("_ts"); s = ctx.get("serieMazar"); q0 = float(P.get("qMazar") or 0)
    if not ts or not s or len(s) < 2 or q0 <= 0:
        return None
    hoy = _ts_dt(ts).date()
    serie = _q_celec_hasta(hoy.isoformat())
    if len(serie) < 10 or serie[-1][0] < (hoy - timedelta(days=3)).isoformat():
        return None
    q = [x for _, x in serie]
    ult = q[-3:]
    ip = len(q) - 3 + ult.index(max(ult))
    pico = q[ip]
    base = statistics.median(q[ip - 7:ip])
    pr = _leer_json_lab(F_PAUTE_PRON) or {}
    if str(pr.get("generado") or "")[:10] != hoy.isoformat():
        return None
    por = dict(zip(pr.get("dias") or [], pr.get("lluvia_mm") or []))
    ll = [por.get((hoy + timedelta(days=k)).isoformat()) for k in (1, 2, 3)]
    if not all(isinstance(x, (int, float)) for x in ll):
        return None
    info = {"pico_m3s": round(pico, 1), "dia_pico": serie[ip][0], "base_m3s": round(base, 1), "q_hoy_m3s": round(q0, 1),
            "lluvia_1_3_mm": round(sum(ll), 1), "umbral_pico": _RP_PICO, "caida": _RP_CAIDA, "umbral_lluvia": _RP_LLUVIA}
    if pico < _RP_PICO or q0 > pico or sum(ll) >= _RP_LLUVIA or P.get("wPaute") != "auto":
        return P, ctx, dict(info, aplicado=False)
    s0 = float(s[0] or 0); piso = base / q0
    nueva = [float(x or 0) for x in s]
    for d in range(1, min(8, len(nueva))):
        nueva[d] = round(min(nueva[d], max(piso, s0 * _RP_CAIDA ** d)), 4)
    if max(abs(a - float(b or 0)) for a, b in zip(nueva, s)) < 1e-4:
        return P, ctx, dict(info, aplicado=False)
    ctx["serieMazar"] = nueva
    return P, ctx, dict(info, aplicado=True, serieMazar=nueva)


_PCM_TOPE = 1.7   # tope del factor observado (observado 1,68 en 19 días al 8 dic). CONGELADO 2026-12-14


def c_paute_obs_cuenca_mojada(P, ctx, mod):
    """leccion_20261214_2 (comité 14 dic, mazar_lluvia_promesa): con la cuenca mojada (media Celec de los 3 días cerrados ≥ 68,5
    m³/s, tercil congelado de ajuste_paute_cuenca_mojada) y el ajuste observado del robot (ajuste_paute.observado, 21 días) mayor
    que el factor aplicado (con freno y tope 1,2), las subidas que promete la lluvia (serie bruta > 1) usan el observado entero,
    con tope 1,7. Cuenca seca o media, u observado ≤ aplicado = titular. A diferencia de paute_ajuste_completo (retirado: el
    observado siempre) y de ajuste_paute_cuenca_mojada (recalcula el factor por tercil), solo actúa con la cuenca mojada."""
    ts, bruta = mod.get("_ts"), mod.get("serieMazarBruta")
    ap = mod.get("ajuste_paute") or {}
    obs, fac = ap.get("observado"), ap.get("factor")
    if not ts or not bruta or P.get("wPaute") != "auto" or not isinstance(obs, (int, float)) or not isinstance(fac, (int, float)):
        return None
    hoy = _ts_dt(ts).date()
    celec = {k: v.get("q") for k, v in (_leer(os.path.join("historial", "celec_diario.json"), {}) or {}).items()
             if isinstance(v, dict) and isinstance(v.get("q"), (int, float)) and k < hoy.isoformat()}
    e = _apm_estado(celec, hoy)
    if e is None:
        return None
    info = {"estado_cuenca": ["seca", "media", "mojada"][e], "observado": round(float(obs), 3), "factor_titular": round(float(fac), 3)}
    if e != 2 or float(obs) <= float(fac):
        return P, ctx, dict(info, aplicado=False)
    f = min(_PCM_TOPE, float(obs))
    actual = ctx.get("serieMazar") or bruta
    serie = [round(1 + (float(b) - 1) * f, 4) if float(b) > 1 else float(a) for a, b in zip(actual, bruta)]
    ctx["serieMazar"] = serie
    return P, ctx, dict(info, aplicado=True, factor=round(f, 3), serieMazar=serie)


def c_otras_residuo_cenace_3d(P, ctx, mod):
    """Líder de Mazar 14 dic ('otras_residuo_cenace_3d'): las 'otras' hidroeléctricas (P.other) = mediana de los 3 últimos días
    CERRADOS del residuo del Cenace (hidro del balance diario − Coca Codo − Paute − Sopladora − Mazar, de la generación por planta
    acumulada del día, misma fórmula que otras_mw del robot), en vez de lo medido hoy con ≥ 12 h. Exige que el último día usado
    tenga ≤ 3 días y que cada día llegue a ≥ 23 h. Tope 500–2.200 MW como el robot. Pieza sola (retador: medirla ≥ 14 días antes
    de combinarla con demanda_real)."""
    ts = mod.get("_ts")
    if not ts:
        return None
    hoy = _ts_dt(ts).date()
    g = _leer_json_lab(os.path.join("registro", "generacion.json")) or {}
    bal, pl = g.get("balance") or {}, g.get("plantas") or {}
    vals, dias = [], []
    for d in sorted(set(bal) & set(pl), reverse=True):
        if d >= hoy.isoformat():
            continue
        if not vals and d < (hoy - timedelta(days=3)).isoformat():
            return None
        try:
            h, e = (pl[d] or [])[-1]
            h = float(h); hid = float((bal[d] or {})["hidro"])
            if h < 23.0:
                continue
            resto = sum(float(e.get(k) or 0) for k in ("Coca Codo", "Paute", "Sopladora", "Mazar")) / h
        except Exception:
            continue
        vals.append(hid - resto); dias.append(d)
        if len(vals) == 3:
            break
    if len(vals) < 3:
        return None
    o0 = float(P.get("other") or 0)
    P["other"] = int(max(500.0, min(2200.0, round(statistics.median(vals) / 10.0) * 10)))
    return P, ctx, {"other": P["other"], "other_titular": round(o0), "residuos_mw": [round(x) for x in vals], "dias": dias}


_SAB_F4 = 0.68   # ficha 4 del cuaderno de Mazar (sábado ≈ 68 % del viernes), no ajustado al caso. CONGELADO 2026-12-14


def c_sabado_mazar_ficha4(P, ctx, mod):
    """Investigador 14 dic ('sabado_mazar_ficha4'): en las corridas en que el sábado es el día 0 o el 1 (viernes y sábado), el MWh de
    Mazar de ese sábado = 0,68 × el MWh Celec de Mazar del último día laborable ya publicado (lunes a viernes, sin feriado ni corte,
    anterior a hoy, hasta 7 días atrás), en vez del despacho del titular. Sábado feriado = titular. Vía memoria con _fijar_mazar."""
    ts = mod.get("_ts")
    if not ts:
        return None
    hoy = _ts_dt(ts).date().isoformat()
    sin_cambio = (P, ctx, {"memoria": list(ctx.get("memoria") or []), "dias_objetivo": []})
    dias = [k for k in (0, 1) if (ctx.get("diaSemana0", 1) + k) % 7 == 6 and not _es_feriado_futuro(ctx, k)]
    if not dias:
        return sin_cambio
    manual = (_leer_json_lab("datos.json") or {}).get("manual") or {}
    lab = _laborales_previos(hoy, manual, 1, atras=7)
    if not lab:
        return sin_cambio
    d, x = lab[0]
    mwh = _SAB_F4 * float(x["maz"])
    r = _fijar_mazar(ctx, mod, {k: mwh for k in dias})
    if not r:
        return None
    m, det = r
    return P, ctx, {"memoria": m, "dias_objetivo": det, "laborable": d, "mwh_laborable": float(x["maz"])}


_cand_3nov("recesion_rapida_pico90", c_recesion_rapida_pico90, "Tras un pico ≥ 90 m³/s sin lluvia nueva: el caudal baja 25 % por día",
           "comite_20261214_1 (idea del comité 14 dic, mazar_tendencia): 3 de los 4 errores de la semana fueron recesiones tras picos "
           "> 90 m³/s más rápidas que lo supuesto (7 dic 114,8 → 108,6 → 89,1 frente a ~103; 10 dic 157,2 → 100,0 → 65,3, −35 %, frente "
           "al −12 % de la ficha 3; 12 dic 96,4 → 58,2 frente a 92). Pico en los 3 últimos días cerrados ≥ 90 m³/s, caudal de hoy ≤ pico "
           "y lluvia pronosticada del Paute días 1–3 < 30 mm (complemento de recesion_humeda_lluvia): días 1–7 = mín(titular, máx(base "
           "previa al pico, día 0 × 0,75^d)). Umbrales del comité, CONGELADOS 2026-12-14. Espera +3 % a 1 día(s) (el comité prometía +4; "
           "prudente: solo actúa tras picos).", origen="comité 2026-12-14 (comite_20261214_1)")
_cand_3nov("paute_obs_cuenca_mojada", c_paute_obs_cuenca_mojada, "Cuenca mojada: la lluvia del Paute con el ajuste observado entero",
           "leccion_20261214_2 (lección del comité 14 dic, mazar_lluvia_promesa): con la cuenca ya mojada (27,4 y 19,4 mm el 4–5 dic, "
           "5,5 y 10,1 mm el 7–8 dic) el titular aplicó 113 % en ajuste_paute frente a 168 % observado en 19 días y quedó −0,93 m corto "
           "en la crecida del 8 dic (157,2 m³/s reales frente a ~85). Solo con cuenca mojada (media Celec de 3 días cerrados ≥ 68,5 m³/s, "
           "tercil congelado el 10 dic) y observado > aplicado: subidas de la lluvia con el observado entero (tope 1,7). Hoy (cuenca media, "
           "68,4 m³/s) no actúa. Espera +2 % a 3 día(s) (prudente: actúa pocos días).", origen="comité 2026-12-14 (leccion_20261214_2)")
_cand_3nov("otras_residuo_cenace_3d", c_otras_residuo_cenace_3d, "Otras hidroeléctricas = residuo del Cenace (mediana de 3 días cerrados)",
           "Líder de Mazar 14 dic: las 'otras' del modelo quedan 265–350 MW bajo lo medido a 1, 3 y 7 días; el residuo del Cenace de los "
           "días cerrados (hidro − Coca Codo − complejo Paute) fue 1.923, 2.025 y 1.979 MW el 11–13 dic frente a 1.730 del titular. Ojo: "
           "cambia P.other desde el día 0 (el robot no tiene 'otras' por día), así que también mueve el día 1; más 'otras' = menos Paute "
           "= cota más alta. Retador: medirla sola ≥ 14 días antes de combinarla con demanda_real (−8,7 % a 1 día). Espera +3 % a 7 días, "
           "puede perder a 1 día.", origen=_OR_C14D)
_cand_3nov("sabado_mazar_ficha4", c_sabado_mazar_ficha4, "Sábado: Mazar = 68 % del último laborable",
           "Investigador 14 dic: el sábado 12 dic el titular puso Mazar en 0 y turbinó 1.071,8 MWh (+0,82 m de error a 1 día; 7.º caso "
           "seguido con Mazar por debajo de lo real). Ficha 4: el sábado ≈ 68 % del viernes (1.513 × 0,68 ≈ 1.029). Retroprueba en 3 "
           "sábados: error medio 335 MWh frente a 678 del titular (n = 3, no concluyente; el 5 dic, con crecida, el titular acertó con 0). "
           "Solo corridas de viernes y sábado. En la corrida del viernes la base es el jueves (último laborable publicado); la retroprueba "
           "corresponde a la corrida del sábado. Factor de la ficha, CONGELADO 2026-12-14. Espera +2 % a 1 día (actúa 2 días por semana).",
           origen=_OR_C14D + " (investigador)")


# ───────────── Auditor 15 dic: Gemini (lote del 15 dic) y comité 15 dic (revisor Claude independiente) ─────────────
_OR_G15D = "Gemini 2026-12-15"


def c_coca_desvio_25_desde_dia2(P, ctx, mod):
    """Gemini 15 dic: la serie del río Coca conserva su desvío respecto de 1 en los días 0–1, el 85 % el día 2 y el 75 % desde el 3."""
    s = ctx.get("serieCoca")
    if not s or len(s) < 3:
        return None
    nueva = list(s)
    for i in range(2, len(nueva)):
        nueva[i] = round(1.0 + (0.85 if i == 2 else 0.75) * (float(s[i]) - 1.0), 4)
    if max(abs(a - float(b)) for a, b in zip(nueva, s)) < 1e-4:
        return None
    ctx["serieCoca"] = nueva
    return P, ctx, {"serieCoca": nueva}


def c_paute_bajada_mitad_desde_dia3(P, ctx, mod):
    """Gemini 15 dic: desde el día 3, las bajadas de la serie del Paute (valores < 1) quedan a la mitad: 1 + 0,5·(x − 1). Las
    subidas no cambian. Si no hay bajadas desde el día 3, no corre."""
    s = ctx.get("serieMazar")
    if not s or len(s) < 4:
        return None
    nueva = [round(1.0 + 0.5 * (float(x) - 1.0), 4) if i >= 3 and float(x) < 1.0 else x for i, x in enumerate(s)]
    if max(abs(float(a) - float(b)) for a, b in zip(nueva, s)) < 1e-4:
        return None
    ctx["serieMazar"] = nueva
    return P, ctx, {"serieMazar": nueva}


_SAA_COTA, _SAA_F = 2124.0, 0.79   # cota del comité; factor = mediana sábado ÷ media de 3 laborables (Celec 2023–12 dic 2026, 170 sábados con cota ≥ 2.124). CONGELADO 2026-12-15


def c_sabado_agua_alta(P, ctx, mod):
    """comite_20261215_2 (idea del comité 15 dic, mazar_noche_cortes): con la cota de la corrida ≥ 2.124 m, los sábados de los días
    0–7 (no feriados) Mazar turbina 0,79 × la media Celec de los 3 últimos laborables publicados (sin feriado ni corte, hasta 12
    días atrás) en vez de lo que deje el despacho del titular (el 12 dic, 0 MWh). Domingos, feriados y cota < 2.124 m = titular."""
    ts = mod.get("_ts")
    if not ts:
        return None
    cota = float(ctx.get("cota") or 0)
    dias = [k for k in range(8) if (ctx.get("diaSemana0", 1) + k) % 7 == 6 and not _es_feriado_futuro(ctx, k)]
    info = {"cota": round(cota, 2), "umbral_cota": _SAA_COTA}
    sin_cambio = (P, ctx, dict(info, memoria=list(ctx.get("memoria") or []), dias_objetivo=[]))
    if cota < _SAA_COTA or not dias:
        return sin_cambio
    manual = (_leer_json_lab("datos.json") or {}).get("manual") or {}
    lab = _laborales_previos(_ts_dt(ts).date().isoformat(), manual, 3)
    if len(lab) < 3:
        return sin_cambio
    mwh = _SAA_F * sum(float(x["maz"]) for _, x in lab) / 3.0
    r = _fijar_mazar(ctx, mod, {k: mwh for k in dias})
    if not r:
        return None
    m, det = r
    return P, ctx, dict(info, memoria=m, mwh_sabado=round(mwh, 1), laborables=[d for d, _ in lab], dias_objetivo=det)


_PMP_F, _PMP_DIAS = 0.5, 4   # parte del cambio de Mazar (titular − último día medido) que se conserva; días 0–3. CONGELADO 2026-12-15


def c_paso_medio_paute_mazar(P, ctx, mod):
    """leccion_20261215_2 (comité 15 dic, mazar_otros_embalses): los cambios del complejo Paute no pasan enteros a Mazar, porque
    Molino y Sopladora absorben parte con Amaluza y los ríos intermedios. En los días 0–3, Mazar = MWh Celec del último día cerrado (≤ 3
    días) + 0,5 × (MWh de Mazar del titular ese día − ese MWh), vía memoria con _fijar_mazar. Desde el día 4 = titular."""
    ts = mod.get("_ts"); qt = mod.get("_tit_qt15_media"); k_mw = _kmz(ctx, mod)
    if not ts or not qt or not k_mw:
        return None
    hoy = _ts_dt(ts).date()
    cel = _leer_json_lab(F_CELEC_DIA) or {}
    d = max((x for x in cel if x < hoy.isoformat() and isinstance((cel[x] or {}).get("maz"), (int, float))), default=None)
    if not d or d < (hoy - timedelta(days=3)).isoformat():
        return None
    ult = float(cel[d]["maz"])
    obj = {k: ult + _PMP_F * (float(qt[k]) * k_mw * 24.0 - ult) for k in range(min(_PMP_DIAS, len(qt)))}
    r = _fijar_mazar(ctx, mod, obj)
    if not r:
        return None
    m, det = r
    return P, ctx, {"memoria": m, "dia_celec": d, "mwh_celec": ult, "dias_objetivo": det}


_cand_3nov("coca_desvio_25_desde_dia2", c_coca_desvio_25_desde_dia2, "Desvío del río Coca al 75 % desde el día 3 (85 % el día 2)",
           "Gemini 15 dic (texto corregido por el revisor): media fuerza de coca_desvio_mitad_desde_dia2 (entró el 14 dic). A 1 día es "
           "idéntico al titular (0 %): no puede pasar a titular, es solo medición de 5–14 días, donde está el pesimismo (sesgo del "
           "marcador del 15 dic 14:00: −0,79 m a 5 días, −3,31 a 7, −3,48 a 14). Solo sube la cota si la serie del Coca va bajo 1; si va "
           "sobre 1, la baja. Espera +1 % a 7 días.", origen=_OR_G15D)
_cand_3nov("paute_bajada_mitad_desde_dia3", c_paute_bajada_mitad_desde_dia3, "Bajadas del caudal del Paute a la mitad desde el día 3",
           "Gemini 15 dic (texto corregido por el revisor): solo corre si la serie del Paute baja de 1 desde el día 3 (el 15 dic no). A 1 "
           "día es idéntico al titular (solo medición). La causa que daba Gemini (la serie cae demasiado rápido) no se sostiene: en los "
           "días en que actuaría, el sesgo del caudal pasa de −1,3 a +8,2 m³/s a 7 días y el error medio de 13,5 a 18,2 (272 casos); si "
           "mejora la cota será por compensar otro error. Retroprueba aproximada de cota: a 5 días 1,72 → 1,82 m, a 7 días 2,35 → 2,33, a "
           "10 días 3,50 → 3,23 (las corridas se solapan: 22 días distintos a 7 días). Espera +1 % a 10 días, 0 % a 7 y posible pérdida a 5.", origen=_OR_G15D)
_cand_3nov("sabado_agua_alta", c_sabado_agua_alta, "Sábado con la cota alta (≥ 2.124 m): Mazar = 79 % de la media de 3 laborables",
           "comite_20261215_2 (idea del comité 15 dic, mazar_noche_cortes): el sábado 12 dic, con la cota en ~2.128 m, el titular dejó a "
           "Mazar en 0 MWh y turbinó 1.071,8 (~0,57 m del error de +0,82 m; el comité decía 0,43). No hay una regla que fije 0: sale del "
           "despacho (demanda − Coca − otras); aquí se reemplaza solo en sábados con cota ≥ 2.124 m. Ajuste del auditor: el comité pedía "
           "la media entera de los 3 laborables, pero en 170 sábados con esa cota (Celec 2023–2026) el sábado hizo el 79 % (mediana; "
           "inestable: 0,98 en 2023, 0,74 en 2025, 0,77 en 2026). El 12 dic habría puesto 701 MWh (error ~+0,44 m). Distinto de "
           "sabado_mazar_ficha4 (68 % del último laborable, cualquier cota, solo días 0–1; en esos 170 sábados 657 MWh de error frente a "
           "683 de esta). A 1 día solo cuentan las corridas del propio sábado (1 de 7 días); es sobre todo de 5–14 días. CONGELADO "
           "2026-12-15. Espera +1 % a 1 día(s) y +2 % a 7 (el comité: +4 a 1).", origen="comité 2026-12-15 (comite_20261215_2)")
_cand_3nov("paso_medio_paute_mazar", c_paso_medio_paute_mazar, "El cambio de Mazar frente a su último día medido, a la mitad (días 0–3)",
           "leccion_20261215_2 (lección del comité 15 dic, mazar_otros_embalses): los cambios del complejo Paute no pasan enteros a la cota "
           "porque Molino y Sopladora los absorben. Reparo del revisor: los dos ejemplos del comité (7 y 10 dic) no lo prueban; el titular "
           "ya pasa a Mazar solo ~11–12 % del cambio de Paute, casi lo medido esos días, y el 7 dic Mazar hizo 606,5 MWh frente a 153 "
           "supuestos. Lo que se prueba aquí: en los días 0–3 Mazar = último MWh Celec + 0,5 × (titular − ese MWh). Retroprueba EN MUESTRA "
           "(desglose_vs_real, 14 nov–13 dic): MWh de Mazar del día siguiente 512 de error frente a 638 (30 casos) y 408 frente a 575 dos "
           "días después (28); en cota, aproximado: −3 % a 1 día, +6 % a 2, −1,5 % a 3 y +2 % a 5. Con un coeficiente medido móvil de 21 "
           "días (0,64–1, casi siempre ~1) no mejoraba (630 MWh); la mitad se eligió tras ver las dos opciones: es exploración. En fin de "
           "semana pierde. Distinto de mazar_media_2d (promedio medido, sin el titular). CONGELADO 2026-12-15. Espera +0 % a 1 día(s) y "
           "+3 % a 2.", origen="comité 2026-12-15 (leccion_20261215_2)")


# ───────────── Auditor 16 dic: cerebros de Mazar 16 dic (aprobación permanente de Luis, 7 nov) ─────────────
_OR_C16D = "cerebro 2026-12-16 (aprobado por Luis)"
_COMPLEJO_COCA = ("Coca Codo", "Paute", "Sopladora", "Mazar")


def _acum_cenace(dia, h_max=24.0):
    """Generación por central acumulada del día según el Cenace: [(horas medidas, {central: MWh})], de las corridas anteriores
    (registro/generacion_hist.json) y de ésta (serie_cenace.json): todo ya publicado al correr. Solo puntos con horas ≤ h_max."""
    pts = {}
    for h, x in ((_leer_json_lab(F_GEN_HIST) or {}).get("plantas") or {}).get(dia) or []:
        if isinstance(h, (int, float)) and isinstance(x, dict): pts[float(h)] = x
    v = ((_leer_json_lab("serie_cenace.json") or {}).get("plantas") or {}).get(dia) or {}
    if isinstance(v.get("horas"), (int, float)): pts[float(v["horas"])] = v
    return [(h, x) for h, x in sorted(pts.items()) if 0 < h <= h_max and all(isinstance(x.get(c), (int, float)) for c in ("Coca Codo", "Paute", "Sopladora"))]


def _mwh_hasta(pts, h, centrales):
    """MWh acumulados de 00:00 a h (interpolado entre puntos medidos); None si h pasa del último punto."""
    xs = [(0.0, 0.0)] + [(a, sum(float(x.get(c) or 0) for c in centrales)) for a, x in pts]
    for (a, u), (b, v) in zip(xs, xs[1:]):
        if a <= h <= b:
            return u + (v - u) * (h - a) / (b - a)
    return 0.0 if h == 0 else None


def _hidro_media(desde, hasta):
    """Media (MW) de la hidráulica del Cenace en tiempo real (medias horas de serie_cenace.json) en [desde, hasta); None si falta
    más del 10 % de las medias horas."""
    pts = (_leer_json_lab("serie_cenace.json") or {}).get("puntos") or {}
    a, b = desde.strftime("%Y-%m-%dT%H:%M"), hasta.strftime("%Y-%m-%dT%H:%M")
    v = [float(x["h"]) for k, x in pts.items() if a <= k < b and isinstance((x or {}).get("h"), (int, float))]
    n = (hasta - desde).total_seconds() / 1800.0
    return sum(v) / len(v) if n > 0 and len(v) >= 0.9 * n else None


def _otras_tope(mw):
    return int(max(500.0, min(2200.0, round(mw / 10.0) * 10)))     # mismo redondeo y tope que robot.py


def _otras_madrugada(P, ctx, mod, calcular):
    """Común a otras_ayer_cerrado y otras_24h_rodante: solo de 00:00 a 11:59 y mientras el Cenace de hoy tenga < 12 h (cuando el
    robot usa el último día completo publicado); en las demás corridas, o si falta un dato, = titular."""
    ts = mod.get("_ts")
    if not ts or not isinstance(P.get("other"), (int, float)):
        return None
    t = _ts_dt(ts).replace(tzinfo=None); o0 = P["other"]
    igual = (P, ctx, {"other": o0, "aplicado": False})
    if t.hour >= 12:
        return igual
    cero = t.replace(hour=0, minute=0, second=0, microsecond=0)
    hoy = _acum_cenace(cero.date().isoformat(), t.hour + t.minute / 60.0 + 1.5)
    ayer = _acum_cenace((cero - timedelta(days=1)).date().isoformat())
    h = hoy[-1][0] if hoy else 0.0
    if h >= 12 or not ayer or ayer[-1][0] < 23.0:
        return igual
    mw = calcular(cero, h, hoy, ayer)
    if mw is None:
        return igual
    P["other"] = _otras_tope(mw)
    return P, ctx, {"other": P["other"], "aplicado": True, "other_titular": round(float(o0)), "horas_hoy": h}


def c_otras_ayer_cerrado(P, ctx, mod):
    """Líder de Mazar 16 dic ('otras_ayer_cerrado'): de 00:00 a 11:59, las 'otras' hidroeléctricas = media de AYER en tiempo real
    (hidráulica − Coca Codo − Paute − Sopladora − Mazar, Cenace) si ayer tiene ≥ 23 h medidas, en vez del último día completo
    del informe diario (hasta 3 días atrás). Las dos series del Cenace no se mezclan: todo sale de la de tiempo real."""
    def f(cero, h, hoy, ayer):
        hid = _hidro_media(cero - timedelta(days=1), cero - timedelta(hours=24.0 - ayer[-1][0]))
        return None if hid is None else hid - _mwh_hasta(ayer, ayer[-1][0], _COMPLEJO_COCA) / ayer[-1][0]
    return _otras_madrugada(P, ctx, mod, f)


def c_otras_24h_rodante(P, ctx, mod):
    """Investigador 16 dic ('otras_24h_rodante'): como otras_ayer_cerrado, pero con las últimas 24 h medidas (lo de hoy más lo de
    ayer desde esa misma hora), para ver antes un cambio como el de Minas San Francisco (270 → 158 → 102 MW)."""
    def f(cero, h, hoy, ayer):
        ha = ayer[-1][0]
        h1 = _hidro_media(cero - timedelta(days=1) + timedelta(hours=h), cero - timedelta(hours=24.0 - ha))
        h2 = _hidro_media(cero, cero + timedelta(hours=h)) if h > 0 else 0.0
        e1 = _mwh_hasta(ayer, h, _COMPLEJO_COCA)
        if h1 is None or h2 is None or e1 is None:
            return None
        e = _mwh_hasta(ayer, ha, _COMPLEJO_COCA) - e1 + (_mwh_hasta(hoy, h, _COMPLEJO_COCA) if h > 0 else 0.0)
        return (h1 * (ha - h) + h2 * h - e) / ha
    return _otras_madrugada(P, ctx, mod, f)


_MBF_MW, _MBF_H, _MBF_Q = 130.0, 20.0, 140.0   # retador 16 dic: umbral MW, horas de las últimas 24 y MW del bloque. CONGELADO 2026-12-16


def c_mazar_bloque_fijo(P, ctx, mod):
    """Retador de Mazar 16 dic ('mazar_bloque_fijo'): si Mazar (Cenace) generó ≥ 130 MW en ≥ 20 de las últimas 24 h medidas y sigue
    encendido en el último tramo, se supone 140 MW hasta la medianoche y, el día calendario siguiente, el promedio entre 140 MW y lo
    del titular. El día 0 del simulador son las próximas 24 h: se reparte por horas. Vía memoria con _fijar_mazar. Si no, = titular."""
    ts = mod.get("_ts"); qt = mod.get("_tit_qt15_media"); k_mw = _kmz(ctx, mod)
    if not ts or not qt or len(qt) < 2 or not k_mw:
        return None
    sin_cambio = (P, ctx, {"memoria": list(ctx.get("memoria") or []), "dias_objetivo": []})
    t = _ts_dt(ts).replace(tzinfo=None); cero = t.replace(hour=0, minute=0, second=0, microsecond=0)
    h_corr = t.hour + t.minute / 60.0
    tramos = []                                                # (inicio, fin, MW) en horas desde las 00:00 de hoy
    for des, pts in ((-24.0, _acum_cenace((cero - timedelta(days=1)).date().isoformat())),
                     (0.0, _acum_cenace(cero.date().isoformat(), h_corr + 1.5))):
        a, u = 0.0, 0.0
        for b, x in pts:
            v = float(x.get("Mazar") or 0)
            tramos.append((des + a, des + b, (v - u) / (b - a))); a, u = b, v
    if not tramos or h_corr - tramos[-1][1] > 3.0:             # sin Cenace reciente no se supone nada
        return sin_cambio
    fin = tramos[-1][1]
    horas = sum(max(0.0, b - max(a, fin - 24.0)) for a, b, mw in tramos if mw >= _MBF_MW)
    info = {"horas_bloque_24h": round(horas, 1), "ultimo_tramo_mw": round(tramos[-1][2], 1)}
    if horas < _MBF_H or tramos[-1][2] < _MBF_MW:
        return P, ctx, dict(info, memoria=list(ctx.get("memoria") or []), dias_objetivo=[])
    resto = 24.0 - h_corr
    tit = [float(q) * k_mw for q in qt[:2]]                    # MW medios de Mazar del titular en los días 0 y 1 del simulador
    obj = {0: _MBF_Q * resto + (24.0 - resto) * (_MBF_Q + tit[0]) / 2.0,
           1: resto * (_MBF_Q + tit[1]) / 2.0 + (24.0 - resto) * tit[1]}
    r = _fijar_mazar(ctx, mod, obj)
    if not r:
        return None
    m, det = r
    return P, ctx, dict(info, memoria=m, dias_objetivo=det)


_cand_3nov("otras_ayer_cerrado", c_otras_ayer_cerrado, "Otras hidroeléctricas de madrugada = las de ayer en tiempo real (00–11 h)",
           "Líder de Mazar 16 dic: con menos de 12 h de datos del día, el robot carga las 'otras' del último día completo del informe diario "
           "del Cenace (hasta 3 días atrás); el 15 dic cargó 1.760 MW y fueron ~1.560–1.590, parte de los +0,87 m de error. Aquí, ayer en "
           "tiempo real (≥ 23 h). Retroprueba del auditor contra las 24 h siguientes (35 días, 11 nov–15 dic, 503 corridas de 00 a 11 h, con "
           "los datos de cada hora): error de 'otras' 98 → 76 MW y gana 22 de 35 días (sin el 15 dic, el caso de la idea: 96 → 75, 21 de "
           "34). La ventaja viene de noviembre: desde el 5 dic y sin el 15 no gana (47 → 49 MW, 5 de 10 días). Distinto de "
           "otras_residuo_cenace_3d, que mezcla el informe diario (hidráulica 160–325 MW mayor) con la generación por central. En las corridas "
           "de 12 a 23 h = titular. Leerla en las corridas de 00 a 11 h. CONGELADO 2026-12-16. Espera +2 % a 1 día(s) (el líder: +3).",
           origen=_OR_C16D)
_cand_3nov("otras_24h_rodante", c_otras_24h_rodante, "Otras hidroeléctricas de madrugada = últimas 24 h medidas (00–11 h)",
           "Investigador 16 dic (error de +0,87 m de la corrida del 15 dic 05:00): igual que otras_ayer_cerrado pero con las últimas 24 h "
           "medidas, que ven antes una caída como la de Minas San Francisco. Retroprueba del auditor (35 días, 503 corridas): error de "
           "'otras' 98 → 67 MW, gana 22 de 35 días; sin el 15 dic (de él salió la idea) 96 → 66 (21 de 34) y desde el 5 dic 47 → 44 (5 de "
           "10). Casi gemela de otras_ayer_cerrado: no contarlas como dos pruebas independientes. En las corridas de 12 a 23 h = titular. CONGELADO 2026-12-16. Espera "
           "+2 % a 1 día(s).", origen=_OR_C16D + " (investigador)")
_cand_3nov("mazar_bloque_fijo", c_mazar_bloque_fijo, "Mazar en bloque continuo: 140 MW hasta medianoche y la mitad del cambio al día siguiente",
           "Retador de Mazar 16 dic: Mazar lleva encendido sin pausa a ~140 MW desde las 07:30 del 15 dic (unos 118 m³/s: ~1 m por día con la "
           "entrada de hoy) y el titular carga 1.891 MWh. Si ≥ 130 MW en ≥ 20 de las últimas 24 h y sigue encendido: 140 MW hasta la "
           "medianoche y al día siguiente el promedio con el titular. Distinto de mazar_noche_dia0 (retirado: ≥ 60 MW de madrugada × 24 h "
           "cada día): solo actúa con un bloque continuo. Umbral sacado de UN caso (sesgo de selección declarado): el 15–16 dic no cuentan "
           "como prueba. Desde el 5 nov solo se cumplió otro día, el 12 nov a las 08–09 h, y falló: Mazar bajó a ~70 MW enseguida. Si el "
           "titular ya carga más de 140 MW, lo baja. _fijar_mazar suma ~0,1 m de más por día con el autoajuste en 0,8. CONGELADO 2026-12-16. Espera +2 % a 1 día(s); "
           "actúa pocos días.", origen=_OR_C16D + " (retador)")


# ───────────── Ideas de los cerebros del 17 dic (auditor 17 dic; aprobación permanente de Luis, 7 nov) ─────────────
_OR_C17D = "cerebro 2026-12-17"
_DAA_F = 0.65   # líder de Mazar 17 dic: domingo ÷ media de los 3 laborables previos (Celec, cota ≥ 2.124 m). CONGELADO 2026-12-17


def c_domingo_agua_alta(P, ctx, mod):
    """Líder de Mazar 17 dic ('domingo_agua_alta'): con la cota de la corrida ≥ 2.124 m, los domingos de los días 0–7 Mazar turbina
    0,65 × la media Celec de los 3 últimos laborables publicados (sin feriado ni corte, hasta 12 días atrás), en vez de lo que deje el
    despacho del titular. Ni piso ni cero. Sábados, feriados entre semana y cota < 2.124 m = titular. Vía memoria con _fijar_mazar."""
    ts = mod.get("_ts")
    if not ts:
        return None
    cota = float(ctx.get("cota") or 0)
    dias = [k for k in range(8) if _es_domingo_futuro(ctx, k)]
    info = {"cota": round(cota, 2), "umbral_cota": _SAA_COTA}
    sin_cambio = (P, ctx, dict(info, memoria=list(ctx.get("memoria") or []), dias_objetivo=[]))
    if cota < _SAA_COTA or not dias:
        return sin_cambio
    manual = (_leer_json_lab("datos.json") or {}).get("manual") or {}
    lab = _laborales_previos(_ts_dt(ts).date().isoformat(), manual, 3)
    if len(lab) < 3:
        return sin_cambio
    mwh = _DAA_F * sum(float(x["maz"]) for _, x in lab) / 3.0
    r = _fijar_mazar(ctx, mod, {k: mwh for k in dias})
    if not r:
        return None
    m, det = r
    return P, ctx, dict(info, memoria=m, mwh_domingo=round(mwh, 1), laborables=[d for d, _ in lab], dias_objetivo=det)


def c_finde_agua_alta(P, ctx, mod):
    """Líder de Mazar 17 dic (combinación): sabado_agua_alta + domingo_agua_alta. Tocan días distintos: no se pisan."""
    return _combinar(P, ctx, mod, c_sabado_agua_alta, c_domingo_agua_alta)


def c_balance3_pht_coca_dia2(P, ctx, mod):
    """Gemini Neon 17 dic (combo de doble horizonte): las piezas de balance_3_laborales y pht_mitad_coca_dia2. Primero el patrón semanal
    histórico, para que el balance quite a los 3 laborables el MISMO patrón con que se simula (revisor 17 dic); después el balance, el
    error reciente a media fuerza y el Coca real desde el día 2. Estricta: si falta una pieza, no corre."""
    return _combinar(P, ctx, mod, c_patron_historico, c_balance_3_laborales, c_corrige_tendencia_mitad, _coca_real_desde_dia2)


F_REPARTO_DIA = os.path.join(DIR, "reparto_amaluza_dia.json")


def _registrar_reparto_amaluza_dia(ts, par, log=print):
    """reparto_amaluza_dia (líder de Mazar 17 dic; solo registro): por cada día cerrado del Celec, (a) salida de Mazar por balance =
    entrada − cambio de volumen de Mazar; (b) salida que da el modelo con el complejo Paute y la entrada REALES de ese día
    (qt = (Paute − kms·β·q) ÷ (kmz + kms), como simular_py); faltante = a − b. Junto a él, el cambio de volumen de Amaluza (m³/s) y el
    máximo de Sopladora (MW, Cenace). Separa el error de energía del de reparto. Reparo del retador: es balance de masa, no causa (la
    correlación con Amaluza es en parte identidad). Decía también que se cancela en dos días: los datos no lo muestran (revisor 17 dic:
    autocorrelación +0,06; es ruido casi independiente de un día a otro, se promedia pero no se compensa). Se guarda la media de 2 días."""
    cel = _leer_json_lab(F_CELEC_DIA) or {}
    a, b = float(par["curva_mazar"]["a"]), float(par["curva_mazar"]["b"]); eta = float(par["eficiencia_mazar"])
    kms, beta = float(par["k_molino_sopladora"]), float(par["beta_cuenca_intermedia"]); am_par = par["amaluza"]
    vol = lambda c: a * (c - 2115.0) + b * (c - 2115.0) ** 2 / 2                                   # hm³
    piso = float(am_par["piso"]); aa, ab = (float(x) for x in am_par["area"])
    vam = lambda h: 0.0 if h <= piso else aa * (h - piso) + ab * ((h - 1971.0) ** 2 - (piso - 1971.0) ** 2) / 2   # = robot._vol_amaluza
    hoy = str(ts)[:10]
    ks = [d for d in sorted(cel) if d < hoy and all(isinstance((cel[d] or {}).get(x), (int, float)) for x in ("c", "q", "maz", "mol", "sop", "am"))]
    previo = {f.get("dia"): f for f in (_leer(F_REPARTO_DIA, {}) or {}).get("dias") or []}
    filas = []
    for d0, d1 in list(zip(ks, ks[1:]))[-120:]:
        if (datetime.fromisoformat(d1) - datetime.fromisoformat(d0)).days != 1:
            continue
        x0, x1 = cel[d0], cel[d1]
        cm, amm = (float(x0["c"]) + float(x1["c"])) / 2, (float(x0["am"]) + float(x1["am"])) / 2
        q, paute = float(x1["q"]), (float(x1["maz"]) + float(x1["mol"]) + float(x1["sop"])) / 24.0
        kmz = 0.00981 * eta * max(20.0, cm - amm)
        sal = q - (vol(float(x1["c"])) - vol(float(x0["c"]))) / 0.0864
        mod_q = max(0.0, (paute - kms * beta * q) / (kmz + kms))
        sop = (previo.get(d1) or {}).get("sopladora_max_mw")           # el Cenace por hora solo guarda ~4 días: lo ya visto no se pierde
        u = [(0.0, 0.0)] + [(h, float(x.get("Sopladora") or 0)) for h, x in _acum_cenace(d1)]
        mw = [(v1 - v0) / (h1 - h0) for (h0, v0), (h1, v1) in zip(u, u[1:]) if h1 - h0 >= 0.5]
        if mw: sop = max([round(max(mw))] + ([sop] if isinstance(sop, (int, float)) else []))
        # cerebro 24 dic: cota de Amaluza al empezar el día (= la del parte Celec del día anterior, que es la del cierre) y MW medio de
        # Mazar de 00 a 06 h (Cenace por hora; solo se guarda ~4 días, así que lo ya visto se conserva como sopladora_max_mw)
        maz06 = (previo.get(d1) or {}).get("mazar_00a06_mw")
        p06 = [(h, float(x.get("Mazar"))) for h, x in _acum_cenace(d1, h_max=6.0) if h >= 4.5 and isinstance(x.get("Mazar"), (int, float))]
        if p06: maz06 = round(p06[-1][1] / p06[-1][0], 1)
        filas.append({"dia": d1, "paute_mw": round(paute, 1), "q": round(q, 1), "am": round(float(x1["am"]), 2), "salida_balance": round(sal, 1),
                      "salida_modelo": round(mod_q, 1), "faltante": round(sal - mod_q, 1),
                      "amaluza_m3s": round((vam(float(x1["am"])) - vam(float(x0["am"]))) / 0.0864, 1), "sopladora_max_mw": sop,
                      "am_00h": round(float(x0["am"]), 2), "mazar_00a06_mw": maz06})
    for f0, f1 in zip(filas, filas[1:]):
        if (datetime.fromisoformat(f1["dia"]) - datetime.fromisoformat(f0["dia"])).days == 1:
            f1["faltante_2d"] = round((f0["faltante"] + f1["faltante"]) / 2, 1)
    def _res(v):
        if len(v) < 5: return None
        x, y = [f["amaluza_m3s"] for f in v], [f["faltante"] for f in v]; mx, my = statistics.mean(x), statistics.mean(y)
        sx = sum((i - mx) ** 2 for i in x); sy = sum((j - my) ** 2 for j in y)
        dos = [f["faltante_2d"] for f in v if "faltante_2d" in f]
        am0 = sorted(f["am_00h"] for f in v); corte = am0[len(am0) // 2]   # cerebro 24 dic: ¿crece el faltante con Amaluza alta?
        alta, baja = [f["faltante"] for f in v if f["am_00h"] >= corte], [f["faltante"] for f in v if f["am_00h"] < corte]
        return {"amaluza_00h_corte_m": corte, "faltante_medio_amaluza_alta": round(statistics.mean(alta), 1) if alta else None,
                "faltante_medio_amaluza_baja": round(statistics.mean(baja), 1) if baja else None, "dias": len(v), "faltante_medio": round(my, 1), "faltante_abs_medio": round(statistics.mean(abs(j) for j in y), 1),
                "faltante_2d_abs_medio": round(statistics.mean(abs(j) for j in dos), 1) if dos else None,
                "sin_amaluza_abs_medio": round(statistics.mean(abs(j - i) for i, j in zip(x, y)), 1),
                "correlacion_con_amaluza": round(sum((i - mx) * (j - my) for i, j in zip(x, y)) / math.sqrt(sx * sy), 2) if sx > 0 and sy > 0 else None}
    out = {"actualizado": ts, "que_es": "Salida de Mazar por balance menos la del modelo con complejo y entrada reales (m³/s), junto al cambio "
           "de Amaluza. Solo registro (líder de Mazar 17 dic). Es balance de masa, no causa: ruido casi independiente de un día a otro. "
           "faltante_2d = media de 2 días. am_00h = cota de Amaluza al empezar el día (parte Celec del día anterior); mazar_00a06_mw = "
           "MW medio de Mazar de 00 h a la última hora medida ≤ 6 h, normalmente 4,5–5,5 h (Cenace; cerebro 24 dic). El corte alta/baja de "
           "Amaluza es descriptivo (en parte identidad con amaluza_m3s), no una prueba.", "resumen_30d": _res(filas[-30:]), "resumen_120d": _res(filas), "dias": filas}
    _escribir(F_REPARTO_DIA, out, compacto=True)
    log(f"Laboratorio: reparto_amaluza_dia (30 días): {out['resumen_30d']}")


_cand_3nov("domingo_agua_alta", c_domingo_agua_alta, "Domingo con la cota alta (≥ 2.124 m): Mazar = 65 % de la media de 3 laborables",
           "Líder de Mazar 17 dic: el titular carga el domingo 20 dic casi como un laborable (2.430 MWh en la corrida de las 05:00). Con cota ≥ 2.124 m, domingo de los días 0–7 = 0,65 × la media Celec de los 3 últimos laborables. Comprobación del "
           "auditor (170 domingos 2023–2026 con esa cota): total del domingo ÷ total laborable 0,62 (mediana 0,54); error medio del MWh 740 "
           "con 0,65, 713 con 0,50 y 1.073 con 1,00 (la media entera); suponer 0 daba 1.191. El líder contó 83 domingos y 0,65: se deja su "
           "factor (minimiza el sesgo, no el error medio). Con la anticipación real el error sube a 768 a 4 días y 802 a 7, y la razón es inestable "
           "(mediana 0,38 en 2025 y 0,63 en 2026). Los tres domingos recientes con esa cota dieron 0–42 % de la media (1 nov, 8 nov y 13 dic): "
           "si sigue así, 0,65 se queda alto. Reparo de Gemini Neon: sube la cota cuando el titular ya va optimista a 1–3 días (+0,45 m a 1 día), y su "
           "pariente finde_mazar_minimo_caudal_alto pierde (−12 % a 1 día); por eso se mide solo. Distinto de domingo_mazar_minimo "
           "(retirado: piso). A 1 día solo cuentan las corridas del domingo. CONGELADO 2026-12-17. Espera +1 % a 3 día(s) (el líder: +2).",
           origen=_OR_C17D)
_cand_3nov("finde_agua_alta", c_finde_agua_alta, "Fin de semana con la cota alta: sábado 79 % y domingo 65 % de la media de 3 laborables",
           "Líder de Mazar 17 dic (combinación que da por válida): sabado_agua_alta + domingo_agua_alta; tocan días distintos. Las dos suben la "
           "cota si el titular carga más que eso y la bajan si carga menos. No es prueba independiente de sus piezas. CONGELADO 2026-12-17. "
           "Espera +1 % a 3 día(s) y +2 % a 7.", origen=_OR_C17D)
_cand_3nov("balance3_pht_coca_dia2", c_balance3_pht_coca_dia2, "Balance de 3 laborales + patrón histórico + error reciente + Coca real desde el día 2",
           "Gemini Neon 17 dic (segunda revisión; 'combo de doble horizonte'): balance_3_laborales (+6,4 % a 1 día, +11,9 % a 7, +2,6 % a 14) y "
           "pht_mitad_coca_dia2 (+6,1 %, +13,0 % y +16,5 %) van adelante en todos los plazos del marcador del 17 dic (a 1 día, "
           "solo 8 días medidos: 'empate'); juntas atacarían el optimismo a "
           "1–3 días y el pesimismo a 7–14. Ojo: elegidas mirando el marcador (sesgo de selección) y las dos tocan la demanda o el patrón del "
           "Paute, así que las ganancias no se suman; además el error reciente se mide con el titular sin el cambio del balance: puede corregir dos "
           "veces lo mismo. CONGELADO 2026-12-17. Espera +3 % a 1 día(s) y +8 % a 7.", origen=_OR_C17D + " (Gemini Neon)")


# ---------------------------------------------------------------- cerebros 18 dic (auditor 18 dic)
_OR_C18D = "cerebro 2026-12-18"
_RS_SUBE, _RS_MIN, _RS_LL0, _RS_LL1, _RS_FR = 1.20, 8.0, 8.0, 10.0, 0.25   # líder de Mazar 18 dic. CONGELADO 2026-12-18


def c_rebote_seco_dia0(P, ctx, mod):
    """Líder de Mazar 18 dic ('rebote_seco_dia0'): si el último día cerrado del Celec (de ayer o anteayer) subió ≥ 20 % y ≥ 8 m³/s
    sobre el día anterior, con lluvia del Paute < 8 mm ese día y < 10 mm pronosticada para mañana (registro/paute_pronostico.json
    de HOY, el mismo que usa el robot), la entrada de los días 0–1 = día previo + 25 % del salto (solo baja: mín con el titular).
    Con wPaute a mano o sin el pronóstico de hoy no corre; si no se cumple la condición = titular."""
    ts = mod.get("_ts"); s = ctx.get("serieMazar"); q0 = float(P.get("qMazar") or 0)
    if not ts or not s or len(s) < 3 or q0 <= 0 or P.get("wPaute") != "auto":
        return None
    hoy = _ts_dt(ts).date()
    serie = _q_celec_hasta(hoy.isoformat())
    if len(serie) < 2 or serie[-1][0] < (hoy - timedelta(days=2)).isoformat():
        return None
    (d1, q1), (d2, q2) = serie[-2], serie[-1]
    if (datetime.fromisoformat(d2) - datetime.fromisoformat(d1)).days != 1:
        return None
    pr = _leer_json_lab(F_PAUTE_PRON) or {}
    if str(pr.get("generado") or "")[:10] != hoy.isoformat():
        return None
    por = dict(zip(pr.get("dias") or [], pr.get("lluvia_mm") or []))
    l0, l1 = por.get(d2), por.get((hoy + timedelta(days=1)).isoformat())
    if not isinstance(l0, (int, float)) or not isinstance(l1, (int, float)):
        return None
    meta = q1 + _RS_FR * (q2 - q1)
    info = {"dia_salto": d2, "q_previo": round(q1, 1), "q_salto": round(q2, 1), "lluvia_dia_salto_mm": round(l0, 1),
            "lluvia_manana_mm": round(l1, 1), "meta_m3s": round(meta, 1), "q_hoy_m3s": round(q0, 1)}
    if not (q2 >= _RS_SUBE * q1 and q2 - q1 >= _RS_MIN and l0 < _RS_LL0 and l1 < _RS_LL1):
        return P, ctx, dict(info, aplicado=False)
    nueva = [float(x or 0) for x in s]
    for d in (0, 1):
        nueva[d] = round(min(nueva[d], meta / q0), 4)
    if max(abs(a - float(b or 0)) for a, b in zip(nueva, s)) < 1e-4:
        return P, ctx, dict(info, aplicado=False)
    ctx["serieMazar"] = nueva
    return P, ctx, dict(info, aplicado=True, serieMazar=nueva)


def c_balance3_tend_coca_dia2(P, ctx, mod):
    """Gemini Neon 18 dic (segunda revisión del reporte): balance_3_laborales + tend_mitad_coca_dia2 (error reciente a media fuerza
    + Coca real desde el día 2), SIN el patrón histórico (eso lo distingue de balance3_pht_coca_dia2). Estricta."""
    return _combinar(P, ctx, mod, c_balance_3_laborales, c_corrige_tendencia_mitad, _coca_real_desde_dia2)


_cand_3nov("rebote_seco_dia0", c_rebote_seco_dia0, "Rebote seco de la entrada: días 0–1 = día previo + 25 % del salto",
           "Líder de Mazar 18 dic: dos de dos rebotes secos se deshicieron (65→96→58 y 43→55→45 m³/s); el 17 dic el titular cargó 55 y "
           "entraron 45 (≈ +0,17 m del error de +0,33 m a 1 día). Las crecidas que se sostuvieron (4–6 dic) traían 19–27 mm, que esta "
           "condición deja fuera. Reparo de Gemini Neon: 5 umbrales sacados de solo 2 casos (sobreajuste); por eso se congelan tal cual y "
           "se mide solo, y actúa pocos días (la mayoría de corridas = titular). Lluvia 'del día' = la del archivo del robot (Open-Meteo "
           "de días pasados), no estaciones. CONGELADO 2026-12-18. Espera +1 % a 1 día(s) (el líder: +2).", origen=_OR_C18D)
_cand_3nov("balance3_tend_coca_dia2", c_balance3_tend_coca_dia2, "Balance de 3 laborales + error reciente a media fuerza + Coca real desde el día 2",
           "Gemini Neon 18 dic (segunda revisión del reporte de Mazar): balance_3_laborales (+10,1 % a 1 día, +12,6 % a 7, +4,1 % a 14 en "
           "el marcador del 18 dic) y tend_mitad_coca_dia2 (+1,5 %, +14,0 %, +19,0 %) van adelante en todos los plazos; juntas atacarían el "
           "optimismo a 1–3 días y el pesimismo a 7–14. Diferencia con balance3_pht_coca_dia2 (17 dic): sin el patrón semanal histórico. "
           "Ojo: elegidas mirando el marcador (sesgo de selección); contra el titular actual balance_3_laborales pierde 7,8 % a 3 días; el error "
           "reciente se mide con el titular sin el balance (puede corregir dos veces lo mismo). CONGELADO 2026-12-18. Espera +2 % a 1 día(s) y "
           "+6 % a 7.", origen=_OR_C18D + " (Gemini Neon)")


F_MOLINO_VIVO = os.path.join(DIR, "molino_vivo_24h.json")
_MV_P90, _MV_Q = 6340.0, 60.0   # p90 del exceso diario (Molino+Sopladora − mediana de 30 días, Celec, 90 días al 17 dic); entrada < 60. CONGELADO 2026-12-18


def _registrar_molino_vivo_24h(ts, log=print):
    """molino_vivo_24h (investigador 18 dic; solo registro): energía de Molino + Sopladora de las últimas 24 h (Cenace por central,
    registro/generacion.json: lo de hoy hasta la hora h + lo de ayer después de h) menos la mediana de los 30 últimos días cerrados
    del Celec (mol + sop), junto con la entrada del último día cerrado. Hipótesis: con exceso > p90 (6.340 MWh, congelado) y entrada
    < 60 m³/s, la salida de Mazar del día siguiente supera la del modelo (desglose_7d.json del titular, día 1, mazar_mwh_aprox).
    Una fila por día: la primera corrida desde las 05:00 (la del desglose); se completa con el MWh real del Celec cuando llega."""
    t = _ts_dt(ts); hoy = t.date().isoformat()
    R = _leer(F_MOLINO_VIVO, {}) or {}
    filas = {f["dia"]: f for f in (R.get("dias") or []) if isinstance(f, dict) and f.get("dia")}
    cel = _leer_json_lab(F_CELEC_DIA) or {}
    if hoy not in filas and t.hour >= 5:
        pl = (_leer_json_lab(os.path.join("registro", "generacion.json")) or {}).get("plantas") or {}
        ayer = (t.date() - timedelta(days=1)).isoformat()
        mp = lambda e: float(e.get("Paute") or 0) + float(e.get("Sopladora") or 0)
        th, ya = pl.get(hoy) or [], pl.get(ayer) or []
        if th and ya:
            h, eh = th[-1]
            ant = [x for x in ya if float(x[0]) <= float(h)]
            hy, ey = ya[-1]
            if float(hy) >= 23.0 and ant:
                e24 = mp(eh) + (mp(ey) - mp(ant[-1][1])) * (24.0 - float(h)) / max(0.5, float(hy) - float(ant[-1][0]))
                v = [float(cel[d]["mol"]) + float(cel[d]["sop"]) for d in sorted(cel) if d < hoy
                     and all(isinstance((cel[d] or {}).get(k), (int, float)) for k in ("mol", "sop"))][-30:]
                qs = _q_celec_hasta(hoy)
                if len(v) >= 20 and qs:
                    med = statistics.median(v); ex = e24 - med
                    d7 = ((_leer_json_lab(os.path.join(DIR, "desglose_7d.json")) or {}).get(hoy)) or {}
                    man = (t.date() + timedelta(days=1)).isoformat()
                    mod1 = next((x.get("mazar_mwh_aprox") for x in d7.get("dias") or [] if x.get("fecha") == man), None)
                    filas[hoy] = {"dia": hoy, "ts": ts, "horas_hoy": float(h), "e24_mwh": round(e24), "mediana30_mwh": round(med),
                                  "exceso_mwh": round(ex), "q_cerrado": round(qs[-1][1], 1), "dia_q": qs[-1][0],
                                  "senal": bool(ex > _MV_P90 and qs[-1][1] < _MV_Q), "maz_modelo_dia1_mwh": mod1}
    for f in filas.values():
        man = (datetime.fromisoformat(f["dia"]).date() + timedelta(days=1)).isoformat()
        if not isinstance(f.get("maz_modelo_dia1_mwh"), (int, float)):   # revisor: si la fila se escribió antes del desglose del día
            d7 = ((_leer_json_lab(os.path.join(DIR, "desglose_7d.json")) or {}).get(f["dia"])) or {}
            f["maz_modelo_dia1_mwh"] = next((x.get("mazar_mwh_aprox") for x in d7.get("dias") or [] if x.get("fecha") == man), None)
        x = (cel.get(man) or {}).get("maz")
        if isinstance(x, (int, float)):
            f["maz_real_dia1_mwh"] = round(float(x), 1)
            if isinstance(f.get("maz_modelo_dia1_mwh"), (int, float)):
                f["faltante_mwh"] = round(float(x) - float(f["maz_modelo_dia1_mwh"]))
    L = sorted(filas.values(), key=lambda f: f["dia"])[-120:]
    res = {}
    for nom, sel in (("con_senal", True), ("sin_senal", False)):
        z = [f["faltante_mwh"] for f in L if f.get("senal") is sel and isinstance(f.get("faltante_mwh"), (int, float))]
        if z: res[nom] = {"dias": len(z), "faltante_medio_mwh": round(statistics.mean(z)), "faltante_mediano_mwh": round(statistics.median(z))}
    _escribir(F_MOLINO_VIVO, {"actualizado": ts, "congelado": "2026-12-18", "p90_mwh": _MV_P90, "q_max": _MV_Q,
                              "que_es": "Molino+Sopladora de las últimas 24 h (Cenace) menos su mediana de 30 días (Celec), con la entrada del "
                              "último día cerrado; faltante = MWh real de Mazar del día siguiente − el del modelo (día 1 del desglose de las 05 h). "
                              "Solo registro (investigador 18 dic). Hipótesis: con señal el faltante es positivo. Leer con ≥ 5 días con señal. Ojo (revisor): "
                              "las 24 h son del Cenace y la mediana y el p90 del Celec; el 17 dic el Cenace dio 3 % menos (20.392 contra 21.068 MWh), "
                              "así que la señal sale algo menos de lo que daría una sola fuente.",
                              "resumen": res, "dias": L}, compacto=True)
    log(f"Laboratorio: molino_vivo_24h: {len(L)} días; {res}")


# ---------------------------------------------------------------- Cerebros 19 dic (aprobación permanente de Luis, 7 nov)
_OR_C19D = "cerebro 2026-12-19"
_EFIC_076 = 0.76   # CONGELADO 2026-12-19: 27,5 MWh por m³/s·día a 2.126,6 m (Celec diario) en vez de ~30,1 con 0,84


def c_eficiencia_mazar_076(P, ctx, mod):
    """Idea 'kmz_27_5' del líder de Mazar (19 dic), ajustada con el reparo del retador y de Gemini Neon: en vez de una conversión
    fija de 27,5 MWh por m³/s·día (que no cambia con la altura de caída), la eficiencia de Mazar del motor pasa de la calibrada
    (~0,84) a 0,76 (congelado), así la conversión sigue dependiendo de la cota (kmz = 0,00981 · eta · (cota − Amaluza)). Solo en la
    copia de los parámetros que usa la simulación de este candidato (ctx["_par"])."""
    par = mod.get("_par")
    if not par or not isinstance(par.get("eficiencia_mazar"), (int, float)):
        return None
    par2 = dict(ctx.get("_par") or par); par2["eficiencia_mazar"] = _EFIC_076
    ctx["_par"] = par2
    return P, ctx, {"eficiencia_mazar": _EFIC_076, "eficiencia_titular": round(float(par["eficiencia_mazar"]), 4)}


def c_efic076_sin_autoajuste(P, ctx, mod):
    """Combinación del líder 19 dic (kmz + autoajuste): eficiencia 0,76 + sin autoajuste. El retador mostró que en los próximos
    14 días la pieza 'autoajuste_lejos_critica' (autoajuste = 1 con la cota ≥ 2.122 m) sería idéntica a quitar el autoajuste, así
    que se usa c_sin_autoajuste (autoajuste = 1). Estricta."""
    return _combinar(P, ctx, mod, c_eficiencia_mazar_076, c_sin_autoajuste)


_cand_3nov("eficiencia_mazar_076", c_eficiencia_mazar_076, "Eficiencia de Mazar 0,76 (más agua por cada MWh, según la cota)",
           "Líder de Mazar 19 dic ('kmz_27_5'): con el Celec diario (entrada, cota, MWh) Mazar convierte ~27,5 MWh por m³/s·día y el "
           "motor ~30,1 a 2.126,6 m: falta ~0,11 m/día de bajada con Mazar alto. Reparo del retador y de Gemini Neon: una constante no "
           "sirve cerca de 2.116 m, así que se baja la eficiencia (0,84 → 0,76, congelado) y la conversión sigue con la altura. Se "
           "parece a conversion_cota_baja (solo bajo 2.125 m, resta a la entrada) pero actúa en todas las cotas y en el turbinado. "
           "Riesgo: más pesimista a 7–14 días, donde el titular ya es pesimista (sesgo −2,2 m a 7 d). En el motor Mazar comparte "
           "el turbinado con Molino y Sopladora, así que el efecto es menor que el del líder (prueba 19 dic 14:00: −1 cm a 1 día, −6 cm a "
           "14). CONGELADO 2026-12-19. Espera +1 % a 1 día(s) (el líder: +5).", origen=_OR_C19D)
_cand_3nov("efic076_sin_autoajuste", c_efic076_sin_autoajuste, "Eficiencia de Mazar 0,76 + sin autoajuste",
           "Combinación del líder de Mazar 19 dic: el autoajuste podría estar tapando el mismo faltante de conversión y sumarlos lo "
           "contaría dos veces; con el autoajuste en 1 se mide la conversión sola. La pieza 'autoajuste_lejos_critica' no entra: el "
           "retador mostró que en 14 días la cota no baja de 2.122 m y sería igual a sin_autoajuste (ya medido y retirado). Gemini Neon "
           "sugirió cruzarla con sin_autoajuste_coca_real. CONGELADO 2026-12-19. Espera +2 % a 1 día(s).", origen=_OR_C19D)


F_PROMESA_MOD = os.path.join(DIR, "promesa_lluvia_moderada.json")
_PLM_MIN, _PLM_MAX, _PLM_Q3 = 30.0, 60.0, 50.0   # mm en el Paute días 1–3 y media Celec de 3 días cerrados (m³/s). CONGELADO 2026-12-19


def _registrar_promesa_lluvia_moderada(ts, log=print):
    """promesa_lluvia_moderada (líder de Mazar 19 dic; solo registro): días en que el pronóstico del Paute de ESTA corrida promete
    30–60 mm en los días 1–3 y la media Celec de los 3 últimos días cerrados es < 50 m³/s (lluvia moderada tras una recesión). Guarda
    la entrada del titular de los días 1–3 (desglose_7d.json del día, corrida de las 05 h) y la real del Celec cuando llega. Una
    fila por día (todas, con 'senal' True/False), para comparar."""
    t = _ts_dt(ts); hoy = t.date()
    R = _leer(F_PROMESA_MOD, {}) or {}
    filas = {f["dia"]: f for f in (R.get("dias") or []) if isinstance(f, dict) and f.get("dia")}
    cel = _leer_json_lab(F_CELEC_DIA) or {}
    d7 = ((_leer_json_lab(os.path.join(DIR, "desglose_7d.json")) or {}).get(hoy.isoformat())) or {}
    if hoy.isoformat() not in filas and d7.get("dias") and d7.get("ts") == ts:
        pr = _leer_json_lab(F_PAUTE_PRON) or {}
        if str(pr.get("generado") or "")[:10] == hoy.isoformat():
            por = dict(zip(pr.get("dias") or [], pr.get("lluvia_mm") or []))
            ll = [por.get((hoy + timedelta(days=k)).isoformat()) for k in (1, 2, 3)]
            qs = _q_celec_hasta(hoy.isoformat())[-3:]
            if all(isinstance(x, (int, float)) for x in ll) and len(qs) == 3:
                tot = float(sum(ll)); q3 = sum(q for _, q in qs) / 3.0
                tit = {x.get("fecha"): x.get("q_entrada_m3s") for x in d7["dias"] if x.get("dia") in (1, 2, 3)}
                filas[hoy.isoformat()] = {"dia": hoy.isoformat(), "ts": ts, "lluvia_1_3_mm": round(tot, 1), "q_celec_3d": round(q3, 1),
                                          "senal": bool(_PLM_MIN <= tot <= _PLM_MAX and q3 < _PLM_Q3), "q_titular": tit}
    for f in filas.values():
        real = {d: round(float(cel[d]["q"]), 1) for d in (f.get("q_titular") or {})
                if isinstance((cel.get(d) or {}).get("q"), (int, float))}
        f["q_real"] = real
        dif = [real[d] - float(v) for d, v in (f.get("q_titular") or {}).items() if d in real and isinstance(v, (int, float))]
        if len(dif) == 3:
            f["faltante_medio_m3s"] = round(sum(dif) / 3.0, 1)   # real − titular (positivo = llegó más de lo que suponía el titular)
    L = sorted(filas.values(), key=lambda f: f["dia"])[-120:]
    res = {}
    for nom, sel in (("con_senal", True), ("sin_senal", False)):
        z = [f["faltante_medio_m3s"] for f in L if f.get("senal") is sel and isinstance(f.get("faltante_medio_m3s"), (int, float))]
        if z: res[nom] = {"dias": len(z), "faltante_medio_m3s": round(statistics.mean(z), 1), "faltante_mediano_m3s": round(statistics.median(z), 1)}
    _escribir(F_PROMESA_MOD, {"actualizado": ts, "congelado": "2026-12-19", "lluvia_min_mm": _PLM_MIN, "lluvia_max_mm": _PLM_MAX,
                              "q3_max_m3s": _PLM_Q3,
                              "que_es": "Lluvia moderada prometida (30–60 mm en el Paute, días 1–3) tras una recesión (media Celec de 3 días < 50 "
                              "m³/s): entrada del titular de los días 1–3 (corrida de las 05 h) contra la real del Celec. Solo registro (líder de "
                              "Mazar 19 dic; responde al encargo del freno por régimen). Leer con ≥ 5 días con señal.",
                              "resumen": res, "dias": L}, compacto=True)
    log(f"Laboratorio: promesa_lluvia_moderada: {len(L)} días; {res}")


# ───────────── Auditor 20 dic: cerebros 20 dic (aprobación permanente de Luis, 7 nov; revisor Claude independiente) ─────────────
_OR_C20D = "cerebro 2026-12-20"


def c_reparto_patron_coca2_sin_auto(P, ctx, mod):
    """Gemini Neon (segunda revisión del cerebro de Mazar, 20 dic): reparto_amaluza_patron_coca_dia2 + sin_autoajuste_coca_real.
    Las dos traen el río Coca real, pero en formas distintas (desde el día 2 / desde el día 0): se queda la del primero (desde el día 2)
    y del segundo solo la pieza que no se pisa, el autoajuste en 1. Estricta."""
    return _combinar(P, ctx, mod, c_patron_historico, _coca_real_desde_dia2, c_reparto_amaluza_20d, c_sin_autoajuste)


_cand_3nov("reparto_patron_coca2_sin_auto", c_reparto_patron_coca2_sin_auto,
           "Patrón histórico + Coca real desde el día 2 + reparto de Amaluza + sin autoajuste",
           "Gemini Neon 20 dic (revisión del cerebro de Mazar): tras el error de −1,30 m del 19 dic, los que ganan a 1, 7 y 14 días en el "
           "marcador del 20 dic 06:00 son reparto_amaluza_patron_coca_dia2 (+8,9 / +10,1 / +26,2 %) y sin_autoajuste_coca_real (+6,9 / +14,8 / "
           "+12,8 %); propone juntarlos. El Coca real va como en el primero (desde el día 2) y del segundo solo se toma el autoajuste en 1. "
           "Ojo: elegidas mirando el marcador (sesgo de selección); el primero pierde contra el titular actual a 3 días (−26,8 %), y quitar el "
           "autoajuste puede empeorarlo. Hoy, con la cota subiendo, es igual a reparto_amaluza_patron_coca_dia2 (el autoajuste solo multiplica "
           "las bajadas): se separa cuando la cota baje. Distinto de sin_autoajuste_coca_desde_dia2 (sin patrón ni reparto). CONGELADO "
           "2026-12-20. Espera +2 % a 1 día(s) contra el titular.", origen=_OR_C20D + " (Gemini Neon)")


F_COCA_DESPLAZA = os.path.join(DIR, "coca_desplaza_paute.json")
_CDP_MW, _CDP_X = 1000.0, 2.0   # Coca Codo medio de las últimas 6 h (Cenace, MW) y q24 / mediana de 7 días del río Coca. CONGELADO 2026-12-20


def _mw_6h_cenace(planta, t, pl):
    """MW medios de una central en las ~6 h anteriores a la corrida `t` (energía acumulada del Cenace por central, registro/generacion.json),
    solo con horas ≤ la de la corrida; si hoy tiene menos de 6 h, completa con el final de ayer (día cerrado ≥ 23 h)."""
    hoy, ayer = t.date().isoformat(), (t.date() - timedelta(days=1)).isoformat()
    th = [x for x in (pl.get(hoy) or []) if float(x[0]) <= t.hour + t.minute / 60.0]
    ya = pl.get(ayer) or []
    try:
        h, eh = (th[-1][0], float(th[-1][1][planta])) if th else (0.0, 0.0)
        h = float(h)
        if h >= 6.0:
            ant = [x for x in th if float(x[0]) <= h - 6.0]
            h0, e0 = (float(ant[-1][0]), float(ant[-1][1][planta])) if ant else (0.0, 0.0)
            return (eh - e0) / max(0.5, h - h0), h
        if not ya or float(ya[-1][0]) < 23.0:
            return None, h
        hy, ey = float(ya[-1][0]), float(ya[-1][1][planta])
        corte = hy - (6.0 - h)
        ant = [x for x in ya if float(x[0]) <= corte]
        if not ant:
            return None, h
        ha, ea = float(ant[-1][0]), float(ant[-1][1][planta])
        return (eh + ey - ea) / max(0.5, h + hy - ha), h
    except Exception:
        return None, None


def _registrar_coca_desplaza_paute(ts, log=print):
    """coca_desplaza_paute (líder de Mazar 20 dic; solo registro): una fila por día (primera corrida desde las 05 h, la del desglose).
    Señal si Coca Codo promedia ≥ 1.000 MW en las últimas ~6 h (Cenace por central) y el q24 del río Coca es ≥ 2 × su mediana de 7 días
    (registro/coca_rio.json, horas hasta la corrida; no usa la bandera 'crecida' del robot). Guarda el complejo Paute (MW) y el MWh de Mazar
    del titular para los días 0–2 (desglose_7d.json) y, cuando llega el Celec diario, los reales: faltante = real − modelo."""
    t = _ts_dt(ts); hoy = t.date()
    R = _leer(F_COCA_DESPLAZA, {}) or {}
    filas = {f["dia"]: f for f in (R.get("dias") or []) if isinstance(f, dict) and f.get("dia")}
    cel = _leer_json_lab(F_CELEC_DIA) or {}
    pl_hist = (_leer_json_lab(F_GEN_HIST) or {}).get("plantas") or {}   # cerebro 21 dic: Coca Codo real por día (histórico del Cenace)
    d7 = ((_leer_json_lab(os.path.join(DIR, "desglose_7d.json")) or {}).get(hoy.isoformat())) or {}
    if hoy.isoformat() not in filas and t.hour >= 5 and d7.get("dias") and d7.get("ts") == ts:
        pl = (_leer_json_lab(os.path.join("registro", "generacion.json")) or {}).get("plantas") or {}
        mw6, h = _mw_6h_cenace("Coca Codo", t, pl)
        rio = _leer(os.path.join("registro", "coca_rio.json"), {}) or {}
        lim = t.strftime("%Y-%m-%dT%H")
        hs = [k for k in sorted(rio) if k <= lim and isinstance(rio[k], (int, float))]
        v24, v7 = [rio[k] for k in hs[-24:]], [rio[k] for k in hs[-168:]]
        if mw6 is not None and len(v24) >= 15 and len(v7) >= 100:
            q24 = sum(v24) / len(v24); m7 = statistics.median(v7)
            mod = {str(x.get("dia")): {"fecha": x.get("fecha"), "paute_mw": x.get("paute_mw"), "mazar_mwh": x.get("mazar_mwh_aprox"),
                                       "coca_mw": x.get("coca_mw_aprox")} for x in d7["dias"] if x.get("dia") in (0, 1, 2)}
            filas[hoy.isoformat()] = {"dia": hoy.isoformat(), "ts": ts, "coca_mw_6h": round(mw6), "horas_cenace": h, "q24": round(q24, 1),
                                      "mediana7": round(m7, 1), "senal": bool(mw6 >= _CDP_MW and m7 > 0 and q24 >= _CDP_X * m7), "modelo": mod}
    for f in filas.values():
        for k, m in (f.get("modelo") or {}).items():
            x = cel.get(m.get("fecha") or "") or {}
            if all(isinstance(x.get(c), (int, float)) for c in ("maz", "mol", "sop")):
                m["paute_mw_real"] = round((float(x["maz"]) + float(x["mol"]) + float(x["sop"])) / 24.0, 1)
                m["mazar_mwh_real"] = round(float(x["maz"]), 1)
                if isinstance(m.get("paute_mw"), (int, float)): m["faltante_paute_mw"] = round(m["paute_mw_real"] - float(m["paute_mw"]), 1)
                if isinstance(m.get("mazar_mwh"), (int, float)): m["faltante_mazar_mwh"] = round(m["mazar_mwh_real"] - float(m["mazar_mwh"]))
            # Cerebro 21 dic (solo registro): día de la semana y Coca Codo real del Cenace (día cerrado, ≥ 23 h) frente al del titular,
            # para separar cuánto del faltante viene del tope de 1.200 MW del Coca y cuánto del fin de semana.
            if m.get("fecha"):
                try: m["dia_semana"] = datetime.fromisoformat(m["fecha"]).isoweekday()   # 1 = lunes … 7 = domingo
                except Exception: pass
                sp = pl_hist.get(m["fecha"]) or []
                if sp and float(sp[-1][0]) >= 23.0 and isinstance((sp[-1][1] or {}).get("Coca Codo"), (int, float)):
                    m["coca_mw_real"] = round(float(sp[-1][1]["Coca Codo"]) / float(sp[-1][0]))
                    if isinstance(m.get("coca_mw"), (int, float)): m["faltante_coca_mw"] = round(m["coca_mw_real"] - float(m["coca_mw"]))
    L = sorted(filas.values(), key=lambda f: f["dia"])[-120:]
    res = {}
    for nom, sel in (("con_senal", True), ("sin_senal", False)):
        for k in ("0", "1", "2"):
            z = [f["modelo"][k]["faltante_paute_mw"] for f in L if f.get("senal") is sel
                 and isinstance(((f.get("modelo") or {}).get(k) or {}).get("faltante_paute_mw"), (int, float))]
            if z: res.setdefault(nom, {})["dia" + k] = {"dias": len(z), "faltante_paute_medio_mw": round(statistics.mean(z), 1)}
    _escribir(F_COCA_DESPLAZA, {"actualizado": ts, "congelado": "2026-12-20", "coca_mw_min": _CDP_MW, "q24_sobre_mediana7": _CDP_X,
                                "que_es": "Crecida del Coca que desplaza al Paute: con Coca Codo ≥ 1.000 MW (6 h, Cenace) y el río Coca ≥ 2 × su "
                                "mediana de 7 días, complejo Paute y Mazar del titular (días 0–2, desglose de las 05 h) contra lo real del Celec. "
                                "Solo registro (líder de Mazar 20 dic; paute_techo_coca_alto falló 15 de 20 días). Leer con ≥ 5 días con señal. "
                                "Cerebro 21 dic: cada día del modelo lleva dia_semana (1 = lunes) y coca_mw_real / faltante_coca_mw "
                                "(Coca Codo del Cenace, día cerrado, frente al coca_mw del titular).",
                                "resumen": res, "dias": L}, compacto=True)
    log(f"Laboratorio: coca_desplaza_paute: {len(L)} días; {res}")


F_COCA_PRON = os.path.join("registro", "coca_pronostico.json")   # lo escribe robot.py (pronostico()) antes del laboratorio
F_LLUVIA_COCA = os.path.join(DIR, "lluvia_coca_pron.json")


def _registrar_lluvia_coca_pron(ts, log=print):
    """lluvia_coca_pron (investigador 20 dic; solo registro): archivo sin datos del futuro del pronóstico de lluvia de la cuenca del Coca
    (Open-Meteo, media de los 2 puntos del Coca) para los días 0–3, con su hora de emisión: una fila por día (primera corrida desde las
    05 h). Se completa con el Coca Codo (Celec diario no lo trae: Cenace por central, día cerrado) y el MWh de Mazar del día +1. Sirve
    para fijar después, sin mirar el futuro, el tercil alto de la lluvia del día +1 (idea 'lluvia_coca_pron_finde')."""
    t = _ts_dt(ts); hoy = t.date()
    R = _leer(F_LLUVIA_COCA, {}) or {}
    filas = {f["dia"]: f for f in (R.get("dias") or []) if isinstance(f, dict) and f.get("dia")}
    if hoy.isoformat() not in filas and t.hour >= 5:
        pr = _leer_json_lab(F_COCA_PRON) or {}
        if str(pr.get("generado") or "")[:10] == hoy.isoformat():
            por = dict(zip(pr.get("dias") or [], pr.get("lluvia_mm") or []))
            ll = {str(k): por.get((hoy + timedelta(days=k)).isoformat()) for k in range(4)}
            if isinstance(ll["1"], (int, float)):
                filas[hoy.isoformat()] = {"dia": hoy.isoformat(), "ts": ts, "emitido": pr.get("generado"), "lluvia_mm": ll,
                                          "dia_semana_1": (hoy + timedelta(days=1)).isoweekday()}
    cel = _leer_json_lab(F_CELEC_DIA) or {}
    pl = (_leer_json_lab(F_GEN_HIST) or {}).get("plantas") or {}   # revisor: el histórico (generacion.json solo guarda ~4 días)
    for f in filas.values():
        man = (datetime.fromisoformat(f["dia"]).date() + timedelta(days=1)).isoformat()
        x = (cel.get(man) or {}).get("maz")
        if isinstance(x, (int, float)): f["mazar_mwh_real_1"] = round(float(x), 1)
        s = pl.get(man) or []
        if s and float(s[-1][0]) >= 23.0 and isinstance((s[-1][1] or {}).get("Coca Codo"), (int, float)):
            f["coca_mw_real_1"] = round(float(s[-1][1]["Coca Codo"]) / float(s[-1][0]))
    L = sorted(filas.values(), key=lambda f: f["dia"])[-200:]
    _escribir(F_LLUVIA_COCA, {"actualizado": ts, "congelado": "2026-12-20",
                              "que_es": "Pronóstico de lluvia de la cuenca del Coca (días 0–3) tal como estaba en la primera corrida desde las 05 h, "
                              "con Coca Codo (Cenace) y Mazar (Celec) reales del día +1. Solo registro (investigador 20 dic). Con ≥ 30 días se "
                              "fija el tercil alto sin mirar el futuro y se arma el candidato.", "dias": L}, compacto=True)
    log(f"Laboratorio: lluvia_coca_pron: {len(L)} días")


# ───────────── Auditor 21 dic: cerebro de Mazar 21 dic y comité 21 dic (aprobación permanente de Luis, 7 nov) ─────────────
_OR_C21D = "cerebro 2026-12-21"


def c_sab4_sin_mem_pobs5(P, ctx, mod):
    """Líder de Mazar 21 dic ('sab4_sin_mem_pobs5'): sin_mem_paute_obs_5d (sin memoria + Paute observado en los días 1–5) y, en las
    corridas de viernes y sábado, el sábado de Mazar = 68 % del último laborable (sabado_mazar_ficha4). La pieza del sábado va al
    final porque fija el MWh vía memoria (sin_memoria la borraría). Estricta como sin_mem_paute_obs_5d: si la pieza del Paute no
    actúa, no corre; fuera de viernes y sábado es idéntica a sin_mem_paute_obs_5d."""
    return _combinar(P, ctx, mod, c_sin_mem_paute_obs_5d, c_sabado_mazar_ficha4)


CANDIDATOS["sab4_sin_mem_pobs5"] = {"f": c_sab4_sin_mem_pobs5, "promocion": "luis", "origen": _OR_C21D,
    "nombre": "Sábado al 68 % + sin memoria + Paute observado (días 1–5)",
    "hipotesis": "Cerebro 21 dic (líder): combinar las dos piezas que más ganan sin repetir el titular y que tocan cosas distintas "
                 "(calendario frente a memoria y lluvia): sabado_mazar_ficha4 (+6,5 % a 1 día, 117 casos, marcador del 21 dic) y "
                 "sin_mem_paute_obs_5d (+6,3 % a 1 día, 122 casos; −11,8 % a 7 días según Gemini). Reparo del retador: los casos del "
                 "sábado son horas solapadas de un solo sábado (19 dic, con crecida del Coca) y el próximo sábado sigue a Navidad "
                 "(feriado = titular en la pieza del sábado). No se arma el triple con _coca_desvio_25 (empeora −67,6 % a 7 días). "
                 "Espera +3 % a 1 día (el líder prometía +8; prudente)."}


_RL_MM, _RL_X = 8.0, 2.0   # lluvia del último día cerrado ≥ 8 mm y ≥ 2 × la del día anterior. CONGELADO 2026-12-21 (comité)


def c_repunte_lluvia_piso_entrada(P, ctx, mod):
    """leccion_20261221_3 (comité 21 dic, mazar_lluvia_promesa): tras un repunte rápido de lluvia en la cuenca del Paute (lluvia del
    último día cerrado ≥ 8 mm y ≥ 2 × la del día anterior, según registro/paute_pronostico.json de HOY: días pasados = análisis de
    Open-Meteo ya cerrado, sin datos del futuro), la serie del Paute de los días 1–3 no baja del nivel del día 0 (caudal medido de
    hoy): s[d] = máx(titular, s[0]). Solo sube; con wPaute a mano no actúa. Si no se cumple = titular (aplicado = False)."""
    ts = mod.get("_ts"); s = ctx.get("serieMazar")
    if not ts or not s or len(s) < 4:
        return None
    hoy = _ts_dt(ts).date()
    pr = _leer_json_lab(F_PAUTE_PRON) or {}
    if str(pr.get("generado") or "")[:10] != hoy.isoformat():
        return None
    por = dict(zip(pr.get("dias") or [], pr.get("lluvia_mm") or []))
    l1, l2 = por.get((hoy - timedelta(days=1)).isoformat()), por.get((hoy - timedelta(days=2)).isoformat())
    if not isinstance(l1, (int, float)) or not isinstance(l2, (int, float)):
        return None
    info = {"lluvia_ayer_mm": round(float(l1), 1), "lluvia_anteayer_mm": round(float(l2), 1), "umbral_mm": _RL_MM, "umbral_x": _RL_X}
    if float(l1) < _RL_MM or float(l1) < _RL_X * float(l2) or P.get("wPaute") != "auto":
        return P, ctx, dict(info, aplicado=False)
    s0 = float(s[0] or 0)
    nueva = [float(x or 0) for x in s]
    for d in (1, 2, 3):
        nueva[d] = round(max(nueva[d], s0), 4)
    if max(abs(a - float(b or 0)) for a, b in zip(nueva, s)) < 1e-4:
        return P, ctx, dict(info, aplicado=False)
    ctx["serieMazar"] = nueva
    return P, ctx, dict(info, aplicado=True, serieMazar=nueva)


_cand_3nov("repunte_lluvia_piso_entrada", c_repunte_lluvia_piso_entrada, "Tras un repunte de lluvia: la entrada de los días 1–3 no baja de la de hoy",
           "leccion_20261221_3 (lección del comité 21 dic, mazar_lluvia_promesa): los repuntes rápidos de lluvia en el Paute (4,1 mm el "
           "18 dic → 11,8 mm el 19 dic) dejaron corta la entrada prolongada del modelo (40 y 58,4 m³/s supuestos frente a 64 y ~73 reales "
           "el 19–20 dic, ~+0,35 m). Si la lluvia del último día cerrado (análisis de Open-Meteo en paute_pronostico.json de la misma "
           "corrida) es ≥ 8 mm y ≥ 2 × la del día anterior, la serie del Paute de los días 1–3 no cae por debajo del caudal de hoy. "
           "Distinta de paute_obs_cuenca_mojada (factor de la lluvia prometida) y de recesion_rapida_pico90 (solo baja). Umbrales "
           "CONGELADOS 2026-12-21. Espera +2 % a 1 día(s) (prudente: actúa pocos días).", origen="comité 2026-12-21 (leccion_20261221_3)")


# ───────────── Auditor 22 dic: cerebro de Mazar 22 dic (aprobación permanente de Luis, 7 nov) ─────────────
_OR_C22D = "cerebro 2026-12-22"
_RS3_MM = 18.0   # lluvia del Paute de los 3 últimos días cerrados < 18 mm. CONGELADO 2026-12-22 (líder de Mazar 22 dic)


def c_rebote_seco_3d(P, ctx, mod):
    """Líder de Mazar 22 dic ('rebote_seco_3d'): igual a rebote_seco_dia0, pero además exige que la lluvia del Paute de los 3 últimos
    días cerrados (ayer, anteayer y el día previo; registro/paute_pronostico.json de HOY = análisis de Open-Meteo de días pasados, el
    mismo archivo que usa el robot) sume < 18 mm. Si la suma llega a 18 mm = titular (aplicado = False). Notas del revisor: el robot
    convierte la lluvia faltante en 0, así que 'sin los 3 días' casi nunca pasa; si el salto fue anteayer, la ventana incluye el día
    siguiente al salto."""
    ts = mod.get("_ts")
    if not ts:
        return None
    hoy = _ts_dt(ts).date()
    pr = _leer_json_lab(F_PAUTE_PRON) or {}
    if str(pr.get("generado") or "")[:10] != hoy.isoformat():
        return None
    por = dict(zip(pr.get("dias") or [], pr.get("lluvia_mm") or []))
    ll = [por.get((hoy - timedelta(days=k)).isoformat()) for k in (1, 2, 3)]
    if not all(isinstance(x, (int, float)) for x in ll):
        return None
    s3 = round(sum(float(x) for x in ll), 1)
    # revisor 22 dic: primero la pieza base (así corre en las mismas corridas que rebote_seco_dia0) y después el filtro de 3 días
    # (sobre copias: si el filtro no deja actuar, se devuelve el titular sin los cambios de la base)
    P0, ctx0 = _copia(P), _copia(ctx)
    r = c_rebote_seco_dia0(P, ctx, mod)
    if not r:
        return None
    if s3 >= _RS3_MM:
        return P0, ctx0, dict(r[2], aplicado=False, lluvia_3d_mm=s3, umbral_3d_mm=_RS3_MM)
    P, ctx, c = r
    return P, ctx, dict(c, lluvia_3d_mm=s3, umbral_3d_mm=_RS3_MM)


def c_otras24_sab4(P, ctx, mod):
    """Líder de Mazar 22 dic ('otras24_sab4'): otras_24h_rodante (de madrugada, 'otras' = últimas 24 h medidas) + sabado_mazar_ficha4
    (viernes y sábado: el sábado de Mazar = 68 % del último laborable). Piezas independientes; las dos devuelven 'sin cambio' cuando no
    actúan, así que el candidato corre siempre. La pieza del sábado va al final porque fija el MWh vía memoria."""
    return _combinar(P, ctx, mod, c_otras_24h_rodante, c_sabado_mazar_ficha4)


_cand_3nov("rebote_seco_3d", c_rebote_seco_3d, "Rebote seco (con 3 días secos): días 0–1 = día previo + 25 % del salto",
           "Líder de Mazar 22 dic: el 22 dic rebote_seco_dia0 actuaba (4,6 mm el 21 dic) y habría puesto ~93 m³/s, pero el salto a 141 "
           "traía 24,2 mm en 3 días y siguió en 120 m³/s; los rebotes que se deshicieron (11 y 16 dic) traían menos lluvia. Además de la "
           "condición de rebote_seco_dia0, la lluvia del Paute de los 3 últimos días cerrados debe sumar < 18 mm. Reparo del retador: el "
           "umbral sale de 3 casos y la lluvia analizada puede quedarse corta (llegó 310 % de lo prometido), por eso se congela tal cual y "
           "se mide sola. CONGELADO 2026-12-22. Espera +1 % a 1 día(s) (actúa pocos días).", origen=_OR_C22D)
_cand_3nov("otras24_sab4", c_otras24_sab4, "Otras de madrugada = últimas 24 h + sábado al 68 %",
           "Líder de Mazar 22 dic: otras_24h_rodante (+4,9 % a 1 día, 94 casos, marcador del 22 dic) y sabado_mazar_ficha4 (+5,9 %, 137 "
           "casos) ganan solas y tocan variables distintas (madrugada frente a sábado). Reparo de Gemini Neon: otras_24h_rodante empeora a "
           "3 días (2,243 frente a 1,397 m, 4 días): vigilar 3 días. El triple con sin_mem_paute_obs_5d espera a sab4_sin_mem_pobs5. "
           "Elegidas mirando el marcador (sesgo de selección). CONGELADO 2026-12-22. Espera +3 % a 1 día(s) (el líder: +5; prudente).",
           origen=_OR_C22D)


F_FERIADO_MAZAR = os.path.join(DIR, "feriado_mazar.json")
_FERIADOS_MAZAR = ("2026-12-25", "2027-01-01")   # líder de Mazar 22 dic


def _registrar_feriado_mazar(ts, log=print):
    """feriado_mazar (líder de Mazar 22 dic; solo registro): para Navidad (25 dic) y Año Nuevo (1 ene), en la primera corrida desde las
    05 h de cada uno de los 0–3 días anteriores (la del desglose), guarda el MWh de Mazar y el complejo Paute (MW) que el titular supone
    para el feriado (desglose_7d.json), y cuando llega el Celec diario del feriado, los reales y el faltante (real − modelo). Para saber
    cuánto turbina Mazar un feriado con agua alta (feriado_como_domingo se retiró)."""
    t = _ts_dt(ts); hoy = t.date()
    R = _leer(F_FERIADO_MAZAR, {}) or {}
    filas = {f["clave"]: f for f in (R.get("filas") or []) if isinstance(f, dict) and f.get("clave")}
    d7 = ((_leer_json_lab(os.path.join(DIR, "desglose_7d.json")) or {}).get(hoy.isoformat())) or {}
    if t.hour >= 5 and d7.get("dias") and d7.get("ts") == ts:
        for fer in _FERIADOS_MAZAR:
            k = (datetime.fromisoformat(fer).date() - hoy).days
            clave = f"{fer}|{hoy.isoformat()}"
            if 0 <= k <= 3 and clave not in filas:
                x = next((y for y in d7["dias"] if y.get("fecha") == fer), None)
                if x:
                    filas[clave] = {"clave": clave, "feriado": fer, "corrida": ts, "dias_antes": k, "paute_mw": x.get("paute_mw"),
                                    "mazar_mwh": x.get("mazar_mwh_aprox")}
    cel = _leer_json_lab(F_CELEC_DIA) or {}
    for f in filas.values():
        x = cel.get(f["feriado"]) or {}
        if all(isinstance(x.get(c), (int, float)) for c in ("maz", "mol", "sop")):
            f["paute_mw_real"] = round((float(x["maz"]) + float(x["mol"]) + float(x["sop"])) / 24.0, 1)
            f["mazar_mwh_real"] = round(float(x["maz"]), 1)
            if isinstance(f.get("paute_mw"), (int, float)): f["faltante_paute_mw"] = round(f["paute_mw_real"] - float(f["paute_mw"]), 1)
            if isinstance(f.get("mazar_mwh"), (int, float)): f["faltante_mazar_mwh"] = round(f["mazar_mwh_real"] - float(f["mazar_mwh"]))
    L = sorted(filas.values(), key=lambda f: f["clave"])
    _escribir(F_FERIADO_MAZAR, {"actualizado": ts, "feriados": list(_FERIADOS_MAZAR),
                                "que_es": "Mazar (MWh) y complejo Paute (MW) que el titular supone para Navidad y Año Nuevo, desde 0–3 días "
                                "antes (primera corrida desde las 05 h), contra el Celec diario del feriado. Solo registro (líder de Mazar "
                                "22 dic). Para convertir MWh a cota usar la kmz de la cota del día (30–33 MWh por m³/s·día), no 27,5.",
                                "filas": L}, compacto=True)
    log(f"Laboratorio: feriado_mazar: {len(L)} filas")


F_AMALUZA_LLENADO = os.path.join(DIR, "amaluza_llenado.json")


def _registrar_amaluza_llenado(ts, par, log=print):
    """amaluza_llenado (líder de Mazar 26 dic; solo registro; auditor 26 dic): por cada día cerrado del Celec guarda Amaluza al cierre
    (24 h) y su cambio en el día, Molino + Sopladora (MWh), Mazar real (MWh y m³/s con la kmz de la cota de ese día, no 27,5: Gemini
    Neon 26 dic) y lo que el titular suponía para ese día como día 0 y como día 1 (desglose_7d de la primera corrida desde las 05 h de
    ese día y del anterior, de desglose_7d.json; se copia aquí por si ese archivo se recorta). Señal congelada 26 dic: Amaluza sube ≥ 2 m
    en el día y Molino + Sopladora < 3.000 MWh (23–25 dic: Mazar soltó 7.334 MWh hacia Amaluza, +9,2 m, y el titular supuso ~2.200).
    Reparo del retador: con Amaluza cerca de su máximo (1.991 m) el llenado se corta solo; el 24 dic fue laborable: un episodio, no un
    efecto del feriado. Solo lee lo que el robot ya calculó y el Celec de días cerrados (sin datos del futuro)."""
    t = _ts_dt(ts); hoy = t.date()
    R = _leer(F_AMALUZA_LLENADO, {}) or {}
    fotos = dict(R.get("titular") or {})            # "AAAA-MM-DD|d0" o "|d1" → lo que el titular suponía
    # revisor 26 dic: desglose_7d.json guarda la corrida de la mañana de cada día desde el 14 nov (escrita en su momento): se leen todas
    for dk, d7 in sorted((_leer_json_lab(os.path.join(DIR, "desglose_7d.json")) or {}).items()):
        if dk > hoy.isoformat() or not isinstance(d7, dict): continue
        for x in d7.get("dias") or []:
            if x.get("dia") in (0, 1) and x.get("fecha"):
                fotos.setdefault(f"{x['fecha']}|d{x['dia']}", {"corrida": d7.get("ts"), "mazar_mwh": x.get("mazar_mwh_aprox"), "mazar_m3s": x.get("mazar_turb_m3s")})
    cel = _leer_json_lab(F_CELEC_DIA) or {}
    eta = float(par["eficiencia_mazar"])
    ks = [d for d in sorted(cel) if d < hoy.isoformat() and all(isinstance((cel[d] or {}).get(x), (int, float)) for x in ("c", "maz", "mol", "sop", "am"))]
    filas = []
    for d0, d1 in list(zip(ks, ks[1:]))[-90:]:
        if (datetime.fromisoformat(d1) - datetime.fromisoformat(d0)).days != 1:
            continue
        x0, x1 = cel[d0], cel[d1]
        cm, amm = (float(x0["c"]) + float(x1["c"])) / 2, (float(x0["am"]) + float(x1["am"])) / 2
        kmz = 0.00981 * eta * max(20.0, cm - amm)          # MW por m³/s, como reparto_amaluza_dia
        dam, ms = round(float(x1["am"]) - float(x0["am"]), 2), round(float(x1["mol"]) + float(x1["sop"]))
        f = {"dia": d1, "amaluza_24h": round(float(x1["am"]), 2), "amaluza_cambio_m": dam, "molino_sopladora_mwh": ms,
             "mazar_mwh_real": round(float(x1["maz"])), "mazar_m3s_real": round(float(x1["maz"]) / 24.0 / kmz, 1), "kmz_mw_por_m3s": round(kmz, 3),
             "senal": bool(dam >= 2.0 and ms < 3000)}
        for k in ("d0", "d1"):
            ft = fotos.get(f"{d1}|{k}") or {}
            if isinstance(ft.get("mazar_mwh"), (int, float)):
                f[f"titular_{k}_mazar_mwh"] = ft["mazar_mwh"]; f[f"faltante_{k}_mwh"] = round(float(x1["maz"]) - float(ft["mazar_mwh"]))
            if isinstance(ft.get("mazar_m3s"), (int, float)): f[f"titular_{k}_mazar_m3s"] = ft["mazar_m3s"]
        filas.append(f)
    lim = (hoy - timedelta(days=120)).isoformat()
    fotos = {k: v for k, v in fotos.items() if k[:10] >= lim}
    def _res(v):
        r = {}
        for nom, g in (("con_senal", [f for f in v if f["senal"]]), ("sin_senal", [f for f in v if not f["senal"]])):
            x = [f["faltante_d0_mwh"] for f in g if "faltante_d0_mwh" in f]
            r[nom] = {"dias": len(g), "con_titular": len(x), "faltante_d0_medio_mwh": round(statistics.mean(x)) if x else None}
        return r
    _escribir(F_AMALUZA_LLENADO, {"actualizado": ts, "que_es": "Amaluza al cierre y su cambio, Molino + Sopladora (MWh), Mazar real (MWh y "
              "m³/s con la kmz de la cota del día) y lo que el titular suponía como día 0 y día 1. Señal (congelada 26 dic): Amaluza sube "
              "≥ 2 m y Molino + Sopladora < 3.000 MWh. Solo registro (líder de Mazar 26 dic). El titular sale de desglose_7d (desde el 14 nov).", "resumen_30d": _res(filas[-30:]), "dias": filas, "titular": fotos}, compacto=True)
    log(f"Laboratorio: amaluza_llenado: {len(filas)} días; {_res(filas[-30:])}")


F_PARO_CCS_PAUTE = os.path.join(DIR, "paro_ccs_paute.json")


def _registrar_paro_ccs_paute(ts, mod, log=print):
    """paro_ccs_paute (líder de Mazar 23 dic; solo registro; Gemini Neon: medir cubre_paute 0 frente a 0,3): cada día en que el robot
    marca ccs_paro.paro = true, guarda de la PRIMERA y de la ÚLTIMA corrida con paro los MW que faltaron de Coca Codo (posible − real),
    el Paute real contra paute_sin_paro, cubre_paute (el que usa el robot, con piso 0,3) y cubre_bruto = (Paute real − sin paro) / hueco,
    sin piso ni techo; y cuando llega el Celec diario, el MWh de Mazar de ese día y del siguiente. El 23 dic el Paute dio 359–367 MW frente
    a 512 sin paro: el robot supone que cubre el 30 %. Solo lee lo que el robot ya calculó (sin datos del futuro)."""
    R = _leer(F_PARO_CCS_PAUTE, {}) or {}
    filas = {f["dia"]: f for f in (R.get("filas") or []) if isinstance(f, dict) and f.get("dia")}
    pr = (mod or {}).get("ccs_paro") or {}
    if (pr.get("paro") or pr.get("recuperado")) and pr.get("dia"):   # revisor 23 dic: también los paros que el robot ya da por recuperados
        pos, real = pr.get("posible_mw"), pr.get("real_mw")
        hueco = round(float(pos) - float(real)) if isinstance(pos, (int, float)) and isinstance(real, (int, float)) else None
        pr_real, ps = pr.get("paute_real_mw"), pr.get("paute_sin_paro_mw")
        bruto = round((float(pr_real) - float(ps)) / hueco, 3) if isinstance(pr_real, (int, float)) and isinstance(ps, (int, float)) \
            and hueco and hueco > 50 else None
        foto = {"corrida": ts, "recuperado": bool(pr.get("recuperado")), "horas": pr.get("horas"), "fraccion": pr.get("fraccion"), "faltan_mw": hueco, "paute_real_mw": pr_real,
                "paute_sin_paro_mw": ps, "cubre_paute": pr.get("cubre_paute"), "cubre_bruto": bruto}
        f = filas.setdefault(pr["dia"], {"dia": pr["dia"], "primera": foto, "corridas_con_paro": 0})
        if (f.get("ultima") or {}).get("corrida") != ts: f["corridas_con_paro"] = int(f.get("corridas_con_paro") or 0) + 1
        f["ultima"] = foto
    cel = _leer_json_lab(F_CELEC_DIA) or {}
    for f in filas.values():
        sig = (datetime.fromisoformat(f["dia"]).date() + timedelta(days=1)).isoformat()
        for k, d in (("mazar_mwh_celec", f["dia"]), ("mazar_mwh_celec_siguiente", sig)):
            x = cel.get(d) or {}
            if isinstance(x.get("maz"), (int, float)): f[k] = round(float(x["maz"]), 1)
        x = cel.get(f["dia"]) or {}
        if all(isinstance(x.get(c), (int, float)) for c in ("maz", "mol", "sop")):
            f["paute_mw_celec"] = round((float(x["maz"]) + float(x["mol"]) + float(x["sop"])) / 24.0, 1)
    L = sorted(filas.values(), key=lambda f: f["dia"])[-120:]
    _escribir(F_PARO_CCS_PAUTE, {"actualizado": ts,
                                 "que_es": "Días con paro de Coca Codo (ccs_paro.paro): MW que faltaron, Paute real frente a sin paro, "
                                 "cubre_paute del robot (piso 0,3) y cubre_bruto sin piso, primera y última corrida con paro; Mazar MWh "
                                 "Celec del día y del siguiente y Paute MW Celec del día. Solo registro (líder de Mazar 23 dic).",
                                 "filas": L}, compacto=True)
    log(f"Laboratorio: paro_ccs_paute: {len(L)} días")



# ───────────── Auditor 25 dic: Gemini 24 dic (revisor Claude independiente: aprobados con cambios) y cerebros 25 dic ─────────────
_OR_G24D = "Gemini 2026-12-24"


def c_memoria_shock_reciente(P, ctx, mod):
    """Gemini 24 dic: con el error absoluto medio de las 4 últimas verificaciones a 1 día ≥ 0,80 m (ordenadas por obj_ts; la última de
    hace ≤ 12 h), la memoria de 48 h pasa al 20 % en los días 0–1 y al 50 % después. Ojo (revisor): la memoria que recibe el laboratorio
    ya viene ×0,5 por demanda_real_mem (titular); el 20 % es respecto a esa. Para promoverlo habría que tocar robot.py (aplicar_titular no
    tiene 'aciertos')."""
    mem = ctx.get("memoria")
    if not isinstance(mem, list) or not mem:
        return None
    ac = mod.get("aciertos") or {}
    rec = [x for x in (ac.get("recientes_1d") or []) if isinstance(x, dict) and isinstance(x.get("err"), (int, float))]
    if len(rec) < 4:
        return None
    rec = sorted(rec, key=lambda x: str(x.get("obj_ts") or ""))
    try:
        hoy = datetime.fromisoformat(str(mod.get("_ts") or rec[-1]["obj_ts"]))
        if (hoy - datetime.fromisoformat(str(rec[-1]["obj_ts"]))).total_seconds() > 12 * 3600:
            return None
    except Exception:
        pass
    ult = rec[-4:]
    err_medio = sum(abs(x["err"]) for x in ult) / len(ult)
    if err_medio < 0.8:
        return None
    nueva = [round(float(v or 0.0) * (0.2 if d < 2 else 0.5), 2) for d, v in enumerate(mem)]
    ctx["memoria"] = nueva
    return P, ctx, {"memoria": nueva}


CANDIDATOS["memoria_shock_reciente"] = {
    "f": c_memoria_shock_reciente, "promocion": "luis", "origen": _OR_G24D,
    "nombre": "Memoria al 20 % (días 0–1) tras un desvío reciente ≥ 0,8 m",
    "hipotesis": "Gemini 24 dic: cuando el error absoluto medio de las 4 últimas verificaciones a 1 día supera 0,80 m, reducir la memoria "
                 "de 48 h al 20 % en los días 0–1 y al 50 % después baja el error por inercia de régimen. Es memoria_mitad condicionada; "
                 "hoy actúa (error a 1 día +1,0 a +1,4 m). Cambios del revisor: ordena por obj_ts, exige 4 casos y descarta verificaciones "
                 "de más de 12 h. CONGELADO 2026-12-25. Espera +2 % a 1 día(s)."}


def c_autoajuste_neutro_cota_alta(P, ctx, mod):
    """Gemini 24 dic: con la cota ≥ 2.128 m, autoajuste = 1,0 (igual que sin_autoajuste, retirado el 7 dic cuando la cota estaba bajo
    2.122 m: aquí se mide solo en el régimen de embalse alto). Umbral elegido con la cota actual a la vista: congelado."""
    cota = float(ctx.get("cota") or 0.0)
    if cota < 2128.0:
        return None
    ctx["ajuste"] = 1.0
    return P, ctx, {"ajuste": 1.0}


CANDIDATOS["autoajuste_neutro_cota_alta"] = {
    "f": c_autoajuste_neutro_cota_alta, "promocion": "auto", "origen": _OR_G24D,
    "nombre": "Autoajuste neutro con la cota ≥ 2.128 m",
    "hipotesis": "Con la cota de Mazar en o sobre 2.128 m s. n. m., fijar el autoajuste en 1.0 (igual que sin_autoajuste, retirado el 7 dic "
                 "cuando la cota estaba bajo 2.122 m) mejora el error a 7–14 días; mide si el autoajuste aprendido en estiaje estorba con "
                 "el embalse alto (hoy ajuste 1,19). Ojo (revisor): hoy el titular dice de más, y con 1,0 la bajada sería menor. CONGELADO "
                 "2026-12-25. Espera +1 % a 7 día(s)."}


F_PROMESA_FUERTE = os.path.join(DIR, "promesa_lluvia_fuerte_d3a5.json")
_PLF_MIN = 50.0   # mm sumados en el Paute en los días 3–5 del pronóstico de la corrida. CONGELADO 2026-12-25 (líder de Mazar)


def _registrar_promesa_lluvia_fuerte(ts, log=print):
    """promesa_lluvia_fuerte_d3a5 (líder de Mazar 25 dic; solo registro): una fila por día (corrida del desglose, desde las 05 h). Señal si
    la lluvia pronosticada para el Paute en los días 3–5 suma ≥ 50 mm. Guarda la entrada del titular de los días 3–7 (desglose_7d.json) y,
    cuando llega, la real del Celec. La subida del titular a 7–14 días del 25 dic descansaba en 69,5 mm para el 28–30 dic."""
    t = _ts_dt(ts); hoy = t.date()
    R = _leer(F_PROMESA_FUERTE, {}) or {}
    filas = {f["dia"]: f for f in (R.get("dias") or []) if isinstance(f, dict) and f.get("dia")}
    cel = _leer_json_lab(F_CELEC_DIA) or {}
    d7 = ((_leer_json_lab(os.path.join(DIR, "desglose_7d.json")) or {}).get(hoy.isoformat())) or {}
    if hoy.isoformat() not in filas and t.hour >= 5 and d7.get("dias") and d7.get("ts") == ts:
        pr = _leer_json_lab(F_PAUTE_PRON) or {}
        if str(pr.get("generado") or "")[:10] == hoy.isoformat():
            por = dict(zip(pr.get("dias") or [], pr.get("lluvia_mm") or []))
            ll = [por.get((hoy + timedelta(days=k)).isoformat()) for k in (3, 4, 5)]
            if all(isinstance(x, (int, float)) for x in ll):
                tot = float(sum(ll))
                tit = {x.get("fecha"): x.get("q_entrada_m3s") for x in d7["dias"] if x.get("dia") in (3, 4, 5, 6, 7)}
                filas[hoy.isoformat()] = {"dia": hoy.isoformat(), "ts": ts, "lluvia_3_5_mm": round(tot, 1),
                                          "senal": bool(tot >= _PLF_MIN), "q_titular": tit}
    for f in filas.values():
        real = {d: round(float(cel[d]["q"]), 1) for d in (f.get("q_titular") or {})
                if isinstance((cel.get(d) or {}).get("q"), (int, float))}
        f["q_real"] = real
        dif = [real[d] - float(v) for d, v in (f.get("q_titular") or {}).items() if d in real and isinstance(v, (int, float))]
        if dif:
            f["dias_reales"] = len(dif)
            f["faltante_medio_m3s"] = round(sum(dif) / len(dif), 1)   # real − titular (negativo = el titular prometió de más)
    L = sorted(filas.values(), key=lambda f: f["dia"])[-120:]
    res = {}
    for nom, sel in (("con_senal", True), ("sin_senal", False)):
        z = [f["faltante_medio_m3s"] for f in L if f.get("senal") is sel and f.get("dias_reales") == 5]
        if z: res[nom] = {"dias": len(z), "faltante_medio_m3s": round(statistics.mean(z), 1), "faltante_mediano_m3s": round(statistics.median(z), 1)}
    _escribir(F_PROMESA_FUERTE, {"actualizado": ts, "congelado": "2026-12-25", "lluvia_min_mm": _PLF_MIN,
                                 "que_es": "Lluvia fuerte prometida para el Paute en los días 3–5 (≥ 50 mm sumados): entrada del titular de los "
                                 "días 3–7 (corrida del desglose) contra la real del Celec. Solo registro (líder de Mazar 25 dic; "
                                 "promesa_lluvia_moderada mira los días 1–3). Leer con ≥ 5 días con señal y los 5 días reales.",
                                 "resumen": res, "dias": L}, compacto=True)
    log(f"Laboratorio: promesa_lluvia_fuerte_d3a5: {len(L)} días; {res}")


def _segmentos_mw(pl, planta, t, horas=24.0):
    """[(MW, duración h)] de una central en las `horas` anteriores a la corrida `t`, con la energía acumulada por día del Cenace
    (registro/generacion.json: [hora, {central: MWh desde las 00 h}]). Solo horas ≤ la de la corrida. Devuelve (segmentos, horas cubiertas)."""
    hoy, ayer = t.date().isoformat(), (t.date() - timedelta(days=1)).isoformat()
    hc = t.hour + t.minute / 60.0
    seg = []
    for dia, tope, desp in ((ayer, 24.0, -24.0), (hoy, hc, 0.0)):
        prev_h, prev_e = 0.0, 0.0
        for x in pl.get(dia) or []:
            try:
                h, e = float(x[0]), float((x[1] or {}).get(planta))
            except (TypeError, ValueError):
                continue
            if h > tope or h <= prev_h:
                continue
            if h + desp > hc - horas - 1e-9 or prev_h + desp >= hc - horas:
                ini = max(prev_h + desp, hc - horas)
                dur = (h + desp) - ini
                if dur > 0:
                    seg.append(((e - prev_e) / (h - prev_h), dur))
            prev_h, prev_e = h, e
    return seg, round(sum(d for _, d in seg), 2)


F_SIN_LLUVIA_24H = os.path.join(DIR, "sin_lluvia_salida_24h.json")


def _dias_sin_lluvia(qin, qout, cota, curva, horizonte=60.0, dt=0.05):
    """Igual que robot.sin_lluvia_py (sin importarlo): días hasta 2.116 y 2.115 m con entrada y salida fijas. None = no llega."""
    if qin is None or qout is None or qout <= qin:
        return None, None
    h, tt, out = float(cota), 0.0, {}
    for u in (2116, 2115):
        while h > u and tt < horizonte:
            area = curva["a"] + curva["b"] * (h - 2115)
            h -= (qout - qin) * 0.0864 * dt / max(0.5, area); tt += dt
        out[u] = round(tt, 1) if h <= u else None
    return out[2116], out[2115]


def _registrar_sin_lluvia_salida_24h(ts, ctx, par, mod, log=print, d_tit=None):
    """sin_lluvia_salida_24h (líder de Mazar 25 dic + Gemini Neon: kmz de la cota real; solo registro, no se publica): días a 2.116 y
    2.115 m sin lluvia con entrada = último día cerrado del Celec y salida de Mazar = MW medio de las últimas 24 h (Cenace por central)
    convertido con kmz = 0,00981 × η × (cota − Amaluza) de esta corrida; al lado, la versión con la media de 7 días del Celec (MWh de
    Mazar) y el escenario sin lluvia del titular (día 0 de su simulación, el mismo que el robot publica después). Una fila por corrida (las 40 últimas por día no se guardan: 1 por hora)."""
    t = _ts_dt(ts)
    pl = (_leer_json_lab(os.path.join("registro", "generacion.json")) or {}).get("plantas") or {}
    seg, cub = _segmentos_mw(pl, "Mazar", t, 24.0)
    if cub < 20.0:
        log(f"Laboratorio: sin_lluvia_salida_24h: solo {cub} h de Cenace"); return
    mw24 = sum(m * d for m, d in seg) / cub
    cota = float(ctx["cota"]); am = float(ctx.get("amaluzaCota") or 1975.0)
    kmz = 0.00981 * float(par["eficiencia_mazar"]) * max(20.0, cota - am)
    qs = _q_celec_hasta(t.date().isoformat())
    if not qs:
        return
    qin = float(qs[-1][1])
    cel = _leer_json_lab(F_CELEC_DIA) or {}
    m7 = [float(cel[d]["maz"]) for d in sorted(cel) if d < t.date().isoformat() and isinstance((cel.get(d) or {}).get("maz"), (int, float))][-7:]
    q24 = mw24 / kmz
    q7 = (statistics.mean(m7) / 24.0 / kmz) if len(m7) == 7 else None
    c24 = _dias_sin_lluvia(qin, q24, cota, par["curva_mazar"])
    c7 = _dias_sin_lluvia(qin, q7, cota, par["curva_mazar"]) if q7 is not None else (None, None)
    try:   # revisor 25 dic: mod['prediccion'] se arma DESPUÉS del laboratorio; se usa el día 0 de la simulación del titular
        q0, s0 = float(d_tit[0]["qin"]), float(d_tit[0]["qturb"])
        ct = _dias_sin_lluvia(q0, s0, cota, par["curva_mazar"])
        sl = {"qin": round(q0, 1), "qout": round(s0, 1), "dias_critica": ct[0], "dias_parada": ct[1]}
    except Exception:
        sl = {}
    R = _leer(F_SIN_LLUVIA_24H, {}) or {}
    filas = [f for f in (R.get("filas") or []) if isinstance(f, dict) and f.get("ts") != ts]
    filas.append({"ts": ts, "cota": round(cota, 2), "amaluza": round(am, 2), "kmz": round(kmz, 2), "q_entrada": round(qin, 1), "dia_q": qs[-1][0],
                  "mazar_mw_24h": round(mw24, 1), "horas_cenace": cub, "q_salida_24h": round(q24, 1), "dias_2116_24h": c24[0], "dias_2115_24h": c24[1],
                  "q_salida_7d": None if q7 is None else round(q7, 1), "dias_2116_7d": c7[0], "dias_2115_7d": c7[1],
                  "titular": {"qin": sl.get("qin"), "qout": sl.get("qout"), "dias_critica": sl.get("dias_critica"), "dias_parada": sl.get("dias_parada")}})
    lim = (t - timedelta(days=60)).isoformat()
    filas = sorted([f for f in filas if f["ts"] >= lim], key=lambda f: f["ts"])
    _escribir(F_SIN_LLUVIA_24H, {"actualizado": ts, "congelado": "2026-12-25",
                                 "que_es": "Días a 2.116/2.115 m sin lluvia: entrada = último Celec cerrado; salida de Mazar = MW medio de las "
                                 "últimas 24 h (Cenace) o MWh medio de 7 días (Celec), con kmz de la cota de la corrida; al lado, el escenario "
                                 "del titular. Solo registro, no se publica (líder de Mazar 25 dic; reparo del retador: la ventana manda y un "
                                 "bloque de 24 h no puede durar semanas con Amaluza llena; no citar '2 semanas' sin Luis).",
                                 "filas": filas}, compacto=True)
    log(f"Laboratorio: sin_lluvia_salida_24h: Mazar {mw24:.0f} MW → {q24:.0f} m³/s, entra {qin:.0f}; 2.116 en {c24[0]} d (24 h), {c7[0]} d (7 d)")


F_BLOQUE_LECTURA = os.path.join(DIR, "bloque_fijo_lectura.json")
_BFL_MW, _BFL_H = 130.0, 20.0   # Mazar ≥ 130 MW en ≥ 20 de las últimas 24 h (Cenace). CONGELADO 2026-12-25 (líder de Mazar)


def _registrar_bloque_fijo_lectura(ts, reg, log=print):
    """Lectura condicionada de mazar_bloque_fijo (líder de Mazar 25 dic; solo registro, no es un candidato): en cada corrida guarda cuántas
    de las últimas 24 h tuvo Mazar ≥ 130 MW y ≥ 120 MW (reparo del retador: la media del 24 dic fue 129,9 MW, el umbral queda al filo), y
    separa el error a 1 y 3 días de mazar_bloque_fijo y del titular (mismas corridas, laboratorio/predicciones.json) en las corridas donde
    actúa (≥ 20 h) y en las demás."""
    t = _ts_dt(ts)
    pl = (_leer_json_lab(os.path.join("registro", "generacion.json")) or {}).get("plantas") or {}
    seg, cub = _segmentos_mw(pl, "Mazar", t, 24.0)
    R = _leer(F_BLOQUE_LECTURA, {}) or {}
    marcas = R.get("corridas") or {}
    if cub >= 20.0:
        marcas[ts] = {"h130": round(sum(d for m, d in seg if m >= _BFL_MW - 1e-6), 1), "h120": round(sum(d for m, d in seg if m >= 120.0), 1),
                      "h128": round(sum(d for m, d in seg if m >= _BFL_MW - 2.0), 1),   # tolerancia de redondeo (Cenace en MWh enteros: 128–130)
                      "cubiertas": cub}
    for x in reg.get("corridas") or []:   # revisor 25 dic: agrupar por si el candidato de verdad actuó (trayectoria distinta del titular)
        tr = x.get("tray") or {}
        if x["ts"] in marcas and "mazar_bloque_fijo" in tr and "titular" in tr:
            marcas[x["ts"]]["actuo"] = bool(abs(tr["mazar_bloque_fijo"][0] - tr["titular"][0]) > 1e-3)
    lim = (t - timedelta(days=40)).isoformat()
    marcas = {k: v for k, v in sorted(marcas.items()) if k >= lim}
    real = _reales(reg)
    res = {}
    for umbral, clave in (("actuo", "actuo"), (_BFL_MW, "h130"), (128.0, "h128"), (120.0, "h120")):
        for i, h in enumerate(HORIZ):
            if h not in (1, 3):
                continue
            for grupo in ("actua", "no_actua"):
                eb, et = [], []
                for x in reg.get("corridas") or []:
                    m = marcas.get(x["ts"])
                    tr = x.get("tray") or {}
                    if not m or "mazar_bloque_fijo" not in tr or "titular" not in tr:
                        continue
                    if clave not in m:
                        continue
                    act = bool(m[clave]) if clave == "actuo" else m[clave] >= _BFL_H
                    if act != (grupo == "actua"):
                        continue
                    obj = (datetime.fromisoformat(x["ts"]) + timedelta(days=h)).isoformat(timespec="minutes")
                    if obj not in real:
                        continue
                    eb.append(abs(tr["mazar_bloque_fijo"][i] - real[obj])); et.append(abs(tr["titular"][i] - real[obj]))
                if eb:
                    res.setdefault("candidato_actuo" if umbral == "actuo" else f"umbral_{int(umbral)}", {}).setdefault(f"{h}d", {})[grupo] = {
                        "casos": len(eb), "bloque_mediana_m": round(statistics.median(eb), 3), "titular_mediana_m": round(statistics.median(et), 3),
                        "mejora": round(1 - statistics.mean(eb) / statistics.mean(et), 3) if statistics.mean(et) > 0 else None}
    _escribir(F_BLOQUE_LECTURA, {"actualizado": ts, "congelado": "2026-12-25", "umbral_mw": _BFL_MW, "horas_min": _BFL_H,
                                 "que_es": "Error a 1 y 3 días de mazar_bloque_fijo frente al titular, separado en corridas donde el candidato "
                                 "de verdad actuó (candidato_actuo, la lectura principal) y, como descripción, donde Mazar llevaba ≥ 20 de las "
                                 "últimas 24 h a ≥ 130 MW (≥ 128 por el redondeo del Cenace; ≥ 120) y las demás. Las marcas empiezan el 25 dic (no se "
                                 "reconstruyen hacia atrás). Solo registro (líder de Mazar 25 dic).",
                                 "resumen": res, "corridas": marcas}, compacto=True)
    ult = marcas.get(ts) or {}
    log(f"Laboratorio: bloque_fijo_lectura: {len(marcas)} corridas marcadas; ahora {ult.get('h130')} h ≥ 130 MW")


def c_feriado_sin_apagado(P, ctx, mod):
    """Líder de Mazar 25 dic (noticias: 'no asumir feriado 0 para el 1 ene'): el titular trata cada feriado como un domingo;
    el titular suponía ~660–870 MWh en Navidad y Mazar siguió a 130 MW (~3.100 MWh). Aquí los feriados se simulan como el día de semana que les toca (ctx['feriados']
    en False). Solo cambia algo en corridas cuya ventana incluye un feriado; fuera de eso, 'sin cambio'."""
    fer = ctx.get("feriados") or []
    if not any(bool(x) for x in fer[:2]):   # revisor 25 dic: solo con feriado hoy o mañana (si no, a 1 día = titular y diluye la medida)
        return None
    ctx["feriados"] = [False] * len(fer)
    return P, ctx, {"feriados": ctx["feriados"]}


_cand_3nov("feriado_sin_apagado", c_feriado_sin_apagado, "Feriados como día normal (sin apagar Mazar)",
           "Líder de Mazar 25 dic: el 24–25 dic Mazar turbinó ~3.100 MWh/día cuando el titular suponía ~660–870 (feriado como domingo); "
           "las 16 corridas a 1 día del 24 fallaron +1,46 a +1,62 m y desglose_7d repite 'Mazar = 0' para el 1 ene. Hipótesis: con el "
           "embalse alto, el feriado no apaga Mazar. Actúa solo con feriado hoy o mañana (31 dic–1 ene: pocos casos); feriado_como_domingo "
           "(lo contrario, más fuerte) ya se retiró. CONGELADO 2026-12-25. Espera +2 % a 1 día(s) en las corridas donde actúa.",
           origen="cerebro 2026-12-25")


# ───────────── Luis 26 dic: lluvia de varios modelos para el caudal del Paute (solo sombra) ─────────────
F_LLUVIA_MM = os.path.join(DIR, "lluvia_multimodelo.json")
# Lluvia de referencia ÷ lluvia pronosticada en los 2 puntos del Paute, ago–ene 2024–2026, 509 días (scripts/sesgo_multimodelo.py).
# CONGELADO 2026-12-26. Con los sesgos calculados SOLO hasta jul 2026 y probados en ago–dic 2026 (141 días), el error de la lluvia en
# 5 días fue: ECMWF solo 7,9 mm; ECMWF + GFS 4,8; con GEM 6,9; con GEM e ICON 7,8.
# Por eso entran ECMWF y GFS (ICON da un tercio de la lluvia y su sesgo no es estable). OJO: esa ventaja es de UNA temporada y la
# combinación se eligió con esos mismos días. En ago–ene 2024–25 y 2025–26 la mezcla no fue mejor (9,4 vs 8,4 y 7,9 vs 6,7 mm, sesgo de
# las otras temporadas) y en los 509 días empata (8,1 vs 8,0). El sesgo de GFS también cambia por temporada (1,21 a 1,53).
# Más reparos: es lluvia prevista a corto plazo; la referencia (archivo de Open-Meteo) también es un modelo; y el autoajuste del
# caudal se aprendió con ECMWF solo (el 26 dic decía que llegaba MÁS agua que la prometida, y este candidato promete menos).
_MM_SESGO = {"ecmwf_ifs025": 0.716, "gfs_seamless": 1.367}
# Luis 26 dic 21:23: además, cada modelo de lluvia por separado (sesgos de los mismos 509 días; CONGELADOS 2026-12-26)
_MM_SESGO_SOLO = {"gfs_seamless": 1.367, "gem_seamless": 1.032, "icon_seamless": 3.049}
_MM_BAJAR = ["ecmwf_ifs025", "gfs_seamless", "gem_seamless", "icon_seamless"]
_MM_HORAS = 5.5   # se vuelve a bajar cada ~6 h (los modelos salen cada 6–12 h)


def _lluvia_multimodelo(ts):
    """Lluvia diaria (media de 2 puntos del Paute) de cada modelo: 31 días pasados + 16 por delante. Una consulta cada ~6 h."""
    t = _ts_dt(ts); R = _leer(F_LLUVIA_MM, {}) or {}
    if R.get("ts") and 0 <= (t - _ts_dt(R["ts"])).total_seconds() / 3600 < _MM_HORAS and str(R["ts"])[:10] == t.date().isoformat():
        return R["modelos"]
    j = _om("https://api.open-meteo.com/v1/forecast?latitude=-2.75,-2.55&longitude=-78.85,-78.60&daily=precipitation_sum&past_days=31"
            "&forecast_days=16&models=" + ",".join(_MM_BAJAR) + "&timezone=America%2FGuayaquil")
    if not isinstance(j, list) or len(j) != 2:
        return None
    out = {}
    for m in _MM_BAJAR:
        pt = [dict(zip(l["daily"]["time"], l["daily"].get("precipitation_sum_" + m) or [])) for l in j]
        out[m] = {d: round((pt[0][d] + pt[1][d]) / 2, 2) for d in pt[0] if pt[0][d] is not None and pt[1].get(d) is not None}
    if not all(out[m] for m in _MM_SESGO):
        return None   # falta ECMWF o GFS: no se guarda, así se reintenta en la corrida siguiente
    _escribir(F_LLUVIA_MM, {"ts": ts, "que_es": "Lluvia prevista en el Paute por modelo, sin corregir (Open-Meteo). Solo sombra.", "modelos": out}, compacto=True)
    return out


def _serie_paute_lluvia(par, q0, hoy, lluvia, dias=61):
    """Misma cuenta que robot.serie_caudal_paute, con la lluvia (ya corregida) que se le pase."""
    clim = _leer_json_lab(os.path.join("historial", "clima_lluvia_paute.json")); H = _leer_json_lab(F_CELEC_DIA) or {}
    def p(d):
        normal = clim[d.timetuple().tm_yday - 1]; k = d.isoformat()
        if k not in lluvia:
            return normal
        j = (d - hoy).days; w = 1.0 if j <= 5 else max(0.0, 1 - (j - 5) / 10)
        return w * lluvia[k] + (1 - w) * normal
    co = par["caudal_coef"]; hq = [H[k]["q"] for k in sorted(H) if k < hoy.isoformat()][-29:] + [q0]
    q, serie = q0, [1.0]
    for j in range(1, dias):
        d = hoy + timedelta(days=j)
        p36 = sum(p(d - timedelta(days=k)) for k in range(3, 7)) / 4
        p730 = sum(p(d - timedelta(days=k)) for k in range(7, 31)) / 24
        q = math.exp(co[0] + co[1] * math.log(max(q, 1.0)) + co[2] * math.log(max(sum(hq[-30:]) / len(hq[-30:]), 1.0))
                     + co[3] * p(d) + co[4] * p(d - timedelta(days=1)) + co[5] * p(d - timedelta(days=2)) + co[6] * p36 + co[7] * p730)
        hq.append(q); serie.append(round(q / q0, 4))
    return serie


def _mezcla_lluvia(modelos, sesgos, hoy):
    """Días pasados y hoy: ECMWF (lo mismo que el titular mientras su sesgo siga en 0,716). Desde mañana: media de los dos modelos, cada uno corregido por
    su propio sesgo; con menos de 2 modelos no hay dato (la serie usa lo normal de la fecha)."""
    h = hoy.isoformat(); out = {d: v * sesgos["ecmwf_ifs025"] for d, v in modelos["ecmwf_ifs025"].items() if d <= h}
    for d in sorted({d for m in modelos.values() for d in m if d > h}):
        v = [modelos[m][d] * sesgos[m] for m in sesgos if d in (modelos.get(m) or {})]
        if len(v) >= 2:
            out[d] = sum(v) / len(v)
    return out


def c_lluvia_multimodelo_paute(P, ctx, mod):
    """Luis 26 dic: la entrada del Paute con la lluvia media de 2 modelos (ECMWF y GFS) en vez de solo ECMWF. Todo lo demás
    (coeficientes, mezcla con lo normal desde el día 5, autoajuste del caudal, memoria) queda igual que en el titular."""
    ts = mod.get("_ts"); q0 = float(P.get("qMazar") or 0); par = mod.get("_par")
    if not ts or q0 <= 0 or not par or P.get("wPaute") != "auto":
        return None
    M = _lluvia_multimodelo(ts)
    if not M or not all(M.get(m) for m in _MM_SESGO):
        return None
    hoy = _ts_dt(ts).date()
    s = _serie_paute_lluvia(par, q0, hoy, _mezcla_lluvia(M, _MM_SESGO, hoy))
    f = float((mod.get("ajuste_paute") or {}).get("factor") or 1.0)
    s = [round(1 + (x - 1) * f, 4) if x > 1 else x for x in s]
    ctx["serieMazar"] = s
    return P, ctx, {"serieMazar": s[:16], "modelos": list(_MM_SESGO)}


_cand_3nov("lluvia_multimodelo_paute", c_lluvia_multimodelo_paute, "Lluvia del Paute: media de ECMWF y GFS (no solo ECMWF)",
           "El titular calcula el caudal del Paute con la lluvia de un solo modelo (ECMWF); el 26 dic eso llevó la proyección a ~2.150 m con el "
           "río de bajada, y GFS daba mucho menos. Se promedian los dos, cada uno corregido por su sesgo en la cuenca. Actúa desde mañana; "
           "los días pasados, los coeficientes y el autoajuste no cambian. CONGELADO 2026-12-26, prueba desde el 27 dic. Espera casi nada "
           "a 1 día y resultado incierto a 3–14 días (puede ganar o perder): la mezcla ganó en ago–dic 2026, pero no en las dos temporadas "
           "anteriores. Leer con ≥ 14 días.",
           origen="Luis 2026-12-26")


def _c_lluvia_un_modelo(modelo):
    """Luis 26 dic: el titular con la lluvia de UN solo modelo desde mañana (días pasados y hoy: ECMWF, como el titular). Donde el modelo no
    llega (ICON, ~7 días) la serie usa la lluvia normal de la fecha."""
    def f(P, ctx, mod):
        ts = mod.get("_ts"); q0 = float(P.get("qMazar") or 0); par = mod.get("_par")
        if not ts or q0 <= 0 or not par or P.get("wPaute") != "auto":
            return None
        M = _lluvia_multimodelo(ts)
        if not M or not M.get(modelo) or not M.get("ecmwf_ifs025"):
            return None
        hoy = _ts_dt(ts).date(); h = hoy.isoformat()
        ll = {d: v * _MM_SESGO["ecmwf_ifs025"] for d, v in M["ecmwf_ifs025"].items() if d <= h}
        ll.update({d: v * _MM_SESGO_SOLO[modelo] for d, v in M[modelo].items() if d > h})
        k = float((mod.get("ajuste_paute") or {}).get("factor") or 1.0)
        s = [round(1 + (x - 1) * k, 4) if x > 1 else x for x in _serie_paute_lluvia(par, q0, hoy, ll)]
        ctx["serieMazar"] = s
        return P, ctx, {"serieMazar": s[:16], "modelos": [modelo]}
    return f


for _cid, _m, _n, _rep in (("lluvia_gfs_paute", "gfs_seamless", "GFS (EE. UU.)", "su sesgo cambió de 1,21 a 1,53 entre temporadas"),
                           ("lluvia_gem_paute", "gem_seamless", "GEM (Canadá)", "su error diario fue casi el doble que el de ECMWF"),
                           ("lluvia_icon_paute", "icon_seamless", "ICON (Alemania)", "ve un tercio de la lluvia y su sesgo es inestable (7,2 en 2026)")):
    _cand_3nov(_cid, _c_lluvia_un_modelo(_m), f"Lluvia del Paute solo con {_n}",
               f"El titular con la lluvia de {_n} en vez de ECMWF, corregida por su sesgo en la cuenca, para saber cuánto pesa el modelo de "
               f"lluvia. Reparo: {_rep}. CONGELADO 2026-12-26, prueba desde el 27 dic; resultado incierto. Leer con ≥ 14 días; solo las 2 "
               "mejores lluvias se cruzarán después con las 5 mejores versiones (no todas con todas: ganarían varias por azar).",
               origen="Luis 2026-12-26")


# ───────────── Auditor 27 dic: cerebros 25 y 27 dic (aprobación permanente de Luis, 7 nov; revisor Claude independiente) ─────────────
def c_pobs5_reparto_coca2(P, ctx, mod):
    """Líder de Mazar 25 dic ('pobs5_reparto_coca2'), aplazado ese día porque la pieza del reparto tenía 5 días (el retador y Gemini Neon:
    la regla pide ≥ 7 por pieza); hoy tiene 7. sin_mem_paute_obs_5d (sin memoria + Paute observado en los días 1–5) y después
    reparto_patron_coca2_sin_auto (patrón histórico + Coca real desde el día 2 + reparto de Amaluza + autoajuste en 1). El reparto va al
    final porque fija el MWh de Mazar de los días 0–1 vía memoria (sin_memoria la borraría). Estricta: si una pieza no corre, no corre."""
    return _combinar(P, ctx, mod, c_sin_mem_paute_obs_5d, c_reparto_patron_coca2_sin_auto)


_cand_3nov("pobs5_reparto_coca2", c_pobs5_reparto_coca2,
           "Sin memoria + Paute observado (días 1–5) + patrón, Coca real desde el día 2, reparto de Amaluza y sin autoajuste",
           "Cerebro 25 dic (líder): las dos piezas tocan cosas distintas (entrada del Paute frente a patrón, Coca y reparto Mazar–Amaluza). "
           "Revisor 27 dic: el reparto de Amaluza no actúa con cota ≥ 2.127 m (desde el 19 dic): mientras siga así, la segunda pieza solo "
           "aporta patrón histórico, Coca real desde el día 2 y autoajuste en 1. Marcador del 27 dic 14:00: sin_mem_paute_obs_5d +7,0 % a 1 "
           "día (7 días, 102 casos; +7,3 % a 7 días) y reparto_patron_coca2_sin_auto +2,3 % a 1 día (7 días, 139 casos; −2,3 % a 7 días con "
           "1 solo día medido). Reparos: Gemini Neon (25 dic) vio error medio alto de las dos piezas "
           "(0,900 y 0,889 m; sesgo +1,47 m a 3 días en la del reparto); elegidas mirando el marcador (sesgo de selección); solo corre "
           "cuando hay subidas prometidas en los días 1–5. CONGELADO 2026-12-27. Espera +2 % a 1 día(s) (el líder prometía +3; prudente).",
           origen="cerebro 2026-12-25")


F_FERIADO_3D = os.path.join(DIR, "feriado_3d.json")


def _registrar_feriado_3d(ts, par, log=print):
    """feriado_3d (líder de Mazar 27 dic, 'ampliar feriado_mazar'; solo registro): para Navidad y Año Nuevo, la víspera, el feriado y el
    día siguiente. Por cada corrida de la mañana de 0 a 3 días antes de la víspera (desglose_7d.json, escrito en su momento), el MWh de
    Mazar que el titular suponía para esos tres días y su suma; cuando el Celec cierra los tres días, los reales, la suma y el faltante
    (real − titular) en MWh y en m³/s·día con la kmz de la cota de cada día (MW por m³/s = 0,00981 × eficiencia × (cota − Amaluza), como
    amaluza_llenado). Para saber si el turbinado de un feriado se compensa en 3 días (24–26 dic: 3.117 / 2.226 / 0 MWh). Reparo del
    retador: Amaluza ya se llenaba desde el 21 dic (crecida) y el máximo fue el 24, laborable: un caso, causa confundida; por eso se
    guarda también Amaluza al cierre de 2 días antes del feriado y su cambio en los 3 días. Solo lee datos escritos antes (sin futuro)."""
    t = _ts_dt(ts); hoy = t.date()
    R = _leer(F_FERIADO_3D, {}) or {}
    prev = {f.get("feriado"): f for f in (R.get("filas") or []) if isinstance(f, dict)}
    d7all = _leer_json_lab(os.path.join(DIR, "desglose_7d.json")) or {}
    cel = _leer_json_lab(F_CELEC_DIA) or {}
    eta = float(par["eficiencia_mazar"])
    filas = []
    for fer in _FERIADOS_MAZAR:
        fd = datetime.fromisoformat(fer).date()
        tres = [(fd + timedelta(days=k)).isoformat() for k in (-1, 0, 1)]
        f = dict(prev.get(fer) or {})
        f.update({"feriado": fer, "dias": tres})
        tit = dict(f.get("titular") or {})
        for k in range(0, 4):                               # corrida de la mañana de k días antes de la víspera
            dk = (fd - timedelta(days=1 + k)).isoformat()
            if dk > hoy.isoformat() or dk in tit: continue
            d7 = d7all.get(dk)
            if not isinstance(d7, dict): continue
            por = {x.get("fecha"): x.get("mazar_mwh_aprox") for x in (d7.get("dias") or []) if isinstance(x, dict)}
            v = [por.get(d) for d in tres]
            if all(isinstance(x, (int, float)) for x in v):
                tit[dk] = {"corrida": d7.get("ts"), "dias_antes_vispera": k, "mazar_mwh": [round(float(x)) for x in v],
                           "suma_mwh": round(sum(float(x) for x in v))}
        f["titular"] = dict(sorted(tit.items()))
        am0 = (cel.get((fd - timedelta(days=2)).isoformat()) or {}).get("am")
        if isinstance(am0, (int, float)): f["amaluza_antes"] = round(float(am0), 2)
        xs = [cel.get(d) or {} for d in tres]
        if all(all(isinstance(x.get(c), (int, float)) for c in ("maz", "c", "am")) for x in xs):
            kmz = [0.00981 * eta * max(20.0, float(x["c"]) - float(x["am"])) for x in xs]
            real = [float(x["maz"]) for x in xs]
            f["real_mwh"] = [round(x) for x in real]; f["real_suma_mwh"] = round(sum(real))
            f["real_m3s_dia"] = round(sum(r / 24.0 / k for r, k in zip(real, kmz)), 1)
            f["kmz_mw_por_m3s"] = [round(k, 3) for k in kmz]
            if isinstance(am0, (int, float)): f["amaluza_cambio_3d_m"] = round(float(xs[-1]["am"]) - float(am0), 2)
            for dk, tt in f["titular"].items():
                tt["faltante_suma_mwh"] = round(sum(real) - tt["suma_mwh"])
                tt["faltante_m3s_dia"] = round(sum((r - m) / 24.0 / k for r, m, k in zip(real, tt["mazar_mwh"], kmz)), 1)
                tt["faltante_feriado_mwh"] = round(real[1] - tt["mazar_mwh"][1])
        filas.append(f)
    _escribir(F_FERIADO_3D, {"actualizado": ts, "que_es": "Víspera, feriado y día siguiente (Navidad y Año Nuevo): MWh de Mazar que el titular "
              "suponía (corridas de la mañana de 0–3 días antes de la víspera) contra el Celec, en MWh y en m³/s·día con la kmz de la cota de "
              "cada día; Amaluza 2 días antes del feriado y su cambio en los 3 días. Solo registro (líder de Mazar 27 dic; un caso no prueba "
              "nada: Amaluza ya se llenaba antes de Navidad).", "filas": filas}, compacto=True)
    log(f"Laboratorio: feriado_3d: {[(f['feriado'], f.get('real_suma_mwh'), len(f.get('titular') or {})) for f in filas]}")


def c_memoria_corta_fase50(P, ctx, mod):
    """Gemini 26 dic (rama candidato/gemini-2026-12-26-memoria_mitad_antisesgo_1d; revisor Claude independiente: APROBADO CON CAMBIOS):
    memoria al 50 % los días 0–1, 25 % el día 2, 10 % el día 3 y 0 desde el día 4. La lista se rellena hasta 5 elementos con el último
    valor (como memoria_desde_dia3): con una memoria corta el robot repite el último valor y el desvanecimiento no ocurriría."""
    mem = ctx.get('memoria')
    if not mem or not isinstance(mem, list):
        return None
    mem = list(mem) + [mem[-1]] * max(0, 5 - len(mem))
    factores = [0.5, 0.5, 0.25, 0.10]
    nueva = [round(float(x or 0.0) * (factores[d] if d < len(factores) else 0.0), 2) for d, x in enumerate(mem)]
    if all(abs(x) < 0.005 for x in nueva):
        nueva = None
    ctx['memoria'] = nueva
    return P, ctx, {'memoria': nueva}


CANDIDATOS["memoria_corta_fase50"] = {"f": c_memoria_corta_fase50, "promocion": "luis", "origen": "Gemini 2026-12-26",
    "nombre": "Memoria al 50 % desvanecida al día 4",
    "hipotesis": "Igual a memoria_mitad a 1–2 días; se mide si recortar la cola de la memoria (25 % el día 2, 10 % el día 3, 0 desde el 4) "
                 "mejora o empeora a 7–14 días. Ojo: los porcentajes son sobre la memoria que ya llega × 0,5 por demanda_real_mem (titular), "
                 "o sea 25 % de la cruda los días 0–1. El marcador del 27 dic no respalda que la memoria cree inercia a 7 días: allí quitarla "
                 "empeora (sin_memoria −4,5 %, memoria_mitad −1,2 %). Hoy 2.141,91 / 2.151,29 m a 7/14 días contra 2.141,93 / 2.150,67 del "
                 "titular. Espera 0 % a 1 día(s) y ±1 % a 7 días (resultado incierto)."}


# ───────────── Auditor 28 dic: comité 28 dic (4b; aprobación permanente de Luis, 7 nov; revisor Claude independiente) ─────────────
_MC_SUBE, _MC_MM = 1.30, 10.0   # caudal del último día cerrado > 1,30 × el del día anterior y lluvia del Paute ese día ≥ 10 mm. CONGELADO 2026-12-28


def c_memoria_mitad_crecida(P, ctx, mod):
    """comite_20261228_2 (idea del comité 28 dic, mazar_tendencia): la memoria de 48 h a la mitad SOLO cuando una crecida real está
    confirmada por dos datos ya cerrados: el caudal de entrada del Celec diario del último día cerrado subió > 30 % frente al día
    anterior (_q_celec_hasta: solo días anteriores a hoy) y la lluvia del Paute de ese mismo día (registro/paute_pronostico.json
    generado HOY = análisis de Open-Meteo de días pasados) fue ≥ 10 mm. Si no se cumple = titular (aplicado = False), así corre en todas
    las corridas. Ojo: la memoria que recibe el laboratorio ya viene × 0,5 por demanda_real_mem (titular); la mitad es sobre esa."""
    ts = mod.get("_ts"); mem = ctx.get("memoria")
    if not ts or not isinstance(mem, list) or not mem:
        return None
    hoy = _ts_dt(ts).date()
    serie = _q_celec_hasta(hoy.isoformat())
    pr = _leer_json_lab(F_PAUTE_PRON) or {}
    if len(serie) < 2 or str(pr.get("generado") or "")[:10] != hoy.isoformat():
        return None
    (d1, q1), (d0, q0) = serie[-1], serie[-2]
    if (hoy - datetime.fromisoformat(d1).date()).days > 1:   # revisor 28 dic: con el Celec atrasado el salto ya no es "en 24 h"
        return P, ctx, {"dia_celec": d1, "aplicado": False, "motivo": "celec_atrasado"}
    por = dict(zip(pr.get("dias") or [], pr.get("lluvia_mm") or []))
    ll = por.get(d1)
    if not isinstance(ll, (int, float)) or q0 <= 0:
        return None
    info = {"dia_celec": d1, "q_dia_m3s": round(q1, 1), "q_dia_previo_m3s": round(q0, 1), "subida": round(q1 / q0 - 1, 3),
            "lluvia_paute_mm": round(float(ll), 1), "umbral_subida": round(_MC_SUBE - 1, 2), "umbral_mm": _MC_MM}
    if q1 <= _MC_SUBE * q0 or float(ll) < _MC_MM:
        return P, ctx, dict(info, aplicado=False)
    nueva = [round(float(x or 0.0) * 0.5, 2) for x in mem]
    ctx["memoria"] = nueva
    return P, ctx, dict(info, aplicado=True, memoria=nueva)


_cand_3nov("memoria_mitad_crecida", c_memoria_mitad_crecida, "Memoria a la mitad solo en crecida confirmada (caudal +30 % y lluvia ≥ 10 mm)",
           "comite_20261228_2 (idea del comité 28 dic, mazar_tendencia): en crecidas rápidas con lluvia fuerte (4–5 dic: 58,2 → 114,8 m³/s "
           "con 27,4 y 19,4 mm en el Paute) la memoria del titular congeló la subida prevista en +0,80 m durante 11 h y dejó −1,1 a −1,5 m. "
           "Solo cuando el caudal del último día cerrado del Celec sube > 30 % frente al día anterior y la lluvia del Paute de ese día es "
           "≥ 10 mm (OJO: no es lluvia medida, es el pronóstico/análisis de Open-Meteo para días ya pasados, media de 2 puntos del Paute; no "
           "hay dato medido a tiempo), la memoria de 48 h pasa a la mitad; el resto de los días = titular. Si el Celec diario viene "
           "atrasado (último día cerrado de hace > 1 día) no actúa. Distinta de memoria_mitad (todos los días), "
           "memoria_shock_reciente (mira el error, no la crecida) y rebote_seco_dia0 (crecidas sin lluvia). Umbrales CONGELADOS 2026-12-28. "
           "Actúa pocos días (se habría activado el 5 y 6 dic): leerlo en los días activados (trayectorias distintas del titular); la "
           "permanencia, que promedia todas las corridas, puede retirarlo por 0 %. Espera +2 % a 1 día(s) (el comité dice +3; prudente).",
           origen="comité 2026-12-28 (comite_20261228_2)")


# ───────────── Auditor 28 dic: Gemini 27 dic (rama candidato/gemini-2026-12-27-mem_25_paute_obs; revisor Claude independiente: APROBADO CON CAMBIOS) ─────────────
def c_mem_25_paute_obs(P, ctx, mod):
    """Gemini 27 dic, armado con piezas por el revisor (resultado idéntico al código de Gemini): memoria_mitad + paute_ajuste_completo
    (factor observado del Paute entero, recortado a 1,5). Si la serie del Paute no cambia = None (no es un clon de memoria_mitad)."""
    s0 = list(ctx.get("serieMazar") or [])
    r = _combinar(P, ctx, mod, c_memoria_mitad, c_paute_ajuste_completo)
    if not r or not r[1].get("serieMazar") or list(r[1]["serieMazar"]) == s0:
        return None
    return r


CANDIDATOS["mem_25_paute_obs"] = {"f": c_mem_25_paute_obs, "promocion": "luis", "origen": "Gemini 2026-12-27",
    "nombre": "Memoria al 25 % + Paute observado entero",
    "hipotesis": "Gemini 27 dic, hipótesis reescrita por el revisor con el marcador pareado del 28 dic: memoria_mitad (la memoria queda al 25 % de "
                 "la cruda mientras demanda_real_mem siga en el titular) + paute_ajuste_completo (factor observado entero, recortado a 1,5; hoy "
                 "1,621 contra 1,117 del titular). De 0 a 5 días coincide con mem_25_paute_obs_5d_subida50_d6 cuando las subidas empiezan el "
                 "día 1; lo nuevo es 7–14 días (sesgo del titular −4,15 m a 14 días; humedo_completo +19,9 % a 14 días). A 1 día el marcador no "
                 "lo respalda (memoria_mitad −1,2 %, sin_mem_paute_obs −2,9 %). Ojo para promoverlo: aplicar_titular corre antes de armar la "
                 "memoria (haría falta MEMORIA_FACTOR). Espera 0 % a 1 día(s) y +5 % a 14 días."}


# ───────────── Auditor 31 dic: cerebros 31 dic (aprobación permanente de Luis, 7 nov; revisor Claude independiente) ─────────────
_OR_C31D = "cerebro 2026-12-31"


def c_eta_media_coca_desvio_25(P, ctx, mod):
    """Retador de Mazar 31 dic (idea 1): mazar_media_2d_eta_media (Mazar 48 h = media de 2 laborales con la eficiencia medida) +
    _coca_desvio_25 (serie del río Coca 1 + 0,75·(x − 1)). Estricta: si una pieza no corre, no corre."""
    return _combinar(P, ctx, mod, c_mazar_media_2d_media_eta, _coca_desvio_25)


def c_mem25_paute_obs_coca_mitad(P, ctx, mod):
    """Líder de Mazar 31 dic (idea 3): mem_25_paute_obs (memoria × 0,5 sobre la del titular + factor observado del Paute entero,
    recortado a 1,5; None si la serie del Paute no cambia) + _coca_desvio_mitad (serie del Coca 1 + 0,5·(x − 1))."""
    return _combinar(P, ctx, mod, c_mem_25_paute_obs, _coca_desvio_mitad)


_MSI_DESDE = 3   # día desde el que actúa. CONGELADO 2026-12-31


def c_memoria_sin_inversion(P, ctx, mod):
    """Retador de Mazar 31 dic (idea 2, 'memoria_sin_inversion'): desde el día 3, en los días en que el balance físico del titular
    (entrada − turbinado de Mazar, media de los 4 pasos de 6 h del día, mod["_tit_bal_media"], calculado en ESTA corrida; sin la
    memoria en la entrada; el turbinado la refleja un poco por la cota) es negativo, la inyección positiva de la memoria de 48 h se lleva a 0. Días 0–2, días con balance ≥ 0 y memoria
    negativa = titular. Si no cambia ningún día corre igual que el titular (aplicado = False), para no perder casos pareados."""
    mem, bal = ctx.get("memoria"), mod.get("_tit_bal_media")
    if not isinstance(mem, list) or not mem or not isinstance(bal, list) or not bal:
        return None
    nueva, dias = [float(x or 0.0) for x in mem], []
    for k in range(_MSI_DESDE, min(len(nueva), len(bal))):
        if isinstance(bal[k], (int, float)) and bal[k] < 0 and nueva[k] > 0:
            nueva[k] = 0.0; dias.append(k)
    if not dias:   # revisor: sin cambios, la memoria tal cual (idéntico al titular)
        return P, ctx, {"memoria": list(mem), "aplicado": False, "dias_sin_memoria": []}
    nueva = [round(x, 3) for x in nueva]
    ctx["memoria"] = nueva
    return P, ctx, {"memoria": nueva, "aplicado": bool(dias), "dias_sin_memoria": dias}


CANDIDATOS["coca_desvio_25"] = {"f": _coca_desvio_25, "promocion": "luis", "origen": _OR_C31D + " (pieza de eta_media_coca_desvio_25)",
    "nombre": "Desvío del Coca al 75 %",
    "hipotesis": "Pieza suelta de eta_media_coca_desvio_25 (retador de Mazar 31 dic): la serie del río Coca conserva el 75 % de su desvío "
                 "respecto de 1, en todos los días (1 + 0,75·(x − 1)). Hasta hoy solo corría combinada (mem_25_coca_desvio_25 +13,5 % a 14 "
                 "días con 5 días; sin_mem_coca_desvio_25 +14,5 %); su versión al 50 %, coca_desvio_mitad, va +35 % a 14 días con 7 días y "
                 "0 % a 1 día. Espera 0 % a 1 día(s) y +5 % a 14 días."}
CANDIDATOS["eta_media_coca_desvio_25"] = {"f": c_eta_media_coca_desvio_25, "promocion": "luis", "origen": _OR_C31D,
    "nombre": "Mazar media de 2 laborales (eficiencia medida) + desvío del Coca al 75 %",
    "hipotesis": "Retador de Mazar 31 dic: mazar_media_2d_eta_media es el que más gana a 1 día en el marcador (+39,9 %, 8 días, 165 casos) "
                 "pero contra el titular actual (con demanda_real_mem) empeora −18,6 % a 14 días según listos.py (el marcador, que lo mide contra las trayectorias guardadas del titular, da +1,7 %); el desvío del Coca al 75 % es la pieza que mejora 14 días "
                 "(sin_mem_coca_desvio_25 +14,5 %). Juntas deberían conservar la ganancia a 1 día sin perder a 14. Espera +15 % a 1 día(s) "
                 "y no empeorar a 14 días (prudente: la calibración dice que prometemos de más)."}
CANDIDATOS["mem25_paute_obs_coca_mitad"] = {"f": c_mem25_paute_obs_coca_mitad, "promocion": "luis", "origen": _OR_C31D,
    "nombre": "Memoria al 25 % + Paute observado entero + desvío del Coca a la mitad",
    "hipotesis": "Líder de Mazar 31 dic: bajar la memoria gana a 1 día (mem_25_paute_obs +21 % con 3 días; memoria_shock_reciente +27 %) y "
                 "el Coca a medio camino corrige el largo plazo (mem_25_coca_mitad +36,7 % a 14 días con 8 días). El líder pedía programarla el "
                 "4 ene, cuando mem_25_paute_obs cumpla 7 días; se programa hoy para que llegue antes a 14 días (no cambia lo publicado). "
                 "Si la serie del Paute no cambia no corre (como mem_25_paute_obs). Espera +10 % a 1 día(s) y +5 % a 14 días."}
CANDIDATOS["memoria_sin_inversion"] = {"f": c_memoria_sin_inversion, "promocion": "luis", "origen": _OR_C31D,
    "nombre": "Memoria sin caudal fantasma cuando el embalse pierde agua (desde el día 3)",
    "hipotesis": "Retador de Mazar 31 dic: en la corrida de las 05 h del 31 dic, en los días 4–7 el balance físico (entrada − turbinado) era "
                 "negativo (−1,7 / −5,5 / −3,3 / −9,7 m³/s) y la memoria inyectaba +18,5 / +14,1 / +9,7 / +12,8 m³/s: el embalse 'subía' "
                 "perdiendo agua y la cota a 7 días quedó 2,27 m sobre sus piezas. Desde el día 3, en los días con balance negativo del "
                 "titular (calculado en la misma corrida, sin datos del futuro), la memoria positiva pasa a 0; el resto = titular. Umbral y "
                 "día de inicio CONGELADOS 2026-12-31. Revisor: la cota a 3 días es la del instante t = 3, así que 1–3 días quedan iguales al "
                 "titular. Espera +5 % a 5 y 7 días y 0 % a 1 día(s) (la hipótesis del retador pedía ≥ 10 %)."}
