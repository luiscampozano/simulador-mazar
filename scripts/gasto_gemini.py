"""Gasto de Gemini en el simulador de Mazar (revisor + segundo auditor), con tope mensual propio.
Luis (30 oct): "iterar a lo loco cuidando el gasto de Gemini". Topes: desde US$ 1 en el mes solo Flash (más barato);
desde US$ 4 no se llama a Gemini (el ciclo sigue con Claude). Separado del tope del clima (datalab-ec: US$ 5 / 8).
Archivo: laboratorio/gasto_gemini.json {"AAAA-MM": {"usd", "llamadas", "por_quien": {...}}}."""
import json, os
from datetime import datetime, timedelta, timezone

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
F = os.path.join(RAIZ, "laboratorio", "gasto_gemini.json")
# US$ por millón de tokens (entrada, salida). 29 dic: Argón y Carbon 4/20 desde el 1 dic (la tabla seguía en 2/10: diciembre se anotó a la
# mitad); desde el 15 dic Google responde con Carbon lo que se pide a Argón. Flash se duplica el 1 ene 2027.
PRECIO = {"gemini-4-argon": (4.00, 20.00), "gemini-4-carbon": (4.00, 20.00), "gemini-4-neon": (3.00, 15.00),
          "gemini-helium": (1.50, 7.50), "gemini-4-helium": (1.50, 7.50), "gemini-4-hydrogen": (1.50, 7.50), "gemini-3.8-flash": (0.75, 3.75)}
CAMBIOS_PRECIO = [("2027-01-01", "gemini-3.8-flash", (1.50, 7.50))]
SOLO_FLASH, PARAR = 6.0, 7.0   # Luis (5 nov): Argón hasta US$ 6 (+1), tope US$ 7. Antes: Luis (1 nov): pone la diferencia para el equipo; total Gemini ≈ US$ 40/mes (clima 34 + Mazar 6)
EC = timezone(timedelta(hours=-5))


def _mes():
    return datetime.now(EC).strftime("%Y-%m")


def precio(modelo, dia=None):
    """Precio vigente del modelo ese día; uno desconocido se cobra como el más caro (mejor contar de más que de menos)."""
    dia = dia or datetime.now(EC).date().isoformat()
    p = PRECIO.get(modelo) or max(PRECIO.values())
    for desde, m, nuevo in CAMBIOS_PRECIO:
        if m == modelo and dia >= desde: p = nuevo
    return p


def _leer():
    try:
        return json.load(open(F, encoding="utf-8"))
    except Exception:
        return {}


def gasto_mes():
    return float((_leer().get(_mes()) or {}).get("usd", 0))


def modelos(lista):
    """Filtra la lista de modelos según el gasto del mes."""
    g = gasto_mes()
    if g >= PARAR:
        print(f"Gemini: tope del mes alcanzado (US$ {g:.2f} ≥ {PARAR}); no se llama")
        return []
    if g >= SOLO_FLASH:
        print(f"Gemini: US$ {g:.2f} este mes → solo Flash")
        return [m for m in lista if "flash" in m]
    return list(lista)


def real(pedido, d):
    """El modelo que de verdad respondió (modelVersion); si no es el pedido, avisa y se cobra por el real (15 dic: Argón → Carbon)."""
    v = str((d or {}).get("modelVersion") or "").replace("models/", "")
    if not v or v.startswith(pedido) or (pedido == "gemini-helium" and v.startswith("gemini-4-helium")): return pedido
    base = next((m for m in sorted(PRECIO, key=len, reverse=True) if v == m or v.startswith(m + "-")), None)
    if base == pedido: return pedido
    print(f"::warning::Gemini: se pidió {pedido} y respondió {v}" + ("" if base else " (sin precio en la tabla)"))
    return base or v   # sin precio: precio() lo cobra como el más caro


def anotar(quien, modelo, uso, factor=1.0):
    """factor=0.5 para el modo lote (Batch API: mitad de precio)."""
    pe, ps = precio(modelo)
    usd = factor * (uso.get("promptTokenCount", 0) * pe + (uso.get("candidatesTokenCount", 0) + uso.get("thoughtsTokenCount", 0)) * ps) / 1e6
    d = _leer(); m = d.setdefault(_mes(), {"usd": 0.0, "llamadas": 0, "por_quien": {}})
    m["usd"] = round(m["usd"] + usd, 5); m["llamadas"] += 1
    q = m["por_quien"].setdefault(quien, {"usd": 0.0, "llamadas": 0})
    q["usd"] = round(q["usd"] + usd, 5); q["llamadas"] += 1
    os.makedirs(os.path.dirname(F), exist_ok=True)
    json.dump(d, open(F, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"Gemini ({modelo}): US$ {usd:.4f} · Mazar en el mes US$ {m['usd']:.2f}")
    return usd
