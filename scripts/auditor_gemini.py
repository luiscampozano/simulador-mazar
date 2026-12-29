"""Segundo auditor: Gemini propone hasta 3 candidatos nuevos al día para el laboratorio de Mazar (Claude audita a diario).
Lee el manual del ciclo (laboratorio/GEMINI.md), las ideas de Luis (IDEAS.md), el marcador, el código del laboratorio y
del robot, y propone UNA función candidata. El script la valida (sin importaciones ni acceso a archivos/red, solo
cálculo sobre copias de P/ctx), la prueba con los datos de hoy y, si pasa, la deja lista en el repo para que el
workflow la suba a una rama candidato/gemini-<fecha>-<id>. Claude (auditor de las 14:36) la revisa con un Claude
independiente y la integra solo si los dos están de acuerdo. Nunca cambia el titular.
Salida: laboratorio/propuestas/AAAA-MM-DD.json (propuesta, validación y prueba) y, si pasa, el cambio en laboratorio.py.

Modo lote (Luis 23 nov, "opción 2"): `--lote` usa la Batch API de Gemini (mitad de precio, entrega en minutos u horas,
máximo 24 h). Cada corrida primero RECOGE el lote pendiente (laboratorio/lote_gemini.json) y, si no hay pendiente ni
propuesta de hoy, ENVÍA el de hoy. Sin --lote funciona como antes (llamada directa)."""
import ast, json, os, re, sys
from datetime import datetime, timedelta, timezone

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(RAIZ, "scripts"))
import gasto_gemini as GG
EC = timezone(timedelta(hours=-5))
MODELOS = ["gemini-helium", "gemini-3.8-flash"]   # Luis 29 dic: nada en Argón ni Carbon (antes Argón)
PERMITIDOS = {"min", "max", "abs", "round", "len", "range", "list", "dict", "float", "int", "sum", "enumerate", "zip", "sorted", "math", "None", "True", "False", "isinstance", "all", "any", "bool", "tuple", "reversed"}
# Auditor 17 dic: eran 6.000 tokens, que incluyen lo que Argon piensa (sospecha de por qué el lote llegó vacío el 16 y el 17; se confirma
# con "fin" en la propuesta). Costo extra máximo en lote: US$ 0,05 al día; los topes del mes (gasto_gemini.py) no cambian.
SALIDA_ARGON = 32000   # ver nota del 21 dic abajo (antes 16000)
# Auditor 19 dic: los lotes del 18 y 19 llegaron vacíos con thoughtsTokenCount = 16000 (MAX_TOKENS): Argon gasta todo el límite
# pensando. Se acota lo que piensa a la mitad, así quedan ≥ 8.000 tokens para el texto. (El 21 dic se subió el límite total: ver abajo.)
PENSAR_ARGON = 8000
# Auditor 21 dic: el lote del 20 dic volvió a terminar MAX_TOKENS con thoughtsTokenCount = 16000 pese al thinkingBudget de 8.000
# (Argon no respeta el presupuesto en lote). Se sube el límite total a 32.000 para que quede espacio al texto después de pensar.
# Costo extra máximo ~US$ 0,1 por lote; los topes del mes (gasto_gemini.py: solo Flash desde US$ 6, nada desde 7) no cambian.
# Revisar thoughtsTokenCount y "fin" del lote del 21–22 dic: si Argon piensa también los 32.000, cambiar de enfoque.


# Auditor 23 dic: el lote del 22 dic también terminó MAX_TOKENS con thoughtsTokenCount = 32.001 (= el límite): en lote Argon piensa hasta
# agotar cualquier límite (5 lotes vacíos seguidos, 18–22 dic). En llamada directa Argon sí responde (detector del clima, 23 dic, con
# 18.000 y sin thinkingConfig). Cambio de enfoque: si el lote vuelve vacío por MAX_TOKENS, en la misma corrida se hace UNA llamada directa
# (sin thinkingConfig, como el detector). Costo extra máximo ~US$ 0,3–0,5 ese día; los topes del mes (gasto_gemini.py) se respetan igual.


