"""🔊 Pronóstico hablado por ciudad (Luis, 20 dic 2026). Corre 2 veces al día en el repo público.

Lee los datos que la página ya publica (/d/c/clima.json = hora a hora; /d/c/prob.json = días con lluvia fuerte),
arma un texto corto por ciudad con las MISMAS reglas que el modo simple (probabilidades en múltiplos de 5 hacia abajo,
niveles de lluvia fuerte de la tarjeta de alerta, "Puede cambiar") y lo graba con Piper (voz es_MX-claude-high,
licencia Apache-2.0), gratis y sin claves. Salida: <out>/<slug>.mp3 + <out>/indice.json.
Uso: python pronostico_voz.py <carpeta_salida> <modelo.onnx>
"""
import datetime as dt, json, os, re, subprocess, sys, unicodedata, urllib.request

BASE = "https://datalabecuador.com"
DSEM = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
MES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
NIV = {2: "lluvias fuertes probables", 3: "lluvias muy fuertes probables"}
PERIODOS = [("mañana", 6, 12), ("tarde", 12, 18), ("noche", 18, 24)]


def leer(ruta):
    req = urllib.request.Request(BASE + ruta, headers={"user-agent": "DataLabEc-voz"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode("utf-8"))


def slug(c):
    s = unicodedata.normalize("NFKD", c).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


def p5(v):
    return int(max(0, v or 0) // 5 * 5)


def frase_prob(p):
    if p < 10:
        return "casi sin probabilidad de lluvia"
    if p >= 60:
        return f"lluvia probable, hasta {p} por ciento"
    if p >= 30:
        return f"podría llover, hasta {p} por ciento"
    return f"poca probabilidad de lluvia, hasta {p} por ciento"


def nombre_dia(i, d):
    return "hoy" if i == 0 else "mañana" if i == 1 else DSEM[d.weekday()]


def dias_txt(ix, dias):   # igual que sxDias de la página
    nom = [nombre_dia(i, dias[i]) for i in ix]
    if not nom:
        return ""
    if len(nom) == 1:
        return nom[0]
    if ix[-1] - ix[0] == len(ix) - 1:
        return f"{nom[0]} y {nom[1]}" if len(nom) == 2 else f"{nom[0]} a {nom[-1]}"
    return ", ".join(nom[:-1]) + " y " + nom[-1]


def texto(c, H, horas, P, dias, ahora):
    hoy = ahora.date()
    partes = [f"Pronóstico de DataLab Ecuador para {c.replace('/', ' y ')}, {DSEM[hoy.weekday()]} {hoy.day} de {MES[hoy.month - 1]}."]
    prob = H.get("prob") or []

    def maxp(dia, h0, h1, desde=None):
        v = [prob[k] for k, h in enumerate(horas) if k < len(prob) and prob[k] is not None and h[:10] == dia.isoformat()
             and h0 <= int(h[11:13]) < h1 and (desde is None or h[:13] >= desde)]
        return p5(max(v)) if len(v) >= 2 else None

    desde = ahora.strftime("%Y-%m-%dT%H")
    for nom, h0, h1 in PERIODOS:
        if ahora.hour >= h1 - 1:
            continue
        p = maxp(hoy, h0, h1, desde)
        if p is not None:
            partes.append(f"Esta {nom}: {frase_prob(p)}." if nom != "mañana" else f"Esta mañana: {frase_prob(p)}.")
    man = hoy + dt.timedelta(days=1)
    p = maxp(man, 6, 24)
    if p is not None:
        partes.append(f"Mañana {DSEM[man.weekday()]}: {frase_prob(p)}.")
    if P and P.get("d"):
        N = [(P["d"].get(d.isoformat()) or {}).get("nivel", 0) or 0 for d in dias]
        mx = max(N) if N else 0
        if mx == 0:
            partes.append("Sin lluvias fuertes a la vista en los próximos 7 días.")
        else:
            ix = [i for i, n in enumerate(N) if n >= min(mx, 2)]
            cuando = dias_txt(ix, dias)
            if mx >= 2:
                pico = [i for i, n in enumerate(N) if n == mx]
                extra = f", con más riesgo {dias_txt(pico, dias)}" if mx == 3 and len(pico) < len(ix) else ""
                partes.append(f"Atención: {cuando}, {NIV[mx]}{extra}.")
            else:
                partes.append(f"{cuando[:1].upper() + cuando[1:]}: atento a la lluvia.")
    partes.append("Puede cambiar. Siga los avisos oficiales del Inamhi y de la Secretaría de Gestión de Riesgos.")
    return " ".join(partes)


def main():
    out, modelo = sys.argv[1], sys.argv[2]
    os.makedirs(out, exist_ok=True)
    C, PB = leer("/d/c/clima.json"), leer("/d/c/prob.json")
    hor = C.get("horario") or {}
    gen = dt.datetime.fromisoformat(str(hor.get("generado", ""))[:16])
    ahora = dt.datetime.now(dt.timezone(dt.timedelta(hours=-5))).replace(tzinfo=None, microsecond=0)
    if (ahora - gen).total_seconds() > 8 * 3600:
        sys.exit(f"hora a hora viejo ({hor.get('generado')}): no se graba nada")
    horas, ciu = hor.get("horas") or [], hor.get("ciudades") or {}
    dias = [dt.date.fromisoformat(d) for d in (C.get("dias") or [])[:7]]   # los mismos días que usa la página (D.dias)
    indice = {"generado": ahora.strftime("%Y-%m-%dT%H:%M-05:00"), "voz": "Piper es_MX-claude-high (Apache-2.0)", "ciudades": {}}
    for c, H in ciu.items():
        t = texto(c, H, horas, (PB.get("ciudades") or {}).get(c), dias, ahora)
        s = slug(c)
        wav, mp3 = f"{out}/{s}.wav", f"{out}/{s}.mp3"
        subprocess.run([sys.executable, "-m", "piper", "-m", modelo, "-f", wav, "--sentence-silence", "0.25"], input=t.encode(), check=True, capture_output=True)
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", wav, "-ac", "1", "-b:a", "40k", mp3], check=True)
        os.remove(wav)
        indice["ciudades"][c] = {"archivo": s + ".mp3", "texto": t}
        print(c, "→", s, len(t), "caracteres")
    with open(f"{out}/indice.json", "w", encoding="utf-8") as f:
        json.dump(indice, f, ensure_ascii=False)
    print(len(indice["ciudades"]), "ciudades grabadas")


if __name__ == "__main__":
    main()
