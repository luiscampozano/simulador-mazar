/* Pestañas "Demanda real", "Hidroeléctricas", "Térmicas", "Otras fuentes y Colombia" y "Ríos y centrales".
   Mismo archivo en los dos simuladores; cada página pone su estilo con window.GEN_CFG y las variables --g-*.
   Solo leen registro/generacion.json (lo escribe el robot cada 2 h); no tocan el modelo ni el número grande. */
(function () {
  "use strict";
  const CFG = Object.assign({ url: "registro/generacion.json", nav: ".tabs", despues: "#tab-region",
    panel: "card", h2: "", lede: "lede", btn: "" }, window.GEN_CFG || {});
  const PL = ["Coca Codo", "Paute", "Sopladora", "Mazar", "San Francisco", "Agoyán", "Minas San Francisco", "Delsitanisagua"];
  const NOMBRE = { "Paute": "Molino (Paute)" };
  const MON = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"];
  const DOW = ["dom", "lun", "mar", "mié", "jue", "vie", "sáb"];
  const f = (n, d = 0) => n == null || isNaN(n) ? "–" : Number(n).toLocaleString("es-EC", { minimumFractionDigits: d, maximumFractionDigits: d });
  const esc = s => String(s == null ? "" : s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const $ = id => document.getElementById(id);
  const fechaCorta = iso => { const d = new Date(iso + "T12:00:00"); return `${DOW[d.getDay()]} ${d.getDate()} ${MON[d.getMonth()]}`; };
  const local = iso => new Date(iso.length <= 16 && !/[+-]\d\d:\d\d$/.test(iso) ? iso + ":00-05:00" : iso);
  let G = null, cargando = false, dia = null, ultimo = null;
  // Luis 25 nov: las gráficas hora a hora se ven en 24 h (por defecto) o 72 h; se recuerda en este navegador
  let RANGO = 24; try { if (localStorage.getItem("g-rango") === "72") RANGO = 72; } catch (e) {}
  const selRango = id => `<div class="g-seg" role="group" aria-label="Horas que se muestran" data-rango="${id}">${[24, 72].map(h => `<button type="button" data-h="${h}" aria-pressed="${h === RANGO}">${h} h</button>`).join("")}</div>`;
  function activarRango() {
    document.querySelectorAll("[data-rango] button").forEach(b => {
      b.setAttribute("aria-pressed", String(+b.dataset.h === RANGO));
      b.onclick = () => { RANGO = +b.dataset.h; try { localStorage.setItem("g-rango", String(RANGO)); } catch (e) {} dibujar(ultimo); };
    });
  }
  // marcas del eje de tiempo: cada 6 h en 24 h; en 72 h cada 12 h (solo la fecha en el celular, para que no se encimen)
  const marcasHora = (claves, tOf) => claves.filter(k => (RANGO <= 24 ? ["00", "06", "12", "18"] : innerWidth < 700 ? ["00"] : ["00", "12"]).includes(k.slice(11, 13)))
    .map(k => [tOf(k), k.slice(11, 13) === "00" ? fechaCorta(k.slice(0, 10)) : k.slice(11, 13) + ":00"]);

  /* ---------- estilos comunes (los colores vienen de cada página) ---------- */
  const css = `.g-col{display:grid;gap:16px;min-width:0}.g-kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px}
.g-box{border:1px solid var(--g-line);border-radius:12px;padding:12px 14px;background:var(--g-soft);min-width:0;align-content:start}
.g-lbl{font-size:12px;color:var(--g-muted);line-height:1.3}.g-big{font-family:var(--g-display,inherit);font-weight:800;font-size:28px;line-height:1.15;font-variant-numeric:tabular-nums}
.g-big small{font-size:14px;font-weight:600;margin-left:3px}.g-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,280px),1fr));gap:12px}
.g-legend{display:flex;flex-wrap:wrap;gap:6px 16px;font-size:12px;color:var(--g-muted);align-items:center}.g-legend i{display:inline-block;width:16px;height:3px;vertical-align:middle;margin-right:6px;border-radius:2px}
.g-legend i.d{height:0;border-top:2px dashed var(--g-mod);background:none}.g-legend i.s{width:11px;height:11px;border-radius:3px}
.g-note{font-size:12px;color:var(--g-muted);line-height:1.45}.g-txt{font-size:14px;line-height:1.5;margin:0}
.g-h3{font-weight:700;font-size:16px;margin:0;line-height:1.3}.g-sub{font-size:12px;color:var(--g-muted);margin-top:2px}
.g-seg{display:inline-flex;flex-wrap:wrap;gap:4px;border:1px solid var(--g-line);border-radius:999px;padding:3px}
.g-seg button{border:0;border-radius:999px;padding:8px 14px;background:transparent;color:var(--g-ink);font:inherit;font-size:13px;font-weight:600;cursor:pointer;min-height:40px}
.g-seg button[aria-pressed="true"]{background:var(--g-real);color:var(--g-on)}
.g-chart{min-width:0}.g-chart svg{width:100%;height:auto;display:block}.g-mono{font-family:var(--g-mono,ui-monospace,monospace);font-variant-numeric:tabular-nums}
.g-head{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:flex-end;gap:10px 16px}
.g-dif{font-size:13px;font-weight:600}.g-tbl{width:100%;border-collapse:collapse;font-size:13px}.g-tbl th,.g-tbl td{padding:6px 8px;border-bottom:1px solid var(--g-line);text-align:left;vertical-align:top}
.g-tbl th{color:var(--g-muted);font-weight:600;font-size:12px}.g-tbl td.n{text-align:right;font-family:var(--g-mono,ui-monospace,monospace);white-space:nowrap}
.g-scroll{overflow-x:auto}.g-dia{display:grid;gap:4px;padding-top:8px;border-top:1px solid var(--g-line)}.g-dia:first-of-type{border-top:0;padding-top:0}
.g-per{display:grid;grid-template-columns:auto 1fr;gap:2px 10px;font-size:13px}.g-per span:nth-child(odd){color:var(--g-muted)}
.g-ok{color:var(--g-ok)}.g-ko{color:var(--g-crit)}
.g-est{display:inline-flex;align-items:center;gap:6px;font-size:12px;font-weight:700;padding:2px 9px;border-radius:999px;white-space:nowrap}.g-est i{width:8px;height:8px;border-radius:50%;background:currentColor}
.g-est.ok{color:var(--g-ok);background:color-mix(in srgb,var(--g-ok) 14%,transparent)}.g-est.med{color:var(--g-warn);background:color-mix(in srgb,var(--g-warn) 14%,transparent)}.g-est.mal{color:var(--g-crit);background:color-mix(in srgb,var(--g-crit) 14%,transparent)}
.g-fila{display:flex;justify-content:space-between;gap:8px;font-size:13px;color:var(--g-muted);margin-top:4px}.g-fila b{color:var(--g-ink);font-family:var(--g-mono,ui-monospace,monospace);font-variant-numeric:tabular-nums}
.g-bar{height:6px;border-radius:4px;background:var(--g-line);overflow:hidden}.g-bar i{display:block;height:100%;border-radius:4px}
.g-alerta{border:1px solid color-mix(in srgb,var(--g-crit) 45%,transparent);background:color-mix(in srgb,var(--g-crit) 10%,transparent);border-radius:12px;padding:10px 12px;font-size:13.5px;line-height:1.45}
.g-riesgo{display:grid;grid-template-columns:repeat(auto-fit,minmax(92px,1fr));gap:8px}.g-riesgo>div{border:1px solid var(--g-line);border-radius:10px;padding:8px;text-align:center;font-size:12px;color:var(--g-muted);display:grid;gap:3px;justify-items:center}.g-riesgo b{color:var(--g-ink);font-size:14px}
.g-dos{display:grid;gap:12px;grid-template-columns:1fr}@media(min-width:900px){.g-dos{grid-template-columns:3fr 2fr}}`;

  /* ---------- pestañas y paneles ---------- */
  const TABS = [["dem", "Demanda real"], ["hidro", "Hidroeléctricas"], ["term", "Térmicas"], ["otras", "Otras fuentes y Colombia"], ["rios", "Ríos y centrales"]];
  const leyenda = (real, txtReal) => `<div class="g-legend"><span><i style="background:${real};height:4px"></i>${txtReal}</span><span><i class="d"></i>lo que usó el modelo</span></div>`;
  const PANEL = {
    dem: () => `<div style="display:grid;gap:6px;max-width:75ch"><h2 class="${CFG.h2}">Demanda real de electricidad</h2>
      <p class="${CFG.lede}">Cuánta electricidad está usando el país ahora mismo y cada empresa distribuidora (CNEL Guayaquil, Empresa Eléctrica Quito…). Si la demanda cae (lluvia, apagones, feriado, cortes), Paute genera menos y Mazar se recupera más rápido.</p></div>
      <div class="g-kpis" id="g-dem-kpis"></div>
      <div class="g-box g-col"><div class="g-head"><div><h3 class="g-h3">Demanda nacional hora a hora</h3><div class="g-sub">Cada media hora, seguida (Cenace)</div></div>${selRango("dem")}</div>
      <div class="g-lbl" id="g-dem-h-t"></div><div class="g-chart"><svg id="g-dem-h" role="img" aria-label="Demanda nacional de las últimas horas"></svg></div></div>
      <div class="g-box g-col"><div><h3 class="g-h3">Demanda nacional hoy, cada media hora</h3><div class="g-sub">Comparada con ayer y anteayer a la misma hora</div></div>
      <div class="g-legend"><span><i style="background:var(--g-real);height:4px"></i>hoy</span><span><i style="background:var(--g-muted)"></i>ayer</span><span><i class="d"></i>anteayer</span></div>
      <div class="g-chart"><svg id="g-dem-dia" role="img" aria-label="Demanda nacional de hoy, ayer y anteayer"></svg></div><p class="g-txt" id="g-dem-txt"></p></div>
      <div class="g-box g-col" id="g-anual-box" hidden><div><h3 class="g-h3">Año por año</h3><div class="g-sub">Demanda nacional media de cada año y su día más alto (Cenace)</div></div>
      <div class="g-kpis" id="g-anual-kpis"></div>
      <div class="g-legend"><span><i style="background:var(--g-real);height:10px"></i>promedio del año</span><span><i style="background:var(--g-warn);border-radius:50%;height:10px;width:10px"></i>día más alto</span></div>
      <div style="max-width:760px"><svg id="g-anual" role="img" aria-label="Demanda media de cada año y su día más alto" style="width:100%;height:auto"></svg></div><p class="g-note" id="g-anual-nota"></p></div>
      <div class="g-box g-col" id="g-anios-box" hidden><div class="g-head"><div><h3 class="g-h3">Cada año, día a día</h3><div class="g-sub">Demanda nacional de cada día (promedio de 7 días, MW) · Cenace</div></div>
      <div class="g-seg" role="group" aria-label="Periodo" id="g-anios-rango"><button type="button" data-r="año" aria-pressed="true">Todo el año</button><button type="button" data-r="90" aria-pressed="false">Últimos 90 días</button></div></div>
      <div id="g-anios-chips" style="display:flex;flex-wrap:wrap;gap:6px" role="group" aria-label="Años a mostrar"></div>
      <div style="max-width:820px"><svg id="g-anios" role="img" aria-label="Demanda de cada día por año" style="width:100%;height:auto"></svg></div>
      <p class="g-note" id="g-anios-nota"></p></div>
      <div class="g-box g-col"><div class="g-head"><div><h3 class="g-h3">Por empresa distribuidora</h3><div class="g-sub" id="g-dist-sub">Lectura del Cenace en este momento</div></div>${selRango("dist")}</div>
      <div id="g-dist" style="display:grid;gap:10px;grid-template-columns:repeat(auto-fill,minmax(128px,1fr))"></div></div>
      <p class="g-note" id="g-dem-nota"></p>`,
    hidro: () => `<div class="g-head"><div style="display:grid;gap:6px;max-width:70ch"><h2 class="${CFG.h2}">Generación hidroeléctrica</h2>
      <p class="${CFG.lede}">Cuánto genera cada central durante el día. La línea gruesa es lo que generó de verdad (Cenace); la punteada, lo que el modelo suponía en cada corrida. Así se ve dónde acierta y dónde no.</p></div>
      <div class="g-seg" role="group" aria-label="Día" id="g-dias"></div></div>
      ${leyenda("var(--g-real)", "real (Cenace)")}
      <div class="g-col" id="g-hidro-grupos"></div>
      <div style="display:grid;gap:4px"><h3 class="g-h3">Cada central por separado</h3><p class="g-note">El modelo no las proyecta una por una, así que aquí se ve solo lo real: promedio del día en MW y energía en MWh.</p></div>
      <div class="g-grid" id="g-hidro-centrales"></div>
      <p class="g-note" id="g-hidro-nota"></p>`,
    term: () => `<div style="display:grid;gap:6px;max-width:70ch"><h2 class="${CFG.h2}">Generación térmica</h2>
      <p class="${CFG.lede}">Las térmicas cubren lo que el agua no alcanza: cada MW térmico es un MW que no sale de Mazar.</p></div>
      <div class="g-kpis" id="g-term-kpis"></div>
      <div class="g-box g-col"><div><h3 class="g-h3">Últimas 72 horas</h3><div class="g-sub">Térmica más renovables pequeñas, como las cuenta el modelo</div></div>
      ${leyenda("var(--g-therm)", "real (Cenace, cada media hora)")}<div class="g-chart"><svg id="g-term-72" role="img" aria-label="Generación térmica de las últimas 72 horas"></svg></div><p class="g-txt" id="g-term-txt"></p></div>
      <div class="g-box g-col"><div><h3 class="g-h3">Hoy por tipo</h3><div class="g-sub">Lo que Cenace lleva registrado en el día</div></div><div class="g-scroll"><table class="g-tbl" id="g-term-hoy"></table></div></div>
      <div class="g-box g-col"><div><h3 class="g-h3">Por tecnología, día a día</h3><div class="g-sub">Promedio de cada día en MW (informe diario de Cenace, se publica al día siguiente)</div></div>
      <div class="g-legend" id="g-term-ley"></div><div class="g-chart"><svg id="g-term-dias" role="img" aria-label="Generación térmica diaria por tecnología"></svg></div></div>
      <p class="g-note">Cenace no publica en sus páginas abiertas la generación de cada central térmica (Esmeraldas, Trinitaria, barcazas…): por eso se muestra por tipo. Fuentes: Cenace, información operativa (cada media hora) e informe de balance energético diario.</p>`,
    otras: () => `<div style="display:grid;gap:6px;max-width:70ch"><h2 class="${CFG.h2}">Colombia y otras fuentes</h2>
      <p class="${CFG.lede}">La interconexión con Colombia permite hasta 450 MW, pero llega solo cuando Colombia tiene excedentes. Cuando llega, alivia a Mazar.</p></div>
      <div class="g-kpis" id="g-imp-kpis"></div>
      <div class="g-box g-col"><div><h3 class="g-h3">Importación de Colombia, últimas 72 horas</h3></div>
      ${leyenda("var(--g-col)", "real (Cenace, cada media hora)")}<div class="g-chart"><svg id="g-imp-72" role="img" aria-label="Importación de Colombia de las últimas 72 horas"></svg></div><p class="g-txt" id="g-imp-txt"></p></div>
      <div class="g-box g-col"><div><h3 class="g-h3">Importación y exportación, día a día</h3><div class="g-sub">Promedio de cada día en MW (informe diario de Cenace)</div></div>
      <div class="g-legend"><span><i class="s" style="background:var(--g-col)"></i>importación de Colombia</span><span><i class="s" style="background:var(--g-warn)"></i>exportación a Colombia</span></div>
      <div class="g-chart"><svg id="g-imp-dias" role="img" aria-label="Importación y exportación diaria con Colombia"></svg></div></div>
      <div class="g-box g-col"><div><h3 class="g-h3">Renovables no convencionales</h3><div class="g-sub">Solar, eólica, biomasa y biogás juntas: Cenace no las separa</div></div>
      <div class="g-kpis" id="g-ren-kpis"></div><div class="g-chart"><svg id="g-ren-72" role="img" aria-label="Renovables no convencionales en las últimas 72 horas"></svg></div>
      <div class="g-chart"><svg id="g-ren-dias" role="img" aria-label="Renovables no convencionales, promedio diario"></svg></div></div>
      <p class="g-note">Fuentes: Cenace, información operativa (cada media hora) e informe de balance energético diario.</p>`,
    rios: () => `<div style="display:grid;gap:6px;max-width:75ch"><h2 class="${CFG.h2}">Ríos y centrales</h2>
      <p class="${CFG.lede}">Cuánta energía pueden dar hoy los ríos y qué está fallando: el caudal de cada río (medido por Celec y pronosticado por GloFAS) junto a lo que genera su central (Cenace). <a href="https://datalabecuador.com/clima/" style="color:var(--g-ok);font-weight:600">Ver el clima completo →</a></p></div>
      <div class="g-box g-col"><div class="g-head"><div><h3 class="g-h3">Cota de Mazar hora a hora</h3><div class="g-sub">Nivel del embalse (Celec Sur). El mínimo operativo es <b>2.115 m</b>: ahí Mazar tiene que parar. La franja de 2.116 a 2.115 m es la zona crítica (2.116 m es nuestro margen de alerta).</div></div>${selRango("rios")}</div>
      <div class="g-legend"><span><i class="s" style="background:var(--g-real);border-radius:50%;width:8px;height:8px"></i>cota de cada hora</span><span><i class="s" style="background:var(--g-crit);opacity:.3"></i>zona crítica (2.116–2.115 m)</span><span><i style="background:var(--g-crit);height:3px"></i><b>2.115 m, mínimo operativo</b></span></div>
      <div class="g-lbl" id="g-cota-t"></div><div class="g-chart"><svg id="g-cota" role="img" aria-label="Cota de Mazar hora a hora"></svg></div></div>
      <div class="g-box g-col"><div class="g-head"><div><h3 class="g-h3">Amaluza y Molino hora a hora</h3><div class="g-sub">Amaluza es el embalse del que toma agua Molino (Paute), la central más grande del complejo. Se llena con lo que suelta Mazar y con los ríos que llegan entre las dos presas. Arriba, su nivel (Celec Sur); abajo, lo que genera Molino (Cenace).</div></div>${selRango("am")}</div>
      <div class="g-legend"><span><i class="s" style="background:var(--g-col);border-radius:50%;width:8px;height:8px"></i>cota de Amaluza cada hora</span><span><i class="s" style="background:var(--g-real)"></i>MW generados por Molino</span></div>
      <div class="g-lbl" id="g-am-t"></div><div class="g-chart"><svg id="g-am" role="img" aria-label="Cota de Amaluza hora a hora"></svg></div>
      <div class="g-chart"><svg id="g-am-mw" role="img" aria-label="Molino: generación hora a hora"></svg></div></div>
      <div class="g-box g-col"><div class="g-head"><div><h3 class="g-h3">Coca Codo Sinclair: lo que genera hora a hora</h3><div class="g-sub">Barras: MW generados. Rojo: horas en paro (genera menos de 150 MW teniendo río). El caudal del río está en "Río Coca hora a hora".</div></div>${selRango("cc")}</div>
      <div id="g-cc-alerta"></div>
      <div class="g-legend"><span><i class="s" style="background:var(--g-ok)"></i>MW generados</span><span><i class="s" style="background:var(--g-crit)"></i>hora en paro</span></div>
      <div class="g-chart"><svg id="g-cc" role="img" aria-label="Coca Codo: generación hora a hora"></svg></div>
      <div><h3 class="g-h3">Riesgo de paro por sedimentos · próximos 7 días</h3><div class="g-sub" id="g-cc-riesgo-txt"></div></div><div class="g-riesgo" id="g-cc-riesgo"></div></div>
      <div class="g-grid" style="grid-template-columns:repeat(auto-fit,minmax(min(100%,420px),1fr))">
      ${[["mq", "Lo que entra a Mazar hora a hora", "Caudal de entrada al embalse de Mazar.", "var(--g-real)"],
         ["mc", "Cuenca del Paute hora a hora", "Todo el río Paute hasta Amaluza (Mazar + los ríos que se le unen después).", "var(--g-col)"],
         ["mk", "Río Coca hora a hora", "El río que mueve a Coca Codo Sinclair.", "var(--g-ok)"]].map(([id, t, s, c]) => `<div class="g-box g-col"><div class="g-head"><div><h3 class="g-h3">${t}</h3><div class="g-sub">${s}</div></div>${selRango(id)}</div>
      <div class="g-legend"><span><i class="s" style="background:${c};border-radius:50%;width:8px;height:8px"></i>dato de cada hora (Celec)</span><span><i style="background:${c};height:3px"></i>promedio de 6 h</span><span><i class="d" style="border-top-color:var(--g-warn)"></i>lo normal del mes</span></div>
      <div class="g-lbl" id="g-${id}-t"></div><div class="g-chart"><svg id="g-${id}" role="img" aria-label="${t}"></svg></div></div>`).join("")}
      </div>
      <div><h3 class="g-h3">El río de cada central</h3><div class="g-sub">Izquierda, el caudal: puntos = medido por Celec; línea = pronóstico GloFAS corregido con lo medido (punteada: GloFAS sin corregir). Derecha, lo que generó la central cada 2 h frente a su capacidad.</div></div>
      <div class="g-col" id="g-rios"></div>
      <div><h3 class="g-h3">Los ríos de las demás hidroeléctricas</h3><div class="g-sub">Daule-Peripa, Toachi-Pilatón, Baba, Manduriacu, Ocaña y Pucará. El Cenace no publica su generación por separado (las suma en "otras hidroeléctricas") y Celec no publica su caudal, así que aquí va el pronóstico GloFAS comparado con lo <b>normal para la fecha</b> en ese mismo río: el número absoluto de GloFAS puede estar desviado, la comparación es lo útil.</div></div>
      <div class="g-grid" id="g-rios-extra" style="grid-template-columns:repeat(auto-fill,minmax(260px,1fr))"></div>
      <p class="g-note" id="g-rios-nota"></p>`
  };

  function montar() {
    const nav = document.querySelector(CFG.nav), ref = document.querySelector(CFG.despues);
    if (!nav || !ref) return false;
    const st = document.createElement("style"); st.textContent = css; document.head.appendChild(st);
    TABS.forEach(([k, t]) => {
      const b = document.createElement("button");
      b.type = "button"; b.setAttribute("role", "tab"); b.dataset.tab = k; b.setAttribute("aria-selected", "false");
      if (CFG.btn) b.className = CFG.btn;
      b.textContent = t; nav.appendChild(b);
    });
    let tras = ref;
    TABS.forEach(([k]) => {
      const s = document.createElement("section");
      s.id = "tab-" + k; s.setAttribute("role", "tabpanel");
      s.className = (CFG.panel + " fuera").trim();
      s.innerHTML = `<div class="g-col">${PANEL[k]()}</div>`;
      tras.after(s); tras = s;
    });
    return true;
  }

  /* ---------- gráfico SVG sencillo ---------- */
  function grafico(id, o) {
    const svg = $(id); if (!svg) return;
    const W = Math.max(280, Math.round(svg.parentNode.clientWidth || 600));
    const H = o.h || (W < 520 ? 200 : 240), L = (W < 520 ? 38 : 46) + (o.L || 0), R = o.y2 ? (W < 520 ? 34 : 42) : 10, T = 12, B = 24;
    const X = x => L + (x - o.x0) / ((o.x1 - o.x0) || 1) * (W - L - R);
    const Y = y => T + (1 - (y - o.y0) / ((o.y1 - o.y0) || 1)) * (H - T - B);
    const F = `font-family="var(--g-mono,ui-monospace,monospace)" font-size="10" style="fill:var(--g-muted)"`;
    let s = "";
    (o.yt || []).forEach(v => { s += `<line x1="${L}" x2="${W - R}" y1="${Y(v)}" y2="${Y(v)}" style="stroke:var(--g-line)"/><text x="${L - 6}" y="${Y(v) + 3}" text-anchor="end" ${F}>${f(v, o.yd || 0)}</text>`; });
    if (o.y2) o.yt.forEach(v => { s += `<text x="${W - R + 5}" y="${Y(v) + 3}" ${F}>${f(v * o.y2 / o.y1)}</text>`; });
    let ultX = -99;
    (o.xt || []).forEach(([x, t]) => { const px = X(x); if (px - ultX < 44) return; ultX = px; const an = px > W - R - 18 ? "end" : "middle"; s += `<text x="${an === "end" ? W - R : px}" y="${H - 6}" text-anchor="${an}" ${F}>${esc(t)}</text>`; });
    (o.series || []).forEach(se => {
      const st = `stroke:${se.c};stroke-width:${se.w || 2}${se.dash ? ";stroke-dasharray:" + se.dash : ""}`;
      if (se.tipo === "barras") se.d.forEach(([x0, x1, y0, y1, c, op]) => {
        if (y1 == null) return; const a = Y(Math.max(y0, y1)), b = Y(Math.min(y0, y1));
        s += `<rect x="${X(x0) + 0.5}" y="${a}" width="${Math.max(1, X(x1) - X(x0) - 1)}" height="${Math.max(0, b - a)}" style="fill:${c}" ${op != null ? `opacity="${op}"` : ""}/>`;
      });
      else if (se.tipo === "franja") {
        const p = se.d.filter(q => q[1] != null && q[2] != null);
        if (p.length > 1) s += `<polygon points="${p.map(q => X(q[0]) + "," + Y(q[2])).concat(p.slice().reverse().map(q => X(q[0]) + "," + Y(q[1]))).join(" ")}" style="fill:${se.c}" opacity="${se.op || 0.2}"/>`;
      } else {
        let seg = [];
        const fin = () => { if (seg.length > 1) s += `<polyline points="${seg.join(" ")}" fill="none" style="${st}" stroke-linejoin="round" stroke-linecap="round"/>`; seg = []; };
        const k2 = se.y2 && o.y2 ? o.y1 / o.y2 : 1;
        se.d.forEach(([x, y]) => { if (y == null || isNaN(y)) fin(); else seg.push(X(x).toFixed(1) + "," + Y(Math.min(o.y1, y * k2)).toFixed(1)); });
        fin();
        if (se.puntos) se.d.forEach(([x, y]) => { if (y != null) s += `<circle cx="${X(x).toFixed(1)}" cy="${Y(Math.min(o.y1, y * k2)).toFixed(1)}" r="${se.r || 3}" style="fill:${se.c}"/>`; });
      }
    });
    (o.notas || []).forEach(([x, y, t]) => { s += `<text x="${X(x) - 4}" y="${Y(y) - 5}" text-anchor="end" ${F}>${esc(t)}</text>`; });
    (o.zonas || []).forEach(([x0, x1, c]) => { s += `<rect x="${X(x0)}" y="${T}" width="${Math.max(1, X(x1) - X(x0))}" height="${H - B - T}" style="fill:${c}" opacity="0.18"/>`; });
    (o.marcas || []).forEach(([x, t]) => { s += `<line x1="${X(x)}" x2="${X(x)}" y1="${T}" y2="${H - B}" style="stroke:var(--g-muted)" stroke-dasharray="3 3"/><text x="${X(x) + 4}" y="${T + 10}" ${F}>${esc(t)}</text>`; });
    svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
    svg.innerHTML = s;
  }
  const paso = raw => { const p = Math.pow(10, Math.floor(Math.log10(raw))); return [1, 2, 2.5, 5, 10].map(x => x * p).find(x => x >= raw * 0.999); };
  const techo = (vals, min) => { const m = Math.max(min || 1, ...vals.filter(v => v != null && !isNaN(v))) * 1.05; const st = paso(m / 4); return Math.ceil(m / st) * st; };
  const marcasY = top => { const st = paso(top / 4), out = []; for (let v = 0; v <= top + 1e-9; v += st) out.push(Math.round(v * 100) / 100); return out; };

  /* ---------- datos ---------- */
  const PUNTOS = () => (G.puntos || []).map(p => ({ k: p[0], t: local(p[0]).getTime(), h: p[1], term: p[2], ren: p[3], imp: p[4], exp: p[5], dem: p[6] }));
  const MOD = () => (G.modelo || []).map(m => Object.assign({ t: local(m.ts).getTime() }, m)).sort((a, b) => a.t - b.t);
  function modeloEn(t, clave) { let v = null; for (const m of MOD()) { if (m.t <= t) v = m[clave]; else break; } return v; }

  function bloques(d) {
    const sn = (G.plantas[d] || []).slice().sort((a, b) => a[0] - b[0]);
    const out = []; let ph = 0, pv = {};
    sn.forEach(([h, v]) => {
      const dh = h - ph; if (dh < 0.9) return;
      const b = { h0: ph, h1: h, mw: {} };
      PL.forEach(k => { b.mw[k] = Math.max(0, ((v[k] || 0) - (pv[k] || 0)) / dh); });
      out.push(b); ph = h; pv = v;
    });
    const base = local(d + "T00:00").getTime(), P = PUNTOS();
    out.forEach(b => {
      const t0 = base + b.h0 * 36e5, t1 = base + b.h1 * 36e5;
      const hs = P.filter(p => p.t >= t0 && p.t < t1 && p.h != null).map(p => p.h);
      b.hidro = hs.length >= Math.max(1, (b.h1 - b.h0) * 2 * 0.6) ? hs.reduce((a, c) => a + c, 0) / hs.length : null;
      b.t0 = t0;
    });
    return out;
  }

  /* ---------- Hidroeléctricas ---------- */
  function hidro() {
    const dias = Object.keys(G.plantas || {}).sort().slice(-2).reverse();
    if (!dias.length) return;
    if (!dia || !dias.includes(dia)) dia = dias[0];
    $("g-dias").innerHTML = dias.map((d, i) => `<button type="button" data-d="${d}" aria-pressed="${d === dia}">${i === 0 ? "Hoy" : "Ayer"} · ${fechaCorta(d)}</button>`).join("");
    $("g-dias").querySelectorAll("button").forEach(b => b.onclick = () => { dia = b.dataset.d; hidro(); });
    const bl = bloques(dia);
    const grupos = [
      { id: "ccs", t: "Coca Codo Sinclair", sub: "La central más grande del país (1.500 MW instalados)", real: b => b.mw["Coca Codo"], mod: "ccs", min: 1300 },
      { id: "cx", t: "Complejo Paute", sub: "Mazar + Molino + Sopladora: lo que sale del agua de Mazar", real: b => b.mw["Paute"] + b.mw["Sopladora"] + b.mw["Mazar"], mod: "paute", min: 900 },
      { id: "ot", t: "Otras hidroeléctricas", sub: "Todo lo hidráulico que no es Coca Codo ni Paute", real: b => b.hidro == null ? null : b.hidro - b.mw["Coca Codo"] - b.mw["Paute"] - b.mw["Sopladora"] - b.mw["Mazar"], mod: "other", min: 1500 }
    ];
    const horas = bl.length ? bl[bl.length - 1].h1 : 0;
    $("g-hidro-grupos").innerHTML = grupos.map(g => `<div class="g-box g-col"><div><h3 class="g-h3">${g.t}</h3><div class="g-sub">${g.sub}</div></div>
      <div class="g-kpis"><div><div class="g-lbl">Real, promedio</div><div class="g-big" style="color:var(--g-real)" id="g-${g.id}-r">–</div></div>
      <div><div class="g-lbl">Lo que usó el modelo</div><div class="g-big" style="color:var(--g-muted)" id="g-${g.id}-m">–</div></div>
      <div><div class="g-lbl">Diferencia</div><div class="g-big" id="g-${g.id}-d">–</div></div></div>
      <div class="g-chart"><svg id="g-${g.id}-svg" role="img" aria-label="${g.t}: generación real frente al modelo"></svg></div></div>`).join("");
    const xt = [0, 3, 6, 9, 12, 15, 18, 21, 24].map(h => [h, String(h).padStart(2, "0") + ":00"]);
    grupos.forEach(g => {
      const pr = bl.map(b => [(b.h0 + b.h1) / 2, g.real(b), b.h1 - b.h0]).filter(p => p[1] != null);
      const md = []; bl.forEach(b => { for (let h = b.h0; h < b.h1; h += 0.5) { const v = modeloEn(local(dia + "T00:00").getTime() + h * 36e5, g.mod); md.push([h, v], [Math.min(h + 0.5, b.h1), v]); } });
      const sw = pr.reduce((a, p) => a + p[2], 0), rp = sw ? pr.reduce((a, p) => a + p[1] * p[2], 0) / sw : null;
      const mv = md.filter(p => p[1] != null), mp = mv.length ? mv.reduce((a, p) => a + p[1], 0) / mv.length : null;
      $(`g-${g.id}-r`).innerHTML = rp == null ? "–" : `${f(rp)}<small>MW</small>`;
      $(`g-${g.id}-m`).innerHTML = mp == null ? "–" : `${f(mp)}<small>MW</small>`;
      if (rp != null && mp != null) {
        const dd = rp - mp, ok = Math.abs(dd) <= Math.max(60, 0.1 * mp);
        $(`g-${g.id}-d`).innerHTML = `<span class="${ok ? "g-ok" : "g-ko"}">${dd >= 0 ? "+" : "−"}${f(Math.abs(dd))}<small>MW</small></span>`;
      }
      const top = techo(pr.map(p => p[1]).concat(md.map(p => p[1])), g.min);
      const series = [{ d: md, c: "var(--g-mod)", w: 2, dash: "6 5" }, { d: pr.map(p => [p[0], p[1]]), c: "var(--g-real)", w: 3.5, puntos: true }];
      if (g.id === "ccs") series.unshift({ d: [[0, 1200], [24, 1200]], c: "var(--g-warn)", w: 1, dash: "2 4" });
      grafico(`g-${g.id}-svg`, { x0: 0, x1: 24, y0: 0, y1: top, yt: marcasY(top), xt, series, notas: g.id === "ccs" ? [[24, 1200, "tope continuo 1.200 MW"]] : [] });
    });
    $("g-hidro-centrales").innerHTML = PL.filter(k => k !== "Coca Codo").map((k, i) => {
      const pr = bl.map(b => [(b.h0 + b.h1) / 2, b.mw[k], b.h1 - b.h0]);
      const sw = pr.reduce((a, p) => a + p[2], 0), rp = sw ? pr.reduce((a, p) => a + p[1] * p[2], 0) / sw : null;
      const ult = (G.plantas[dia] || []).slice(-1)[0];
      return `<div class="g-box" style="display:grid;gap:4px"><div style="font-weight:600">${esc(NOMBRE[k] || k)}</div>
        <div style="display:flex;align-items:baseline;gap:10px;flex-wrap:wrap"><span class="g-big" style="font-size:24px;color:var(--g-real)">${f(rp)}<small>MW</small></span><span class="g-lbl g-mono">${ult ? f(ult[1][k]) : "–"} MWh</span></div>
        <div class="g-chart"><svg id="g-pl-${i}" role="img" aria-label="${esc(NOMBRE[k] || k)}: generación del día"></svg></div></div>`;
    }).join("");
    PL.filter(k => k !== "Coca Codo").forEach((k, i) => {
      const pr = bl.map(b => [(b.h0 + b.h1) / 2, b.mw[k]]);
      const top = techo(pr.map(p => p[1]), 50);
      grafico(`g-pl-${i}`, { h: 90, x0: 0, x1: 24, y0: 0, y1: top, yt: [0, top], xt: [[0, "00:00"], [12, "12:00"], [24, "24:00"]], series: [{ d: pr, c: "var(--g-real)", w: 2.5 }] });
    });
    $("g-hidro-nota").textContent = `Datos de ${fechaCorta(dia)} hasta las ${String(Math.floor(horas)).padStart(2, "0")}:${horas % 1 ? "30" : "00"}. La curva sale de la energía acumulada que publica Cenace en cada lectura del robot (cada 2 h). Lo que usó el modelo = el valor de entrada de la corrida vigente en ese momento. Actualizado: ${esc((G.actualizado || "").replace("T", " "))}.`;
  }

  /* ---------- ejes de 72 h ---------- */
  function eje72(P) {
    const t0 = P[0].t, t1 = P[P.length - 1].t, xt = [];
    const d = new Date(t0); d.setUTCHours(5, 0, 0, 0);          // medianoche de Ecuador = 05:00 UTC
    if (d.getTime() < t0) d.setUTCDate(d.getUTCDate() + 1);
    for (let t = d.getTime(); t <= t1; t += 864e5) { const q = new Date(t - 5 * 36e5); xt.push([t, `${q.getUTCDate()} ${MON[q.getUTCMonth()]}`]); }
    return { t0, t1, xt };
  }

  /* ---------- Térmicas ---------- */
  function term() {
    const P = PUNTOS(); if (P.length < 2) return;
    const ult = P[P.length - 1], ult24 = P.filter(p => p.t > ult.t - 864e5);
    const tt = p => p.term == null ? null : p.term + (p.ren || 0);
    const prom = ult24.reduce((a, p) => a + (tt(p) || 0), 0) / ult24.length;
    const mods = MOD(), mAct = mods.length ? mods[mods.length - 1].therm : null;
    $("g-term-kpis").innerHTML = [["Ahora (" + ult.k.slice(11) + ")", tt(ult)], ["Promedio últimas 24 h", prom], ["Lo que usa el modelo", mAct]]
      .map(([l, v], i) => `<div class="g-box"><div class="g-lbl">${l}</div><div class="g-big" style="color:${i === 2 ? "var(--g-muted)" : "var(--g-therm)"}">${f(v)}<small>MW</small></div></div>`).join("");
    const e = eje72(P), real = P.map(p => [p.t, tt(p)]), md = P.map(p => [p.t, modeloEn(p.t, "therm")]);
    const top = techo(real.map(p => p[1]).concat(md.map(p => p[1])), 1400);
    grafico("g-term-72", { x0: e.t0, x1: e.t1, y0: 0, y1: top, yt: marcasY(top), xt: e.xt, series: [{ d: md, c: "var(--g-mod)", w: 2, dash: "6 5" }, { d: real, c: "var(--g-therm)", w: 3 }] });
    const mn = Math.min(...ult24.map(tt).filter(v => v != null)), mx = Math.max(...ult24.map(tt).filter(v => v != null));
    $("g-term-txt").textContent = `En las últimas 24 h la térmica fue de ${f(mn)} a ${f(mx)} MW (promedio ${f(prom)} MW). El modelo usa ${f(mAct)} MW: el promedio de 24 h, por eso su línea es casi plana.`;
    // hoy por tipo
    const og = G.otra || {}, ds = Object.keys(og).sort().slice(-2).reverse();
    const filas = ds.map(d => { const u = og[d][og[d].length - 1]; return [d, u[0], u[1]]; });
    const tipos = ["Térmica", "Gas Natural", "Renovable"];
    $("g-term-hoy").innerHTML = `<thead><tr><th>Día</th>${tipos.map(t => `<th class="n" style="text-align:right">${t}</th>`).join("")}<th class="n" style="text-align:right">Total</th></tr></thead><tbody>` +
      filas.map(([d, h, v]) => `<tr><td>${fechaCorta(d)}${h < 24 ? ` <span class="g-lbl">(hasta las ${String(Math.floor(h)).padStart(2, "0")}:${h % 1 ? "30" : "00"})</span>` : ""}</td>${tipos.map(t => `<td class="n">${f((v[t] || 0) / h)} MW</td>`).join("")}<td class="n"><b>${f(tipos.reduce((a, t) => a + (v[t] || 0), 0) / h)} MW</b></td></tr>`).join("") + "</tbody>";
    // por tecnología
    const bal = G.balance || {}, dd = Object.keys(bal).sort().slice(-45);
    const TEC = [["motores", "Motores a búnker", "var(--g-t1)"], ["vapor", "Vapor con búnker", "var(--g-t2)"], ["diesel", "Turbinas a diésel", "var(--g-t3)"], ["gas", "Turbinas a gas", "var(--g-t4)"]];
    if (!dd.length) return;
    const ultb = bal[dd[dd.length - 1]];
    $("g-term-ley").innerHTML = TEC.map(([k, n, c]) => `<span><i class="s" style="background:${c}"></i>${n} · <b class="g-mono">${f(ultb[k])} MW</b></span>`).join("") + `<span>(${fechaCorta(dd[dd.length - 1])})</span>`;
    const barras = [];
    dd.forEach((d, i) => { let y = 0; TEC.forEach(([k, , c]) => { const v = bal[d][k] || 0; barras.push([i, i + 1, y, y + v, c]); y += v; }); });
    const topb = techo(dd.map(d => TEC.reduce((a, [k]) => a + (bal[d][k] || 0), 0)), 800);
    const xt = dd.map((d, i) => [i + 0.5, d.slice(8) === "01" || i === 0 || i === dd.length - 1 ? fechaCorta(d).slice(4) : null]).filter(x => x[1]);
    grafico("g-term-dias", { x0: 0, x1: dd.length, y0: 0, y1: topb, yt: marcasY(topb), xt, series: [{ tipo: "barras", d: barras }] });
  }

  /* ---------- Colombia y renovables ---------- */
  function otras() {
    const P = PUNTOS(); if (P.length < 2) return;
    const ult = P[P.length - 1], u24 = P.filter(p => p.t > ult.t - 864e5);
    const prom = u24.reduce((a, p) => a + (p.imp || 0), 0) / u24.length, mx = Math.max(...P.map(p => p.imp || 0));
    const mods = MOD(), mAct = mods.length ? mods[mods.length - 1].imp : null;
    const k = (l, v, c) => `<div class="g-box"><div class="g-lbl">${l}</div><div class="g-big" style="color:${c}">${f(v)}<small>MW</small></div></div>`;
    $("g-imp-kpis").innerHTML = k("Ahora (" + ult.k.slice(11) + ")", ult.imp, "var(--g-col)") + k("Promedio últimas 24 h", prom, "var(--g-col)") + k("Máximo en 72 h", mx, "var(--g-col)") + k("Lo que usa el modelo", mAct, "var(--g-muted)");
    const e = eje72(P), real = P.map(p => [p.t, p.imp]), md = P.map(p => [p.t, modeloEn(p.t, "imp")]);
    const top = techo(real.map(p => p[1]).concat(md.map(p => p[1])), 50);
    grafico("g-imp-72", { x0: e.t0, x1: e.t1, y0: 0, y1: top, yt: marcasY(top), xt: e.xt, series: [{ d: md, c: "var(--g-mod)", w: 2, dash: "6 5" }, { d: real, c: "var(--g-col)", w: 3 }] });
    // racha más grande de las últimas 72 h
    let mejor = null, ini = null, suma = 0, n = 0;
    P.concat([{ imp: 0, t: Infinity }]).forEach(p => {
      if ((p.imp || 0) >= 20) { if (ini == null) { ini = p; suma = 0; n = 0; } suma += p.imp; n++; }
      else if (ini != null) { const r = { ini, fin: p, prom: suma / n, n }; if (!mejor || r.n * r.prom > mejor.n * mejor.prom) mejor = r; ini = null; }
    });
    const hhmm = p => p.k ? `${fechaCorta(p.k.slice(0, 10))} ${p.k.slice(11)}` : "";
    $("g-imp-txt").textContent = mejor ? `La llegada más grande de las últimas 72 h: unos ${f(mejor.prom)} MW durante ${f(mejor.n / 2, mejor.n % 2 ? 1 : 0)} h, desde ${hhmm(mejor.ini)}. Como llega a ratos, el modelo usa el promedio de 24 h (${f(mAct)} MW). Unos 45 MW sostenidos moverían la zona crítica de Mazar unos 2,5 a 4 días.`
      : `En las últimas 72 h casi no llegó energía de Colombia. El modelo usa el promedio de 24 h (${f(mAct)} MW).`;
    const bal = G.balance || {}, dd = Object.keys(bal).sort().slice(-45);
    if (dd.length) {
      const barras = [];
      dd.forEach((d, i) => { barras.push([i + 0.05, i + 0.5, 0, bal[d].imp_col || 0, "var(--g-col)"]); barras.push([i + 0.5, i + 0.95, 0, bal[d].exp_col || 0, "var(--g-warn)"]); });
      const topb = techo(dd.map(d => Math.max(bal[d].imp_col || 0, bal[d].exp_col || 0)), 20);
      const xt = dd.map((d, i) => [i + 0.5, d.slice(8) === "01" || i === 0 || i === dd.length - 1 ? fechaCorta(d).slice(4) : null]).filter(x => x[1]);
      grafico("g-imp-dias", { x0: 0, x1: dd.length, y0: 0, y1: topb, yt: marcasY(topb), xt, series: [{ tipo: "barras", d: barras }] });
      const br = dd.map((d, i) => [i, i + 1, 0, bal[d].otros || 0, "var(--g-ok)"]);
      const topr = techo(dd.map(d => bal[d].otros || 0), 20);
      grafico("g-ren-dias", { h: 170, x0: 0, x1: dd.length, y0: 0, y1: topr, yt: marcasY(topr), xt, series: [{ tipo: "barras", d: br }] });
    }
    const pr = u24.reduce((a, p) => a + (p.ren || 0), 0) / u24.length;
    $("g-ren-kpis").innerHTML = k("Ahora (" + ult.k.slice(11) + ")", ult.ren, "var(--g-ok)") + k("Promedio últimas 24 h", pr, "var(--g-ok)") + k("Máximo en 72 h", Math.max(...P.map(p => p.ren || 0)), "var(--g-ok)");
    const rr = P.map(p => [p.t, p.ren]), tr = techo(rr.map(p => p[1]), 30);
    grafico("g-ren-72", { h: 170, x0: e.t0, x1: e.t1, y0: 0, y1: tr, yt: marcasY(tr), xt: e.xt, series: [{ d: rr, c: "var(--g-ok)", w: 2.5 }] });
  }

  /* ---------- Ríos y centrales ---------- */
  const CENTRALES = [
    { k: "paute", n: "Complejo Paute", s: "Mazar · Molino · Sopladora", rio: "Paute", pl: ["Paute", "Sopladora", "Mazar"], cap: 1757 },
    { k: "coca", n: "Coca Codo Sinclair", s: "la central más grande del país", rio: "Coca", pl: ["Coca Codo"], cap: 1500 },
    { k: "pastaza", n: "Agoyán + San Francisco", s: "Celec Hidroagoyán", rio: "Pastaza", pl: ["Agoyán", "San Francisco"], cap: 386 },
    { k: "zamora", n: "Delsitanisagua", s: "Zamora Chinchipe", rio: "Zamora", pl: ["Delsitanisagua"], cap: 180 },
    { k: "jubones", n: "Minas San Francisco", s: "Azuay y El Oro", rio: "Jubones", pl: ["Minas San Francisco"], cap: 275 }];
  const COLP = { "Paute": "var(--g-real)", "Sopladora": "var(--g-col)", "Mazar": "var(--g-mod)", "Coca Codo": "var(--g-real)", "Agoyán": "var(--g-warn)", "San Francisco": "var(--g-therm)", "Delsitanisagua": "var(--g-real)", "Minas San Francisco": "var(--g-real)" };
  const hoyEc = () => new Date(Date.now() - 5 * 36e5).toISOString().slice(0, 10);
  function bloquesN(n) {   // bloques de los últimos n días con su hora absoluta
    const out = [];
    Object.keys(G.plantas || {}).sort().slice(-n).forEach(d => bloques(d).forEach(b => out.push(Object.assign({ d, ta: local(d + "T00:00").getTime() + b.h0 * 36e5, tb: local(d + "T00:00").getTime() + b.h1 * 36e5 }, b))));
    return out;
  }
  function rios() {
    const RR = {}; (G.rios || []).forEach(r => RR[r.clave] = r);
    const RE = G.rios_reales || {}, BL = bloquesN(4), hoy = hoyEc();
    const ult12 = BL.slice(-6), mwDe = (c, bs) => bs.length ? bs.reduce((a, b) => a + c.pl.reduce((x, p) => x + (b.mw[p] || 0), 0), 0) / bs.length : null;
    const CH = (G.coca_horas || []).filter(x => x[1] != null);
    const rio24 = t => { const k = new Date(t - 5 * 36e5).toISOString().slice(0, 13), x = CH.find(y => y[0] === k); return x ? x[1] : null; };
    const paro24 = BL.filter(b => b.tb > Date.now() - 864e5 && b.mw["Coca Codo"] != null && b.mw["Coca Codo"] < 150 && (rio24(b.ta) || 0) > 150)
      .reduce((a, b) => a + Math.round((b.tb - Math.max(b.ta, Date.now() - 864e5)) / 36e5), 0);   // horas en paro con lo REAL de Cenace (27 nov)
    if ($("g-sem")) $("g-sem").innerHTML = CENTRALES.map(c => {
      const r = RR[c.k] || {}, me = RE[c.k] || [], ih = (r.dias || []).indexOf(hoy);
      const ultMed = me.length && me[me.length - 1][0] >= new Date(Date.now() - 2 * 864e5 - 5 * 36e5).toISOString().slice(0, 10) ? me[me.length - 1] : null;
      const q = ultMed ? ultMed[1] : (ih >= 0 ? (r.q_c || r.q)[ih] : null);
      const ref = me.length >= 10 ? me.slice(-31, -1).map(x => x[1]) : (r.q_c || r.q || []).slice(0, Math.max(1, ih));
      const prom = ref.length ? ref.reduce((a, b) => a + b, 0) / ref.length : null, pct = q && prom ? Math.round(q / prom * 100) : null;
      const mw = mwDe(c, ult12), uso = mw != null ? Math.round(mw / c.cap * 100) : null;
      const est = c.k === "coca" && paro24 >= 2 ? ["mal", `Paro de ~${paro24} h en 24 h`] : pct != null && pct < 60 ? ["med", "Río bajo"] : pct != null && pct > 180 ? ["med", "Río alto"] : uso != null && uso < 10 ? ["mal", "Casi sin generar"] : ["ok", "Normal"];
      return `<div class="g-box" style="display:grid;gap:2px"><div style="display:flex;justify-content:space-between;align-items:center;gap:6px"><b>${esc(c.n)}</b><span class="g-est ${est[0]}"><i></i>${est[1]}</span></div>
        <div class="g-sub">${esc(c.s)} · río ${esc(c.rio)}</div>
        <div class="g-fila"><span>Caudal ${ultMed ? "medido (Celec)" : "previsto (GloFAS)"}</span><b>${f(q)} m³/s</b></div>
        <div class="g-fila"><span>Frente al último mes</span><b>${pct == null ? "–" : pct + " %"}</b></div><div class="g-bar"><i style="width:${Math.min(100, pct || 0)}%;background:${pct != null && pct < 60 ? "var(--g-warn)" : "var(--g-col)"}"></i></div>
        <div class="g-fila"><span>Generando (últimas 12 h)</span><b>${f(mw)} MW</b></div>
        <div class="g-fila"><span>De su capacidad (${f(c.cap)} MW)</span><b>${uso == null ? "–" : uso + " %"}</b></div><div class="g-bar"><i style="width:${Math.min(100, uso || 0)}%;background:var(--g-ok)"></i></div></div>`;
    }).join("");
    // Coca Codo hora a hora
    const CC = (G.coca_horas || []).slice(-RANGO);
    if (CC.length > 3) {
      const tOf = k => local(k.slice(0, 13) + ":00").getTime();
      const x0 = tOf(CC[0][0]), x1 = tOf(CC[CC.length - 1][0]) + 36e5;
      // Luis 27 nov ("está mal el gráfico de barras"): las barras son lo que generó DE VERDAD (Cenace, los mismos bloques
      // que la línea de "Generación hidroeléctrica"); antes salían del caudal turbinado de Celec × 5,25, que llega escalonado.
      const rioEn = t => { const k = new Date(t - 5 * 36e5).toISOString().slice(0, 13), x = CC.find(y => y[0] === k); return x ? x[1] : null; };
      const BLc = bloquesN(Math.ceil(RANGO / 24) + 1).filter(b => b.tb > x0 && b.ta < x1 && b.mw["Coca Codo"] != null);
      const enParo = b => (b.mw["Coca Codo"] || 0) < 150 && (rioEn(Math.max(b.ta, x0)) || 0) > 150;
      const barras = BLc.map(b => [Math.max(b.ta, x0) + 3e5, Math.min(b.tb, x1) - 3e5, 0, b.mw["Coca Codo"] || 0, enParo(b) ? "var(--g-crit)" : "var(--g-ok)"]);
      const zonas = BLc.filter(enParo).map(b => [Math.max(b.ta, x0), Math.min(b.tb, x1), "var(--g-crit)"]);
      const xt = marcasHora(CC.map(x => x[0]), tOf);
      grafico("g-cc", { x0, x1, y0: 0, y1: 1500, yt: [0, 300, 600, 900, 1200, 1500], xt, zonas, series: [{ tipo: "barras", d: barras }] });
      // el aviso cuenta el paro completo (hasta 72 h) aunque el gráfico muestre 24 h; sale solo si el paro toca lo que se ve
      const CT = G.coca_horas || [], t0 = tOf(CT[0][0]), rioT = t => { const k = new Date(t - 5 * 36e5).toISOString().slice(0, 13), x = CT.find(y => y[0] === k); return x ? x[1] : null; };
      const PB = bloquesN(4).filter(b => b.ta >= t0 && b.ta < x1 && b.mw["Coca Codo"] != null && b.mw["Coca Codo"] < 150 && (rioT(b.ta) || 0) > 150);
      const hs = PB.reduce((a, b) => a + (b.tb - b.ta) / 36e5, 0);
      if (hs >= 2 && BLc.some(enParo)) {
        // Luis 2 ene: si el río que publica Celec queda fijo durante el paro (1 ene: 183 m³/s por 28 h), no se calcula la energía que se dejó de generar
        let sub = null, fijo = 0, run = 0, ant = null;
        CT.forEach((x, i) => {
          if (i >= 2 && !sub && CT[i - 2][1] != null && x[1] >= CT[i - 2][1] * 1.5 && x[1] - CT[i - 2][1] >= 100) sub = [CT[i - 2], x];
          const t = tOf(x[0]); if (x[1] == null) return; if (!PB.some(b => b.ta < t + 36e5 && b.tb > t)) { run = 0; ant = null; return; }
          run = x[1] === ant ? run + 1 : 1; ant = x[1]; fijo = Math.max(fijo, run); });
        const quieto = fijo >= 6, diaDe = t => new Date(t - 5 * 36e5).toISOString().slice(0, 10), dias = [...new Set(PB.map(b => diaDe(b.ta)))];
        const cuando = dias.length === 1 ? `el ${new Date(dias[0] + "T12:00:00Z").toLocaleDateString("es-EC", { weekday: "long", day: "numeric", month: "long", timeZone: "UTC" }).replace(",", "")}` : "en las últimas 72 h";
        const perd = PB.reduce((a, b) => a + (b.tb - b.ta) / 36e5 * Math.max(0, Math.min(1200, 5.25 * (rioT(b.ta) - 21)) - b.mw["Coca Codo"]), 0);
        $("g-cc-alerta").innerHTML = `<div class="g-alerta">⚠️ <b>Paro de Coca Codo:</b> ${f(Math.round(hs))} h casi sin generar ${cuando}${sub && !quieto ? `; el río subió de ${f(sub[0][1])} a ${f(sub[1][1])} m³/s en 2 h (${sub[1][0].slice(11, 13)}:00), la señal típica de una crecida con sedimentos` : ""}. ${quieto ? `El caudal del río que publica Celec no cambió en ${fijo} de esas horas, así que no calculamos cuánta energía se dejó de generar.` : `Con el río que tenía pudo generar ~${f(Math.round(perd / 100) * 100)} MWh más.`}</div>`;
      } else $("g-cc-alerta").innerHTML = "";
    }
    // Luis 19 nov: tres gráficas separadas (Mazar, cuenca del Paute, río Coca), 48 h, promedio de 6 h y lo normal del mes
    const MH = G.mazar_horas || {}, MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"];
    const nomMes = MESES[(MH.mes || 1) - 1];
    function horaria(id, filas, normal, refTxt, col) {
      const DA = (filas || []).filter(x => x[1] != null), D = DA.slice(-RANGO);
      if (D.length < 4) { $(`g-${id}-t`).textContent = "Se está juntando el dato hora a hora (empezó el 19 nov)."; $(`g-${id}`).style.display = "none"; return; }
      $(`g-${id}`).style.display = "";
      const tOf = k => local(k.slice(0, 13) + ":00").getTime(), pts = D.map(x => [tOf(x[0]) + 18e5, x[1]]), todos = DA.map(x => [tOf(x[0]) + 18e5, x[1]]);
      // el promedio de 6 h usa también las horas anteriores a la ventana (así no arranca "en frío" en la vista de 24 h)
      const m6 = pts.map(p => { const w = todos.filter(q => q[0] > p[0] - 6 * 36e5 && q[0] <= p[0]); return [p[0], w.reduce((a, q) => a + q[1], 0) / w.length]; });
      const x0 = tOf(D[0][0]), x1 = tOf(D[D.length - 1][0]) + 36e5, top = techo(D.map(x => x[1]).concat(normal ? [normal * 1.08] : []), 10);
      const xt = marcasHora(D.map(x => x[0]), tOf);
      const series = [{ d: pts, c: col, w: 0.01, puntos: true, r: 2.2 }, { d: m6, c: col, w: 2.8 }];
      if (normal) series.push({ d: [[x0, normal], [x1, normal]], c: "var(--g-warn)", w: 1.4, dash: "6 4" });
      grafico(`g-${id}`, { h: 200, x0, x1, y0: 0, y1: top, yt: marcasY(top), xt, series });
      const u = m6[m6.length - 1][1];
      $(`g-${id}-t`).textContent = `Ahora ~${f(u)} m³/s (promedio de 6 h, ${D[D.length - 1][0].slice(11, 13)}:00)` + (normal ? ` · ${f(u / normal * 100)} % de lo normal en ${nomMes} (${f(normal)} m³/s, ${refTxt})` : "");
    }
    const CT = (MH.cota || []).filter(x => x[1] != null).slice(-RANGO);
    if (CT.length < 4) { $("g-cota-t").textContent = "Se está juntando la cota hora a hora (empezó el 25 nov)."; $("g-cota").style.display = "none"; }
    else {
      $("g-cota").style.display = "";
      const tOf = k => local(k.slice(0, 13) + ":00").getTime(), x0 = tOf(CT[0][0]), x1 = tOf(CT[CT.length - 1][0]) + 36e5;
      const vs = CT.map(x => x[1]), lo = Math.min(2115, ...vs), hi = Math.max(...vs);
      // revisión 25 nov: las marcas deben ser múltiplos del paso (antes arrancaban en x,5 y se rotulaban redondeadas)
      const st = [1, 2, 5, 10].find(p => (hi - lo + 0.5) / p <= 6) || 10;   // como mucho ~6 marcas
      const y0 = Math.floor((lo - 0.25) / st) * st, y1 = Math.max(y0 + 2 * st, Math.ceil((hi + 0.25) / st) * st), yt = [];
      for (let v = y0; v <= y1; v += st) yt.push(v);
      grafico("g-cota", { h: 200, x0, x1, y0, y1, yt, xt: marcasHora(CT.map(x => x[0]), tOf), notas: [[x1, 2115, "2.115 m: mínimo operativo"]], series: [
        { tipo: "franja", d: [[x0, 2115, 2116], [x1, 2115, 2116]], c: "var(--g-crit)", op: 0.22 },   // Luis 25 nov: zona crítica 2.116–2.115
        { d: [[x0, 2116], [x1, 2116]], c: "var(--g-crit)", w: 1.2, dash: "5 4" },
        { d: [[x0, 2115], [x1, 2115]], c: "var(--g-crit)", w: 2.6 },
        { d: CT.map(x => [tOf(x[0]) + 18e5, x[1]]), c: "var(--g-real)", w: 2.4, puntos: true, r: 2 }] });
      const u = CT[CT.length - 1], a24 = (MH.cota || []).find(x => x[0] === new Date(tOf(u[0]) - 864e5 - 5 * 36e5).toISOString().slice(0, 13));
      const dc = a24 ? Math.round((u[1] - a24[1]) * 100) : null;
      $("g-cota-t").textContent = `Ahora ${f(u[1], 2)} m (${u[0].slice(11, 13)}:00)` + (dc != null ? ` · ${dc >= 0 ? "subió" : "bajó"} ${Math.abs(dc)} cm en 24 h` : "") + (u[1] >= 2116 ? ` · ${f((u[1] - 2115) * 100)} cm sobre el mínimo operativo de 2.115 m (${f((u[1] - 2116) * 100)} cm antes de entrar a la zona crítica)`
        : u[1] >= 2115 ? ` · EN ZONA CRÍTICA: ${f((u[1] - 2115) * 100)} cm sobre el mínimo operativo de 2.115 m` : ` · ${f((2115 - u[1]) * 100)} cm BAJO el mínimo operativo de 2.115 m`);
    }
    // Luis 27 nov: Amaluza (cota) y Molino (MW) hora a hora
    const AM = (MH.amaluza || []).filter(x => x[1] != null).slice(-RANGO);
    if (AM.length < 4) { $("g-am-t").textContent = "Se está juntando la cota de Amaluza hora a hora (empezó el 27 nov)."; $("g-am").style.display = "none"; $("g-am-mw").style.display = "none"; }
    else {
      $("g-am").style.display = ""; $("g-am-mw").style.display = "";
      const tOf = k => local(k.slice(0, 13) + ":00").getTime(), x0 = tOf(AM[0][0]), x1 = tOf(AM[AM.length - 1][0]) + 36e5;
      const vs = AM.map(x => x[1]), lo = Math.min(...vs), hi = Math.max(...vs);
      const st = [0.5, 1, 2, 5].find(p => (hi - lo + 0.3) / p <= 6) || 5;
      const y0 = Math.floor((lo - 0.15) / st) * st, y1 = Math.max(y0 + 2 * st, Math.ceil((hi + 0.15) / st) * st), yt = [];
      for (let v = y0; v <= y1 + 1e-9; v += st) yt.push(Math.round(v * 10) / 10);
      const xt = marcasHora(AM.map(x => x[0]), tOf);
      grafico("g-am", { h: 170, x0, x1, y0, y1, yt, yd: st < 1 ? 1 : 0, L: st < 1 ? 14 : 0, xt, series: [{ d: AM.map(x => [tOf(x[0]) + 18e5, x[1]]), c: "var(--g-col)", w: 2.4, puntos: true, r: 2 }] });
      const BLm = bloquesN(Math.ceil(RANGO / 24) + 1).filter(b => b.tb > x0 && b.ta < x1);
      const barras = BLm.map(b => [Math.max(b.ta, x0) + 3e5, Math.min(b.tb, x1) - 3e5, 0, b.mw["Paute"] || 0, "var(--g-real)"]);
      const topm = techo(barras.map(b => b[3]), 200);
      grafico("g-am-mw", { h: 130, L: st < 1 ? 14 : 0, x0, x1, y0: 0, y1: topm, yt: marcasY(topm), xt, series: [{ tipo: "barras", d: barras }] });
      const u = AM[AM.length - 1], a24 = (MH.amaluza || []).find(x => x[0] === new Date(tOf(u[0]) - 864e5 - 5 * 36e5).toISOString().slice(0, 13));
      const dc = a24 ? Math.round((u[1] - a24[1]) * 100) : null, ub = BLm[BLm.length - 1];
      const hh = t => { const q = new Date(t - 5 * 36e5); return String(q.getUTCHours()).padStart(2, "0") + ":" + String(q.getUTCMinutes()).padStart(2, "0"); };
      $("g-am-t").textContent = `Amaluza ahora ${f(u[1], 2)} m (${u[0].slice(11, 13)}:00)` + (dc != null ? ` · ${dc >= 0 ? "subió" : "bajó"} ${Math.abs(dc)} cm en 24 h` : "")
        + (ub ? ` · Molino generó ~${f(ub.mw["Paute"] || 0)} MW entre ${hh(ub.ta)} y ${hh(ub.tb)}` : "");
    }
    horaria("mq", MH.serie, MH.normal_mes, "2010–hoy", "var(--g-real)");
    horaria("mc", MH.cuenca, MH.normal_cuenca, MH.anios_cuenca ? `${MH.anios_cuenca} años` : "", "var(--g-col)");
    horaria("mk", MH.coca, MH.normal_coca, (MH.anios_coca || []).join(" y "), "var(--g-ok)");
    const T = G.ccs_crecida, rc = RR.coca;
    if (rc && T) {
      const ih = rc.dias.indexOf(hoy), qq = rc.med_c || rc.q_c || rc.q;
      const fac = q => { const t = T.find(t => q >= t.desde && (t.hasta == null || q < t.hasta)); return t ? t.factor : 1; };
      $("g-cc-riesgo-txt").textContent = `Según el caudal previsto del Coca y lo que pasó en el último año (Celec): ` + T.filter(t => t.desde > 0 && t.dias).map(t => `con más de ${f(t.desde)} m³/s rinde ${f(t.rendimiento * 100)} % (${t.dias} días)`).join("; ") + ". Una subida de más del 50 % en 2–3 h también es señal de alerta.";
      $("g-cc-riesgo").innerHTML = ih < 0 ? "" : [1, 2, 3, 4, 5, 6, 7].map(k => { const q = qq[ih + k]; if (q == null) return ""; const fa = fac(q), e = fa < 0.9 ? ["mal", "Alto"] : fa < 0.995 ? ["med", "Medio"] : ["ok", "Bajo"];
        return `<div>${fechaCorta(rc.dias[ih + k])}<b class="g-mono">${f(q)} m³/s</b><span class="g-est ${e[0]}"><i></i>${e[1]}</span></div>`; }).join("");
    }
    // un río por central
    $("g-rios").innerHTML = CENTRALES.map((c, i) => { const r = RR[c.k]; if (!r) return "";
      const nota = r.ratio ? `GloFAS ${r.ratio < 0.8 ? "exagera" : r.ratio > 1.25 ? "se queda corto" : "acierta"}: lo medido es ${f(r.ratio * 100)} % de lo que dice (últimos ${r.ratio_dias} días)${r.ratio_reciente ? `, ${f(r.ratio_reciente * 100)} % el último día completo` : ""}${r.metodo_c === "simulador" ? ". El pronóstico es el mismo que usa el simulador: parte de lo medido por Celec y sigue el cambio (sube o baja) que pronostica GloFAS." : ". El pronóstico parte de lo último medido y se acerca al promedio de 14 días con los días."}` : "Celec no publica el caudal de este río (Agoyán y San Francisco son de otra unidad de Celec): se muestra GloFAS sin corregir.";
      return `<div class="g-box g-col"><div style="display:flex;justify-content:space-between;flex-wrap:wrap;gap:4px 12px;align-items:baseline"><h3 class="g-h3">Río ${esc(c.rio)} → ${esc(c.n)}</h3><span class="g-note">${nota}</span></div>
        <div class="g-dos"><div class="g-chart"><div class="g-lbl" id="g-rq-t${i}"></div>
        <div class="g-legend" style="margin:4px 0"><span><i class="s" style="background:var(--g-ink);border-radius:50%;width:8px;height:8px"></i>medido por Celec</span><span><i style="background:var(--g-real);height:3px"></i>${r.ratio ? "pronóstico corregido" : "pronóstico GloFAS"}</span>${r.ratio && (r.ratio < 0.8 || r.ratio > 1.25) && r.ratio > 0.2 ? `<span><i class="d" style="border-top-color:var(--g-muted)"></i>GloFAS sin corregir</span>` : ""}<span><i class="s" style="background:var(--g-real);opacity:.25"></i>rango probable</span></div><svg id="g-rq-${i}" role="img" aria-label="Caudal del río ${esc(c.rio)}"></svg></div>
        <div class="g-chart"><div class="g-lbl">Generación cada 2 h (MW, Cenace)</div>
        <div class="g-legend" style="margin:4px 0">${c.pl.map(p => `<span><i class="s" style="background:${COLP[p]}"></i>${esc(NOMBRE[p] || p)}</span>`).join("")}<span><i class="d" style="border-top-color:var(--g-warn)"></i>capacidad ${f(c.cap)} MW</span></div><svg id="g-rg-${i}" role="img" aria-label="Generación de ${esc(c.n)}"></svg></div></div></div>`; }).join("");
    CENTRALES.forEach((c, i) => { const r = RR[c.k]; if (!r) return;
      const n = r.dias.length, ih = r.dias.indexOf(hoy), idx = d => r.dias.indexOf(d);
      const qc = r.q_c || r.q, p25 = r.p25_c || r.p25, p75 = r.p75_c || r.p75;
      const med = (RE[c.k] || []).map(([d, q]) => [idx(d), q]).filter(p => p[0] >= 0);
      const crudo = r.ratio && (r.ratio < 0.8 || r.ratio > 1.25) && r.ratio > 0.2;
      const top = techo(qc.concat(p75, med.map(p => p[1]), crudo ? r.q : []), 20);
      const xt = r.dias.map((d, j) => [j, j === ih ? "hoy" : (j % 7 === 0 ? fechaCorta(d).slice(4) : null)]).filter(x => x[1]);
      const series = [{ tipo: "franja", d: r.dias.map((d, j) => [j, j >= ih ? p25[j] : null, j >= ih ? p75[j] : null]), c: "var(--g-real)", op: 0.22 }];
      if (crudo) series.push({ d: r.dias.map((d, j) => [j, r.q[j]]), c: "var(--g-muted)", w: 1.2, dash: "3 4" });
      series.push({ d: r.dias.map((d, j) => [j, qc[j]]), c: "var(--g-real)", w: 2.8 }, { d: med, c: "var(--g-ink)", w: 1.4, puntos: true, r: 3.2 });
      grafico(`g-rq-${i}`, { h: 230, x0: 0, x1: n - 1, y0: 0, y1: top, yt: marcasY(top), xt, marcas: ih >= 0 ? [[ih, ""]] : [], series });
      const q0 = ih >= 0 ? qc[ih] : null, q7 = ih >= 0 ? qc[Math.min(n - 1, ih + 7)] : null;
      if (q0 && q7) { const cc = (q7 / q0 - 1) * 100; $(`g-rq-t${i}`).textContent = `Caudal (m³/s): ${f(q0)} hoy → ${f(q7)} en 7 días (${cc >= 0 ? "+" : "−"}${f(Math.abs(cc))} %)` + (med.length ? ` · último medido: ${f(med[med.length - 1][1])}` : ""); }
      if (BL.length) {
        const x0 = BL[0].ta, x1 = BL[BL.length - 1].tb, barras = [];
        BL.forEach(b => { let y = 0; c.pl.forEach(p => { const v = b.mw[p] || 0; barras.push([b.ta, b.tb, y, y + v, COLP[p]]); y += v; }); });
        const xtg = []; Object.keys(G.plantas || {}).sort().slice(-4).forEach(d => xtg.push([local(d + "T12:00").getTime(), fechaCorta(d)]));
        const topg = techo([c.cap * 1.02], 50);
        grafico(`g-rg-${i}`, { h: 230, x0, x1, y0: 0, y1: topg, yt: marcasY(topg), xt: xtg, series: [{ tipo: "barras", d: barras }, { d: [[x0, c.cap], [x1, c.cap]], c: "var(--g-warn)", w: 1.2, dash: "5 4" }] });
      }
    });
    // ríos de las demás hidroeléctricas (GloFAS frente a su normal para la fecha)
    const RX = G.rios_extra || [];
    $("g-rios-extra").innerHTML = RX.map((r, i) => `<div class="g-box" style="display:grid;gap:4px"><div style="display:flex;justify-content:space-between;gap:6px;align-items:center;padding-right:36px"><b>Río ${esc(r.rio)}</b><span class="g-est" id="g-rx-e${i}"></span></div>
      <div class="g-sub">${esc(r.central)} · ${f(r.cap)} MW</div><div class="g-fila"><span>Hoy frente a lo normal para la fecha</span><b id="g-rx-h${i}">–</b></div><div class="g-fila"><span>En 7 días</span><b id="g-rx-s${i}">–</b></div>
      <div class="g-chart"><svg id="g-rx-${i}" role="img" aria-label="Caudal del río ${esc(r.rio)} frente a lo normal"></svg></div></div>`).join("");
    RX.forEach((r, i) => {
      const n = (r.dias || []).length; if (!n) return;
      const ih = r.dias.indexOf(hoy), pct = j => r.q[j] != null && r.normal[j] ? Math.round(r.q[j] / r.normal[j] * 100) : null;
      const ph = ih >= 0 ? pct(ih) : null, p7 = ih >= 0 ? pct(Math.min(n - 1, ih + 7)) : null;
      const fp = v => v == null ? "–" : v >= 300 ? `${f(v / 100, v >= 1000 ? 0 : 1)} veces lo normal` : v + " %";
      $(`g-rx-h${i}`).textContent = fp(ph); $(`g-rx-s${i}`).textContent = fp(p7);
      const e = ph == null ? null : ph < 60 ? ["med", "Bajo"] : ph > 180 ? ["mal", "Crecido"] : ph > 130 ? ["med", "Alto"] : ["ok", "Normal"];
      if (e) { const el = $(`g-rx-e${i}`); el.className = "g-est " + e[0]; el.innerHTML = `<i></i>${e[1]}`; }
      const top = techo(r.q.concat(r.normal, r.p75 || []).filter(x => x != null), 10);
      const xt = r.dias.map((d, j) => [j, j === ih ? "hoy" : (j % 14 === 0 ? fechaCorta(d).slice(4) : null)]).filter(x => x[1]);
      grafico(`g-rx-${i}`, { h: 150, x0: 0, x1: n - 1, y0: 0, y1: top, yt: marcasY(top), xt, marcas: ih >= 0 ? [[ih, ""]] : [],
        series: [{ tipo: "franja", d: r.dias.map((d, j) => [j, j >= ih ? (r.p25 || [])[j] : null, j >= ih ? (r.p75 || [])[j] : null]), c: "var(--g-real)", op: 0.2 },
                 { d: r.dias.map((d, j) => [j, r.normal[j]]), c: "var(--g-muted)", w: 1.3, dash: "4 4" },
                 { d: r.dias.map((d, j) => [j, r.q[j]]), c: "var(--g-real)", w: 2.4 }] });
    });
    const O = G.otras_rios;
    $("g-rios-nota").textContent = (O ? `El simulador ya usa estos ríos: Agoyán, San Francisco, Delsitanisagua y Minas San Francisco (${f(O.mw_total)} MW de las ${f(O.other)} MW de "otras hidroeléctricas") siguen el pronóstico de su propio río, y cada día aprende cuánto de lo que promete GloFAS se cumple. ` : "") +
      (RX.length ? "En los ríos de las demás hidroeléctricas: línea = GloFAS (30 días atrás y 30 adelante), punteada = su caudal normal para esa fecha (promedio GloFAS 1995–2024), franja = rango probable. " : "") +
      `Fuentes: Celec (caudales medidos y Coca Codo hora a hora), Cenace (generación de cada central), GloFAS de Copernicus vía Open-Meteo (pronóstico). Actualizado: ${esc((G.actualizado || "").replace("T", " "))}.`;
  }

  /* ---------- demanda real ---------- */
  let DIST = null, cargDist = false;
  const NOMBRES_DIST = { "CNEL GUAYAQUIL": "CNEL Guayaquil", "E.E. QUITO": "Empresa Eléctrica Quito", "CNEL MANABÍ": "CNEL Manabí",
    "CNEL GUAYAS LOS RÍOS": "CNEL Guayas–Los Ríos", "CNEL EL ORO": "CNEL El Oro", "CNEL MILAGRO": "CNEL Milagro", "E.E. CENTRO SUR": "Centrosur (Cuenca)",
    "CNEL SANTA ELENA": "CNEL Santa Elena", "CNEL SANTO DOMINGO": "CNEL Santo Domingo", "CNEL ESMERALDAS": "CNEL Esmeraldas", "E.E. AMBATO": "Empresa Eléctrica Ambato",
    "EMELNORTE": "Emelnorte (Ibarra)", "CNEL LOS RÍOS": "CNEL Los Ríos", "ELEPCO": "Elepco (Cotopaxi)", "CNEL SUCUMBÍOS": "CNEL Sucumbíos",
    "E.E. REGIONAL SUR": "Empresa Eléctrica Regional Sur (Loja)", "E.E. RIOBAMBA": "Empresa Eléctrica Riobamba", "E.E. AZOGUES": "Empresa Eléctrica Azogues", "CNEL LOS BOLÍVAR": "CNEL Bolívar" };
  const NOM_DIST = n => NOMBRES_DIST[n] || n;
  function dem() {
    const P = PUNTOS().filter(p => p.dem != null);
    if (!P.length) return;
    const ult = P[P.length - 1], dia = ult.k.slice(0, 10);
    const dd = k => { const d = new Date(dia + "T12:00:00"); d.setDate(d.getDate() - k); return d.toISOString().slice(0, 10); };
    const serie = d => P.filter(p => p.k.slice(0, 10) === d).map(p => [+p.k.slice(11, 13) + (+p.k.slice(14, 16)) / 60, p.dem]);
    const hoy = serie(dia), ayer = serie(dd(1)), ante = serie(dd(2));
    const enHora = (s, h) => { const x = s.find(q => Math.abs(q[0] - h) < 0.01); return x ? x[1] : null; };
    const hU = hoy[hoy.length - 1][0], prev = hoy.length > 1 ? hoy[hoy.length - 2][1] : null;
    const vAyer = enHora(ayer, hU), media = a => a.length ? a.reduce((x, y) => x + y[1], 0) / a.length : null;
    const comp = (a, b) => b == null ? "" : `<div class="g-fila"><span>${a}</span><b class="${ult.dem - b < 0 ? "g-ok" : "g-ko"}">${ult.dem - b > 0 ? "+" : ""}${f(ult.dem - b)} MW</b></div>`;
    const hh = h => String(Math.floor(h)).padStart(2, "0") + ":" + (h % 1 ? "30" : "00");
    $("g-dem-kpis").innerHTML =
      `<div class="g-box"><div class="g-lbl">Demanda del país, ${hh(hU)}</div><div class="g-big">${f(ult.dem)}<small>MW</small></div>${comp("frente a media hora antes", prev)}${comp("frente a ayer a esta hora", vAyer)}</div>` +
      `<div class="g-box"><div class="g-lbl">Promedio de hoy (hasta ${hh(hU)})</div><div class="g-big">${f(media(hoy))}<small>MW</small></div><div class="g-fila"><span>ayer, mismas horas</span><b>${f(media(ayer.filter(q => q[0] <= hU)))}</b></div></div>` +
      `<div class="g-box"><div class="g-lbl">Máximo de hoy</div><div class="g-big">${f(Math.max(...hoy.map(q => q[1])))}<small>MW</small></div><div class="g-fila"><span>máximo de ayer</span><b>${f(ayer.length ? Math.max(...ayer.map(q => q[1])) : null)}</b></div></div>`;
    // Luis 25 nov: demanda nacional seguida, últimas 24 o 72 h
    const PH = P.filter(p => p.t > ult.t - RANGO * 36e5);
    if (PH.length > 2) {
      const vals = PH.map(p => p.dem), y0h = Math.floor(Math.min(...vals) / 500) * 500, y1h = Math.ceil(Math.max(...vals) / 500) * 500, yth = [];
      for (let v = y0h; v <= y1h; v += 500) yth.push(v);
      grafico("g-dem-h", { x0: PH[0].t, x1: ult.t, y0: y0h, y1: y1h, yt: yth, xt: marcasHora(PH.map(p => p.k), k => local(k).getTime()), series: [{ d: PH.map(p => [p.t, p.dem]), c: "var(--g-real)", w: 2.4 }] });
      const mx = PH.reduce((a, p) => p.dem > a.dem ? p : a), mn = PH.reduce((a, p) => p.dem < a.dem ? p : a);
      $("g-dem-h-t").textContent = `Últimas ${RANGO} h · máximo ${f(mx.dem)} MW (${mx.k.slice(11, 16)}${RANGO > 24 ? " del " + fechaCorta(mx.k.slice(0, 10)) : ""}) · mínimo ${f(mn.dem)} MW (${mn.k.slice(11, 16)}${RANGO > 24 ? " del " + fechaCorta(mn.k.slice(0, 10)) : ""})`;
    }
    const todos = hoy.concat(ayer, ante).map(q => q[1]);
    const y0 = Math.floor(Math.min(...todos) / 500) * 500, y1 = Math.ceil(Math.max(...todos) / 500) * 500;
    const yt = []; for (let v = y0; v <= y1; v += 500) yt.push(v);
    grafico("g-dem-dia", { x0: 0, x1: 24, y0, y1, yt, xt: [0, 3, 6, 9, 12, 15, 18, 21, 24].map(h => [h, h + ":00"]),
      series: [{ d: ante, c: "var(--g-muted)", w: 1.2, dash: "4 4" }, { d: ayer, c: "var(--g-muted)", w: 1.6 }, { d: hoy, c: "var(--g-real)", w: 3 }] });
    const dif = vAyer != null ? ult.dem - vAyer : null;
    $("g-dem-txt").textContent = dif == null ? "" : Math.abs(dif) < 100 ? `A las ${hh(hU)} el país consume casi lo mismo que ayer a esta hora.`
      : `A las ${hh(hU)} el país consume ${f(Math.abs(dif))} MW ${dif < 0 ? "menos" : "más"} que ayer a esta hora.`;   // Luis 26 nov: se quitó "menos demanda significa que Paute puede guardar agua" (no es tan directo)
    distribuidoras();
    anual();
    const L = (DIST && DIST.lecturas) || [], u = L[L.length - 1];
    if (u && u.total && new Date(u.ts).getTime() > ult.t + 10 * 60000) {
      const ant = u.anterior;
      $("g-dem-kpis").firstElementChild.outerHTML = `<div class="g-box"><div class="g-lbl">Demanda del país ahora (${u.ts.slice(11, 16)})</div><div class="g-big">${f(u.total)}<small>MW</small></div>` +
        (ant ? `<div class="g-fila"><span>frente a media hora antes</span><b class="${u.total - ant < 0 ? "g-ok" : "g-ko"}">${u.total - ant > 0 ? "+" : ""}${f(u.total - ant)} MW</b></div>` : "") +
        (enHora(ayer, +u.ts.slice(11, 13) + (+u.ts.slice(14, 16) >= 30 ? 0.5 : 0)) != null ? `<div class="g-fila"><span>frente a ayer a esta hora</span><b>${f(u.total - enHora(ayer, +u.ts.slice(11, 13) + (+u.ts.slice(14, 16) >= 30 ? 0.5 : 0)))} MW</b></div>` : "") + `</div>`;
    }
    $("g-dem-nota").textContent = "Fuente: Cenace, información operativa (datos preliminares del SCADA, cada media hora). La demanda por empresa se guarda desde el 1 de noviembre de 2026; desde el 25 de noviembre se lee cada media hora (antes, unas 3 veces al día).";
  }
  // Año por año (Luis 9–10 dic): registro/demanda_anual.json lo arma scripts/demanda_anual.py cada hora.
  let ANUAL = null, cargAnual = false;
  function anual() {
    if (!ANUAL) {
      if (!cargAnual) { cargAnual = true; fetch(CFG.url.replace("generacion.json", "demanda_anual.json") + "?t=" + Date.now(), { cache: "no-store" })
        .then(r => r.ok ? r.json() : null).then(j => { ANUAL = j || {}; if (ultimo === "dem") anual(); }).catch(() => { ANUAL = {}; anual(); }); }
      return;
    }
    const A = ANUAL.anios || [], box = $("g-anual-box");
    if (!box) return;
    if (!A.length) { box.hidden = true; return; }
    box.hidden = false;
    const MES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"];
    const fecha = k => `${+k.slice(8, 10)} ${MES[+k.slice(5, 7) - 1]}`;
    const ult = A[A.length - 1], yA = String(ult.anio), yP = String(ult.anio - 1), Y = ANUAL.ytd || {};
    const pk = Object.entries(ANUAL.picos || {}).sort((a, b) => b[1][0] - a[1][0])[0];
    const desdePk = Object.keys(ANUAL.picos || {}).sort()[0];
    const tarj = (t, v, sub) => `<div style="border:1px solid var(--g-line);border-radius:12px;padding:12px 14px"><div class="g-lbl">${t}</div><div class="g-big">${v}<small>MW</small></div><div class="g-fila"><span>${sub}</span></div></div>`;
    const dif = Y[yA] && Y[yP] ? Math.round((Y[yA] / Y[yP] - 1) * 100) : null;
    $("g-anual-kpis").innerHTML =
      (Y[yA] ? tarj(`${yA} hasta el ${fecha(ANUAL.hasta)}`, f(Y[yA]), dif != null ? `${dif >= 0 ? "+" : ""}${dif} % frente a ${yP} (${f(Y[yP])}) a la misma fecha` : "") : "") +
      tarj(`Día más alto de ${yA}`, f(ult.max), `${fecha(ult.fecha)} (promedio del día)`) +
      (pk ? tarj("Pico de media hora", f(pk[1][0]), `${fecha(pk[0])}, ${pk[1][1]} · registro desde el ${fecha(desdePk)} de ${desdePk.slice(0, 4)}`) : "");
    const W = 640, H = 250, L = 46, B = 34, T = 16;
    const mn = Math.floor(Math.min(...A.map(a => a.prom)) / 500) * 500 - 500, mx = Math.ceil(Math.max(...A.map(a => a.max)) / 500) * 500;
    const sy = v => T + (H - T - B) * (1 - (v - mn) / (mx - mn)), bw = (W - L - 10) / A.length;
    let g = "";
    for (let v = mn; v <= mx; v += 500) g += `<line x1="${L}" x2="${W - 6}" y1="${sy(v)}" y2="${sy(v)}" stroke="var(--g-line)"/><text x="${L - 6}" y="${sy(v) + 4}" font-size="11" text-anchor="end" fill="var(--g-muted)">${f(v)}</text>`;
    A.forEach((a, i) => {
      const x = L + i * bw + bw * 0.2, w = bw * 0.6, cur = i === A.length - 1;
      g += `<rect x="${x}" y="${sy(a.prom)}" width="${w}" height="${sy(mn) - sy(a.prom)}" rx="4" fill="var(--g-real)" opacity="${cur ? 1 : 0.55}"><title>${a.anio}: promedio ${f(a.prom)} MW; día más alto ${f(a.max)} MW (${fecha(a.fecha)})</title></rect>`;
      g += `<circle cx="${x + w / 2}" cy="${sy(a.max)}" r="5" fill="var(--g-warn)" stroke="none"><title>${a.anio}: día más alto ${f(a.max)} MW (${fecha(a.fecha)})</title></circle>`;
      g += `<text x="${x + w / 2}" y="${sy(a.prom) - 6}" font-size="11" text-anchor="middle" fill="var(--g-ink)">${f(a.prom)}</text>`;
      g += `<text x="${x + w / 2}" y="${H - 12}" font-size="12" text-anchor="middle" fill="var(--g-muted)">${a.anio}${cur ? "*" : ""}</text>`;
    });
    const sv = $("g-anual"); sv.setAttribute("viewBox", `0 0 ${W} ${H}`); sv.innerHTML = g;
    anios();
    $("g-anual-nota").textContent = `*${yA} hasta el ${fecha(ANUAL.hasta)}. 2024 bajó por los apagones de septiembre a diciembre. El promedio del día no es el pico: en las noches de días laborables suele pasar de 5.000 MW. Fuente: Cenace (balance diario y lecturas cada media hora; el pico es generación + importación − exportación). Años anteriores a ${A[0].anio}, en revisión.`;
  }
  // "2026 frente a años anteriores" (Luis 10 dic): una línea por año, con botones para mostrar u ocultar cada año.
  const COL_ANIO = ["#94a3b8", "#a78bfa", "#34d399", "#f59e0b", "#f472b6", "var(--g-real)"];
  let ANIOS_ON = null, ANIOS_R = "año";
  function anios() {
    const S = (ANUAL && ANUAL.series) || {}, ys = Object.keys(S).sort(), box = $("g-anios-box");
    if (!box) return;
    if (!ys.length) { box.hidden = true; return; }
    box.hidden = false;
    if (!ANIOS_ON) ANIOS_ON = new Set(ys);
    const col = y => COL_ANIO[Math.max(0, COL_ANIO.length - (ys.length - ys.indexOf(y)))];
    const ch = $("g-anios-chips");
    if (!ch.childElementCount) {
      ch.innerHTML = ys.map(y => `<button type="button" data-y="${y}" style="display:inline-flex;align-items:center;gap:6px;border:1px solid var(--g-line);background:transparent;color:var(--g-ink);border-radius:999px;padding:6px 12px;font:inherit;font-size:13px;font-weight:600;cursor:pointer;min-height:36px"><i style="width:12px;height:4px;border-radius:2px;background:${col(y)}"></i>${y}</button>`).join("");
      ch.querySelectorAll("button").forEach(b => b.addEventListener("click", () => { const y = b.dataset.y; ANIOS_ON.has(y) ? ANIOS_ON.delete(y) : ANIOS_ON.add(y); anios(); }));
      $("g-anios-rango").querySelectorAll("button").forEach(b => b.addEventListener("click", () => { ANIOS_R = b.dataset.r; anios(); }));
    }
    ch.querySelectorAll("button").forEach(b => { const a = ANIOS_ON.has(b.dataset.y); b.setAttribute("aria-pressed", a); b.style.opacity = a ? 1 : 0.45; });
    const ult = S[ys[ys.length - 1]], dFin = ult[ult.length - 1][0];
    if (dFin < 30) ANIOS_R = "año";   // a inicios de año no hay 90 días del año en curso
    $("g-anios-rango").hidden = dFin < 30;
    $("g-anios-rango").querySelectorAll("button").forEach(b => b.setAttribute("aria-pressed", b.dataset.r === ANIOS_R));
    const d0 = ANIOS_R === "90" ? Math.max(1, dFin - 89) : 1, d1 = ANIOS_R === "90" ? dFin : 366;
    const vis = ys.filter(y => ANIOS_ON.has(y)).map(y => [y, S[y].filter(p => p[0] >= d0 && p[0] <= d1)]);
    const vals = vis.flatMap(([, p]) => p.map(q => q[1]));
    const mn = vals.length ? Math.floor(Math.min(...vals) / 500) * 500 : 2500, mx = vals.length ? Math.ceil(Math.max(...vals) / 500) * 500 : 5000;
    const W = 640, H = 280, L = 46, B = 30, T = 12;
    const sx = d => L + (W - L - 8) * (d - d0) / Math.max(1, d1 - d0), sy = v => T + (H - T - B) * (1 - (v - mn) / Math.max(1, mx - mn));
    let g = "";
    for (let v = mn; v <= mx; v += 500) g += `<line x1="${L}" x2="${W - 6}" y1="${sy(v)}" y2="${sy(v)}" stroke="var(--g-line)"/><text x="${L - 6}" y="${sy(v) + 4}" font-size="11" text-anchor="end" fill="var(--g-muted)">${f(v)}</text>`;
    const MES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"], INI = [1, 32, 60, 91, 121, 152, 182, 213, 244, 274, 305, 335];
    INI.forEach((d, i) => { if (d >= d0 && d <= d1) g += `<text x="${sx(d) + 4}" y="${H - 10}" font-size="11" fill="var(--g-muted)">${MES[i]}</text>`; });
    for (const [y, p] of vis) {
      if (!p.length) continue;
      const cur = y === ys[ys.length - 1];
      g += `<polyline points="${p.map(q => sx(q[0]).toFixed(1) + "," + sy(q[1]).toFixed(1)).join(" ")}" fill="none" stroke="${col(y)}" stroke-width="${cur ? 3 : 1.8}" stroke-linejoin="round"><title>${y}</title></polyline>`;
    }
    const sv = $("g-anios"); sv.setAttribute("viewBox", `0 0 ${W} ${H}`); sv.innerHTML = g;
    $("g-anios-nota").textContent = `Toca un año para mostrarlo u ocultarlo. En 2024 se ve la caída por los apagones de septiembre a diciembre; a fines de marzo de 2026, la baja coincide con la orden de que las empresas privadas usen su propia generación (17 mar). Fuente: Cenace (balance diario). Años anteriores a ${ys[0]}, en revisión.`;
  }
  function distribuidoras() {
    if (!DIST) {
      if (!cargDist) { cargDist = true; fetch(CFG.url.replace("generacion.json", "demanda_distribuidoras.json") + "?t=" + Date.now(), { cache: "no-store" })
        .then(r => r.ok ? r.json() : null).then(j => { DIST = j || { lecturas: [] }; if (ultimo === "dem") dem(); }).catch(() => { DIST = { lecturas: [] }; }); }
      return;
    }
    const L = DIST.lecturas || [];
    if (!L.length) { $("g-dist").innerHTML = `<p class="g-note">Todavía no hay lecturas por empresa.</p>`; return; }
    const u = L[L.length - 1], tu = new Date(u.ts).getTime();
    const hoyL = L.filter(r => new Date(r.ts).getTime() > tu - RANGO * 36e5);
    // Luis 25 nov: comparar con ayer a la misma hora (±45 min), no con la lectura anterior (podía ser de 10 h antes)
    const ayerL = L.reduce((b, r) => { const dt = Math.abs(new Date(r.ts).getTime() - (tu - 864e5)); return dt <= 45 * 60e3 && (!b || dt < b.dt) ? { r, dt } : b; }, null);
    $("g-dist-sub").textContent = `Lectura del Cenace de las ${u.ts.slice(11, 16)} · total ${f(u.total)} MW (CNEL ${f(u.cnel)} · empresas eléctricas ${f(u.empresas)})`;
    const orden = Object.entries(u.d).sort((a, b) => b[1] - a[1]);
    $("g-dist").innerHTML = orden.map(([n, v], i) => {
      const s = hoyL.map(r => [new Date(r.ts).getTime(), r.d[n]]).filter(q => q[1] != null);
      const ant = ayerL ? ayerL.r.d[n] : null;
      return `<div class="g-box" style="display:grid;gap:6px"><div class="g-lbl" style="padding-right:28px">${esc(NOM_DIST(n))}</div><div class="g-big" style="font-size:24px">${f(v)}<small>MW</small></div>` +
        (ant != null ? `<div class="g-fila"><span>frente a ayer a esta hora</span><b class="${v - ant < 0 ? "g-ok" : v - ant > 0 ? "g-ko" : ""}">${v - ant > 0 ? "+" : ""}${f(v - ant)}</b></div>` : "") +
        `<div class="g-chart"><svg id="g-dist-${i}" role="img" aria-label="Demanda de ${esc(NOM_DIST(n))}, últimas ${RANGO} h"></svg></div></div>`;
    }).join("");
    orden.forEach(([n], i) => {
      const s = hoyL.map(r => [new Date(r.ts).getTime(), r.d[n]]).filter(q => q[1] != null);
      if (s.length < 2) { const el = $("g-dist-" + i); if (el) el.parentNode.innerHTML = `<p class="g-note">La curva aparece con más lecturas.</p>`; return; }
      const top = Math.max(...s.map(q => q[1])) * 1.15, x1 = tu, x0 = tu - RANGO * 36e5;
      const st = (RANGO <= 24 ? 6 : 24) * 36e5, xt = [];
      for (let t = Math.ceil((x0 - 5 * 36e5) / st) * st + 5 * 36e5; t <= x1; t += st) { const k = new Date(t - 5 * 36e5).toISOString(); xt.push([t, RANGO <= 24 ? k.slice(11, 13) + "h" : fechaCorta(k.slice(0, 10)).slice(0, 6)]); }
      grafico("g-dist-" + i, { h: 90, x0, x1, y0: 0, y1: top, yt: [], xt, series: [{ d: s, c: "var(--g-real)", w: 2 }] });
    });
  }

  /* ---------- carga y dibujo ---------- */
  const DIBUJA = { dem, hidro, term, otras, rios };
  function dibujar(tab) {
    if (!DIBUJA[tab]) return;
    ultimo = tab;
    if (!G) { cargar(); return; }
    try { DIBUJA[tab](); } catch (e) { console.error("generacion.js", tab, e); }
    activarRango();
  }
  const espera = [];
  function cargar() {
    if (cargando) return; cargando = true;
    fetch(CFG.url + (CFG.url.includes("?") ? "&" : "?") + "t=" + Date.now(), { cache: "no-store" })
      .then(r => r.ok ? r.json() : null).then(j => { if (j) { G = j; if (ultimo) dibujar(ultimo); espera.splice(0).forEach(f => f()); } })
      .catch(() => { }).finally(() => { cargando = false; });
  }
  // Último dato real de Cenace para comparar con lo simulado: Coca Codo (último bloque horario) e importación de Colombia
  function real(cb) {
    const fin = () => { try {
      const dias = Object.keys(G.plantas || {}).sort(), d = dias[dias.length - 1];
      const b = d ? bloques(d).slice(-1)[0] : null;
      const P = PUNTOS().filter(p => p.imp != null), p = P[P.length - 1];
      const hh = h => String(Math.floor(h)).padStart(2, "0") + ":" + (h % 1 ? "30" : "00");
      cb({ ccs: b ? { mw: Math.round(b.mw["Coca Codo"]), txt: hh(b.h0) + "–" + hh(b.h1), dia: d } : null,
           col: p ? { mw: Math.round(p.imp), txt: p.k.slice(11, 16) } : null });
    } catch (e) { } };
    if (G) fin(); else { espera.push(fin); cargar(); }
  }
  if (montar()) {
    window.GEN = { dibujar, real };
    let rz; window.addEventListener("resize", () => { clearTimeout(rz); rz = setTimeout(() => { if (ultimo && $("tab-" + ultimo) && !$("tab-" + ultimo).classList.contains("fuera")) dibujar(ultimo); }, 150); });
  }
})();