def _config(m, directo=False):
    if "flash" in m:
        # Auditor 26 dic: el 25 dic Argon directo agotó los 240 s y el respaldo Flash terminó MAX_TOKENS con solo 2.715 caracteres
        # (su razonamiento se comió los 24.000): se sube a 48.000. Esa llamada costó US$ 0,17; el extra máximo es otro tanto y los
        # topes del mes (gasto_gemini.py) no cambian.
        return {"temperature": 0.6, "maxOutputTokens": 48000}
    if directo or m == "gemini-helium":   # 29 dic: Helio va sin thinkingBudget (con Argón en lote no se respetaba)
        return {"temperature": 0.6, "maxOutputTokens": SALIDA_ARGON}
    return {"temperature": 0.6, "maxOutputTokens": SALIDA_ARGON, "thinkingConfig": {"thinkingBudget": PENSAR_ARGON}}


def leer(p, n=60000):
    try:
        t = open(os.path.join(RAIZ, p), encoding="utf-8").read()
        return t if len(t) <= n else t[:n] + "\n…(recortado)"
    except Exception as e:
        return f"(no se pudo leer {p}: {e})"


def gemini(texto, directo=False):
    import urllib.request, urllib.error, time
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key: return None, None
    for m in GG.modelos(MODELOS):
        # auditor 22 nov: con Flash (por el tope) las respuestas del 20–22 nov llegaron cortadas a ~600 caracteres (el
        # razonamiento interno se come los 6.000 tokens de salida) → "respuesta sin JSON". Flash cobra poco por token.
        cuerpo = json.dumps({"contents": [{"role": "user", "parts": [{"text": texto}]}],
                             "generationConfig": _config(m, directo)}).encode()
        for i in range(1 if directo else 3):   # revisor 23 dic: el respaldo directo hace un solo intento por modelo (cabe en el timeout)
            if i: time.sleep(20 * i)
            try:
                req = urllib.request.Request(f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent", data=cuerpo,
                                             headers={"Content-Type": "application/json", "x-goog-api-key": key})
                with urllib.request.urlopen(req, timeout=240) as r:
                    d = json.load(r)
                GG.anotar("auditor", GG.real(m, d), d.get("usageMetadata", {}))
                c0 = d["candidates"][0]
                if c0.get("finishReason") not in (None, "STOP"): print(m, "terminó por", c0.get("finishReason"), file=sys.stderr)
                return m, "".join(p.get("text", "") for p in (c0.get("content") or {}).get("parts") or [])
            except urllib.error.HTTPError as e:
                print(m, "HTTP", e.code, file=sys.stderr)
                if e.code not in (500, 503): break
            except Exception as e:
                print(m, e, file=sys.stderr)
    return None, None


def validar(cid, codigo):
    """Solo se acepta una función pura: sin import, sin open/exec/eval, sin atributos especiales, sin red ni archivos."""
    if not re.fullmatch(r"[a-z][a-z0-9_]{2,40}", cid or ""): return "id inválido"
    arbol = ast.parse(codigo)
    if len(arbol.body) != 1 or not isinstance(arbol.body[0], ast.FunctionDef) or arbol.body[0].name != f"c_{cid}":
        return f"debe ser una sola función llamada c_{cid}"
    args = [a.arg for a in arbol.body[0].args.args]
    if args != ["P", "ctx", "mod"]: return "la firma debe ser (P, ctx, mod)"
    for n in ast.walk(arbol):
        if isinstance(n, (ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal, ast.Lambda, ast.ClassDef, ast.AsyncFunctionDef, ast.With, ast.Try)):
            return f"no se permite {type(n).__name__}"
        if isinstance(n, ast.Attribute) and (n.attr.startswith("_") or n.attr in ("system", "popen", "remove", "write")):
            return f"atributo no permitido: {n.attr}"
        if isinstance(n, ast.Name) and n.id in ("open", "exec", "eval", "compile", "__import__", "globals", "locals", "getattr", "setattr", "os", "sys", "subprocess", "json"):
            return f"nombre no permitido: {n.id}"
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id not in PERMITIDOS and n.func.id != f"c_{cid}":
            return f"función no permitida: {n.func.id}"
    return None


def probar(cid, codigo):
    import math, robot, laboratorio as L
    entorno = {"math": math, "__builtins__": {k: __builtins__[k] if isinstance(__builtins__, dict) else getattr(__builtins__, k)
                                               for k in ("min", "max", "abs", "round", "len", "range", "list", "dict", "float", "int", "sum", "enumerate", "zip", "sorted", "isinstance", "all", "any", "bool", "tuple", "reversed")}}
    exec(compile(codigo, "candidato", "exec"), entorno)
    f = entorno[f"c_{cid}"]
    d = json.load(open(os.path.join(RAIZ, "datos.json"), encoding="utf-8")); m = d["modelo"]; hoy = d["hoy"]
    P = {"qMazar": hoy["qMazar"], "qCoca": hoy["qCoca"], "wPaute": "auto", "wCoca": "auto", "demanda": hoy["dBase"] + 50 * (hoy["tCosta"] - 32),
         "cut": hoy["cut"], "imp": hoy["imp"], "therm": hoy["therm"], "other": hoy["other"]}
    ctx = {"cota": d["cota"], "diaSemana0": m["diaSemana0"], "amaluzaCota": m["amaluzaCota"], "amaluzaRitmo": m["amaluzaRitmo"],
           "deltaDia": m["deltaDia"], "cutDias": m["cutDias"], "cutPlan": m.get("cutPlan"), "feriados": m.get("feriados"), "serieMazar": m["serieMazar"], "serieCoca": m["serieCoca"],
           "ccsFactor": m.get("ccsFactor"), "otrasRios": m.get("otrasRios"), "ajuste": m.get("ajuste"), "memoria": m.get("memoria")}
    P0, c0 = L._copia(P), L._copia(ctx)
    r = f(L._copia(P), L._copia(ctx), L._copia(m))
    if r is None: return {"ok": True, "nota": "devuelve None con los datos de hoy (no aplica hoy)"}
    if not (isinstance(r, tuple) and len(r) == 3 and isinstance(r[2], dict)): return {"ok": False, "nota": "debe devolver (P, ctx, cambios_mod) o None"}
    dt, _ = robot.simular_py(P0, c0, m, horizonte=14)
    dc, _ = robot.simular_py(r[0], r[1], m, horizonte=14)
    v = [round(x["cota"], 2) for x in dc]
    if not all(2090 <= x <= 2160 for x in v): return {"ok": False, "nota": f"cotas fuera de rango: {v}"}
    return {"ok": True, "titular_1_7_14": [round(dt[h]["cota"], 2) for h in (1, 7, 14)], "candidato_1_7_14": [v[1], v[7], v[14]],
            "cambios_mod": sorted(r[2].keys())}


def armar_texto():
    import laboratorio as L
    existentes = "\n".join(f"- {k}: {c.get('hipotesis', '')}" for k, c in sorted(L.CANDIDATOS.items()))
    texto = (leer("laboratorio/GEMINI.md") + "\n\n# TU PAPEL HOY: SEGUNDO AUDITOR (PROPONES, NO REVISAS)\n"
             "Luis quiere MUCHOS modelos en sombra en paralelo. Propón HASTA 3 candidatos nuevos, distintos entre sí, que puedan "
             "acercar el error típico a 1 día a 5 cm (meta de Luis) sin empeorar a 7 y 14 días. Básate en el marcador (dónde y "
             "cuándo falla el titular, sesgo por plazo, importancia_1d), en datos.json (aciertos.por_horizonte, recientes_1d), en "
             "las ideas de Luis (IDEAS.md) y en cómo el robot arma P y ctx. Vale variar la fuerza de un mecanismo existente, "
             "combinar dos candidatos o proponer uno nuevo. No repitas los que ya existen (con su hipótesis):\n" + existentes + "\n"
             "Reglas del código: cada uno es una sola función `def c_<id>(P, ctx, mod):` que modifica SOLO sus argumentos (ya son "
             "copias) y devuelve (P, ctx, cambios_mod) o None si hoy no aplica; cambios_mod = campos de datos.json (bloque modelo) que "
             "la página necesitaría para hacer el mismo cálculo. mod['aciertos'] es el de la corrida anterior. Sin import, sin "
             "archivos, sin red; solo aritmética, min/max/abs/round/len/range/list/dict/tuple/sum/sorted/reversed/enumerate/zip/"
             "isinstance/all/any/bool y math. No llames a funciones de laboratorio.py (copia lo que necesites). Nada de datos del futuro. "
             "promocion: \"auto\" solo si usa el mismo mecanismo con otra fuerza o mezcla series existentes; si es un mecanismo nuevo, \"luis\".\n"
             "Responde SOLO con JSON: {\"propuestas\": [{\"id\": \"snake_case\", \"nombre\": \"nombre corto en español\", "
             "\"hipotesis\": \"una frase medible\", \"promocion\": \"auto|luis\", \"por_que\": \"2-4 frases con los datos\", "
             "\"codigo\": \"def c_<id>(P, ctx, mod): ...\"}]} (lista vacía si hoy no hay ideas que valgan la pena).\n\n"
             "# IDEAS.md\n" + leer("laboratorio/IDEAS.md", 8000) + "\n\n# marcador.json\n" + leer("laboratorio/marcador.json", 25000)
             + "\n\n# datos.json → modelo.aciertos\n" + json.dumps((json.load(open(os.path.join(RAIZ, "datos.json"), encoding="utf-8")).get("modelo") or {}).get("aciertos"), ensure_ascii=False)[:6000]
             + "\n\n# scripts/laboratorio.py\n```python\n" + leer("scripts/laboratorio.py", 45000) + "\n```\n\n# scripts/robot.py (cómo se arman P y ctx)\n```python\n"
             + leer("scripts/robot.py", 90000) + "\n```")
    return texto


def main():
    hoy = datetime.now(EC).date().isoformat()
    modelo, resp = gemini(armar_texto())
    procesar(hoy, modelo, resp)


def procesar(hoy, modelo, resp, extra=None):
    import laboratorio as L
    reg = {"fecha": hoy, "modelo": modelo, "gasto_mes_usd": round(GG.gasto_mes(), 3), **(extra or {})}
    os.makedirs(os.path.join(RAIZ, "laboratorio", "propuestas"), exist_ok=True)
    out = os.path.join(RAIZ, "laboratorio", "propuestas", hoy + ".json")
    if os.path.exists(out):   # 23 nov: dos corridas el mismo día; la segunda no pisa el registro de la primera
        out = os.path.join(RAIZ, "laboratorio", "propuestas", hoy + datetime.now(EC).strftime("-%H%M") + ".json")
    def guardar():
        json.dump(reg, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    if not resp:
        reg["estado"] = reg.pop("estado_extra", None) or "gemini no respondió (o tope de gasto)"; guardar(); print(reg); return
    try:
        props = json.loads(re.search(r"\{.*\}", resp, re.S).group(0)).get("propuestas") or []
    except Exception:
        reg.update({"estado": "respuesta sin JSON", "crudo": resp[:3000]}); guardar(); print(reg); return
    reg["propuestas"] = []
    s = open(os.path.join(RAIZ, "scripts", "laboratorio.py"), encoding="utf-8").read()
    vistos, aceptadas = set(L.CANDIDATOS), []
    for p in props[:3]:
        if not isinstance(p, dict):
            reg["propuestas"].append({"propuesta": str(p)[:500], "estado": "no es un objeto"}); continue
        cid = p.get("id"); r = {"propuesta": p}
        if cid is not None and not isinstance(cid, str): cid = None
        if not cid:
            r["estado"] = "sin id"
        elif cid in vistos:
            r["estado"] = "ya existe"
        else:
            try:
                err = validar(cid, p.get("codigo", ""))
            except Exception as e:   # revisor 24 nov: código con error de sintaxis no debe tumbar el script (en modo lote lo atascaba)
                err = f"no se pudo analizar: {e}"
            if err:
                r["estado"] = "rechazada por validación: " + err
            else:
                try:
                    prueba = probar(cid, p["codigo"])
                except Exception as e:
                    prueba = {"ok": False, "nota": f"error al probar: {e}"}
                r["prueba"] = prueba
                if not prueba.get("ok"):
                    r["estado"] = "rechazada en la prueba"
                else:
                    r["estado"] = "lista para revisión de Claude"
                    ent = (f'CANDIDATOS["{cid}"] = {{"f": c_{cid}, "promocion": {json.dumps("luis" if p.get("promocion") == "luis" else "auto")}, '
                           f'"origen": "Gemini {hoy}", "nombre": {json.dumps(p.get("nombre") or cid, ensure_ascii=False)}, '
                           f'"hipotesis": {json.dumps(p.get("hipotesis", ""), ensure_ascii=False)}}}\n\n\n')
                    s = s.replace("\ndef aplicar_titular(", "\n" + p["codigo"].rstrip() + "\n\n\n" + ent + "def aplicar_titular(", 1)
                    vistos.add(cid); aceptadas.append(cid)
        reg["propuestas"].append(r)
    reg["estado"] = f"{len(aceptadas)} de {len(props[:3])} listas para revisión" if props else "sin propuestas hoy"
    if aceptadas:
        open(os.path.join(RAIZ, "scripts", "laboratorio.py"), "w", encoding="utf-8").write(s)
        reg["rama"] = f"candidato/gemini-{hoy}-{aceptadas[0][:40]}"   # única por candidato (23 nov: chocaba al correr 2 veces el mismo día)
        open(os.path.join(RAIZ, ".rama_candidato"), "w").write(reg["rama"])
    guardar()
    print(json.dumps(reg, ensure_ascii=False, indent=1)[:5000])


# ---------- Modo lote (Batch API) ----------
F_LOTE = os.path.join(RAIZ, "laboratorio", "lote_gemini.json")
API = "https://generativelanguage.googleapis.com/v1beta/"


def _api(ruta, cuerpo=None):
    import urllib.request
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    req = urllib.request.Request(API + ruta, data=json.dumps(cuerpo).encode() if cuerpo is not None else None,
                                 headers={"Content-Type": "application/json", "x-goog-api-key": key})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r)


def _buscar(d, clave):
    """Primer valor de `clave` en el JSON (la documentación no es clara en qué nivel vienen state e inlinedResponses)."""
    if isinstance(d, dict):
        if clave in d: return d[clave]
        for v in d.values():
            x = _buscar(v, clave)
            if x is not None: return x
    elif isinstance(d, list):
        for v in d:
            x = _buscar(v, clave)
            if x is not None: return x
    return None


def _respuestas(d):
    r = _buscar(d, "inlinedResponses")
    while isinstance(r, dict) and "inlinedResponses" in r: r = r["inlinedResponses"]
    return r if isinstance(r, list) else []


def recoger():
    try:
        p = json.load(open(F_LOTE, encoding="utf-8"))
    except Exception:
        return None
    edad_h = (datetime.now(EC) - datetime.fromisoformat(p["enviado"])).total_seconds() / 3600
    try:
        d = _api(p["nombre"])
    except Exception as e:   # revisor 24 nov: un error permanente (404, clave) no debe atascar el auditor
        print("lote: no se pudo consultar", p.get("nombre"), e, file=sys.stderr)
        if edad_h <= 26: return p
        d = {"state": f"ERROR_CONSULTA: {str(e)[:120]}"}
    est = str(_buscar(d, "state") or "")
    extra = {"lote": {"nombre": p["nombre"], "enviado": p["enviado"], "recogido": datetime.now(EC).isoformat(timespec="minutes"), "estado_lote": est}}
    if "SUCCEEDED" in est:
        rs = _respuestas(d); r0 = (rs[0] if rs else {}) or {}
        resp_obj = r0.get("response") or {}
        if resp_obj.get("usageMetadata"): GG.anotar("auditor_lote", GG.real(p["modelo"], resp_obj), resp_obj["usageMetadata"], factor=0.5)
        c0 = (resp_obj.get("candidates") or [{}])[0] or {}
        texto = "".join(x.get("text", "") for x in (c0.get("content") or {}).get("parts") or [])
        if r0.get("error"): extra["lote"]["error"] = r0["error"]
        # Auditor 17 dic: el 16 y el 17 el lote terminó y se cobró pero llegó sin texto; se guarda por qué terminó y cuántos tokens usó
        um = resp_obj.get("usageMetadata") or {}
        extra["lote"].update({"fin": c0.get("finishReason"), "tokens": {k: um.get(k) for k in ("promptTokenCount", "candidatesTokenCount", "thoughtsTokenCount")}})
        if not texto:
            mot = c0.get("finishReason") or (resp_obj.get("promptFeedback") or {}).get("blockReason") or "no lo dice"
            extra["estado_extra"] = f"el lote terminó sin texto (motivo: {mot})"
        os.remove(F_LOTE); _procesar_seguro(p, texto or None, extra)
        # Auditor 24 dic: el lote del 23 dic SÍ trajo texto (2.524 tokens tras 29.476 de razonamiento) pero el JSON quedó cortado por
        # MAX_TOKENS → "respuesta sin JSON" y no se hizo la llamada directa. Ahora el respaldo corre también si el texto no trae JSON válido.
        if c0.get("finishReason") == "MAX_TOKENS" and not _json_ok(texto):   # auditor 23 dic: ver nota junto a _config
            try:
                print("lote vacío o cortado por MAX_TOKENS: se hace una llamada directa")
                modelo, resp = gemini(armar_texto(), directo=True)
                procesar(datetime.now(EC).date().isoformat(), modelo, resp, {"via": "llamada directa tras lote vacío o cortado (MAX_TOKENS)"})
            except Exception as e:
                print("llamada directa tras lote vacío falló:", e, file=sys.stderr)
        return None
    if any(x in est for x in ("FAILED", "CANCELLED", "EXPIRED", "ERROR_CONSULTA")) or edad_h > 26:
        os.remove(F_LOTE)
        if edad_h > 26 and "ERROR" not in est:
            try: _api(p["nombre"] + ":cancel", {})   # que no termine y se cobre sin quedar anotado
            except Exception: pass
        _procesar_seguro(p, None, extra | {"estado_extra": f"lote {est or 'sin estado'} ({edad_h:.0f} h)"}); return None
    print(f"lote {p['nombre']}: {est or 'sin estado'} ({edad_h:.1f} h); se recoge en la próxima corrida"); return p


def _json_ok(texto):
    """True si el texto trae un objeto JSON que se puede leer (lo mismo que exige procesar())."""
    try:
        return isinstance(json.loads(re.search(r"\{.*\}", texto or "", re.S).group(0)), dict)
    except Exception:
        return False


def _procesar_seguro(p, texto, extra):
    """Pase lo que pase, queda un registro de propuesta y el lote no se vuelve a recoger."""
    try:
        procesar(p["fecha"], p["modelo"], texto, extra)
    except Exception as e:
        out = os.path.join(RAIZ, "laboratorio", "propuestas", p["fecha"] + datetime.now(EC).strftime("-%H%M") + ".json")
        json.dump({"fecha": p["fecha"], "modelo": p["modelo"], **extra, "estado": f"error al procesar: {str(e)[:300]}",
                   "crudo": (texto or "")[:3000]}, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print("lote: error al procesar", e, file=sys.stderr)


def enviar():
    import urllib.error
    hoy = datetime.now(EC).date().isoformat()
    if os.path.exists(os.path.join(RAIZ, "laboratorio", "propuestas", hoy + ".json")):
        print("ya hay propuesta de hoy"); return
    if not os.environ.get("GEMINI_API_KEY", "").strip(): print("sin GEMINI_API_KEY"); return
    ms = GG.modelos(MODELOS)
    if not ms: return
    texto, d, dudoso = armar_texto(), None, False
    for m in ms:   # 29 dic: si el modelo no acepta el lote, se prueba el siguiente (Flash)
        cuerpo = {"batch": {"display_name": f"auditor-mazar-{hoy}", "input_config": {"requests": {"requests": [
            {"request": {"contents": [{"role": "user", "parts": [{"text": texto}]}],
                         "generationConfig": _config(m)},
             "metadata": {"key": "auditor"}}]}}}}
        try:
            d = _api(f"models/{m}:batchGenerateContent", cuerpo); break
        except urllib.error.HTTPError as e:
            print("lote:", m, "HTTP", e.code, file=sys.stderr)
        except Exception as e:   # corte de red o demora: el lote pudo quedar creado, así que no se prueba otro modelo (no pagar dos veces)
            print("lote:", m, repr(e)[:200], file=sys.stderr); dudoso = True; break
    if d is None:   # queda registro, para que no pase en silencio; si nadie lo aceptó, la próxima corrida lo reintenta; si fue un corte de red, hoy ya no (pudo quedar creado)
        out = os.path.join(RAIZ, "laboratorio", "propuestas", hoy + ("" if dudoso else datetime.now(EC).strftime("-%H%M")) + ".json")
        json.dump({"fecha": hoy, "modelo": m, "estado": "no se pudo enviar el lote"}, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print("::error::lote: no se pudo enviar"); return
    nombre = d.get("name") or _buscar(d, "name")
    if not isinstance(nombre, str) or not nombre.startswith("batches/"):
        print("lote: la respuesta no trae el nombre del lote; no se guarda", json.dumps(d)[:300], file=sys.stderr); return
    json.dump({"nombre": nombre, "modelo": m, "fecha": hoy, "enviado": datetime.now(EC).isoformat(timespec="minutes")},
              open(F_LOTE, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("lote enviado:", nombre, m)


if __name__ == "__main__":
    if "--lote" in sys.argv:
        if recoger() is None:
            enviar()
    else:
        main()
