/* DataLab Ec · botón ⬇ para descargar cada gráfico o sección como imagen PNG, y botón compartir (enlace a la página).
   Uso: <script src="descargar.js" data-sel=".panel"></script>  (data-sel = qué cajas llevan botón; data-excluir = cuáles no). */
(function () {
  var S = document.currentScript || {};
  var SEL = (S.dataset && S.dataset.sel) || ".panel";
  var EXCLUIR = (S.dataset && S.dataset.excluir) || "";
  var MES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"];
  var CREDITO = "Ing. Luis Campozano, MBA e Ing. Alfredo Campozano";
  var h2c = null;

  var css = document.createElement("style");
  css.textContent =
    ".dl-btn{position:absolute;top:8px;right:8px;z-index:5;width:28px;height:28px;border-radius:8px;border:1px solid rgba(125,211,252,.35);" +
    "background:rgba(7,26,34,.75);color:#7dd3fc;font:700 15px/1 Inter,system-ui,sans-serif;cursor:pointer;display:grid;place-items:center;opacity:.55;transition:opacity .2s,background .2s;padding:0}" +
    ".dl-btn:hover,.dl-btn:focus-visible{opacity:1;background:rgba(56,189,248,.18)}" +
    ".dl-btn[aria-busy=true]{opacity:1;cursor:progress}" +
    ".dl-con{position:relative}" +
    ".dl-btn.en-titulo{position:static;display:inline-grid;vertical-align:middle;margin-left:8px;width:26px;height:26px;font-size:13px;opacity:.6}" +
    ".dl-btn.dl-sh{right:42px}.dl-btn.dl-sh.en-titulo{margin-left:6px}.dl-btn svg{width:14px;height:14px;display:block}" +
    ".dl-menu{position:absolute;top:40px;right:8px;z-index:6;display:grid;gap:2px;padding:4px;border-radius:10px;border:1px solid rgba(125,211,252,.35);background:rgba(7,26,34,.97);box-shadow:0 6px 18px rgba(0,0,0,.35)}" +
    ".dl-menu button{display:flex;align-items:center;gap:8px;border:0;background:transparent;color:#e6f6fb;font:600 13px Inter,system-ui,sans-serif;padding:8px 10px;border-radius:7px;cursor:pointer;white-space:nowrap;min-height:36px}" +
    ".dl-menu button:hover,.dl-menu button:focus-visible{background:rgba(56,189,248,.18)}.dl-menu svg{width:14px;height:14px}" +
    ".dl-toast{user-select:all;-webkit-user-select:all;position:fixed;left:50%;bottom:24px;transform:translateX(-50%);z-index:9999;background:rgba(7,26,34,.95);color:#e6f6fb;" +
    "border:1px solid rgba(125,211,252,.35);border-radius:10px;padding:10px 16px;font:600 14px Inter,system-ui,sans-serif;max-width:90vw;text-align:center}";
  document.head.appendChild(css);

  function cargar() {
    if (window.html2canvas) return Promise.resolve(window.html2canvas);
    if (h2c) return h2c;
    h2c = new Promise(function (ok, mal) {
      var s = document.createElement("script");
      s.src = "https://cdnjs.cloudflare.com/ajax/libs/html2canvas/1.4.1/html2canvas.min.js";
      s.onload = function () { ok(window.html2canvas); };
      s.onerror = mal;
      document.head.appendChild(s);
    });
    return h2c;
  }

  var TIT = "h1,h2,h3,h4,.g-h3,.titulo,[class~=uppercase]";
  function cabeza(el) {
    var l = el.querySelectorAll(TIT);
    for (var i = 0; i < l.length; i++) {
      var n = l[i], t = (n.textContent || "").trim();
      if (n.closest("button,a,select,label") || !t || t.length > 90) continue;
      return n;
    }
    return null;
  }
  function titulo(el) {
    var t = cabeza(el);
    return ((t && t.textContent) || "datalab-ec").replace("⬇", "").replace("…", "").replace("⋯", "").trim().replace(/\s+/g, " ");
  }

  function nombre(el) {
    var d = new Date(), p = function (n) { return String(n).padStart(2, "0"); };
    var slug = titulo(el).toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "").replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 40);
    return "datalab-ec-" + (slug || "grafico") + "-" + d.getFullYear() + p(d.getMonth() + 1) + p(d.getDate()) + "-" + p(d.getHours()) + p(d.getMinutes()) + ".png";
  }

  function fondo(el) {
    var c = getComputedStyle(document.body).backgroundColor;
    return c && c !== "rgba(0, 0, 0, 0)" ? c : "#071a22";
  }

  function bajar(el, btn) {
    if (!btn.dataset.orig) btn.dataset.orig = btn.textContent; var orig = btn.dataset.orig; btn.setAttribute("aria-busy", "true"); btn.textContent = "…";
    cargar().then(function (html2canvas) {
      return html2canvas(el, {
        backgroundColor: fondo(el), scale: Math.min(2, Math.max(1.5, window.devicePixelRatio || 1)), useCORS: true, logging: false,
        ignoreElements: function (n) { return n.classList && (n.classList.contains("dl-btn") || n.classList.contains("dl-menu")); },
        onclone: function (doc, copia) {
          copia.style.height = "auto"; copia.style.minHeight = "0"; copia.style.alignSelf = "start";
          // controles que no sirven en una imagen (deslizadores, play)
          copia.querySelectorAll('input[type=range],.play,[data-dl-ocultar]').forEach(function (n) { n.style.visibility = "hidden"; });
          // tablas con barra de desplazamiento: se muestran completas en la imagen
          copia.querySelectorAll("*").forEach(function (n) {
            var st = doc.defaultView.getComputedStyle(n);
            if ((st.overflowY === "auto" || st.overflowY === "scroll") && n.scrollHeight > n.clientHeight + 4) { n.style.maxHeight = "none"; n.style.overflow = "visible"; }
          });
        }
      });
    }).then(function (cv) {
      var k = cv.width / el.offsetWidth, pad = Math.round(16 * k), d = new Date();
      var fecha = "  ·  " + d.getDate() + " " + MES[d.getMonth()] + " " + d.getFullYear() + ", " + String(d.getHours()).padStart(2, "0") + ":" + String(d.getMinutes()).padStart(2, "0");
      var F1 = "700 " + Math.round(15 * k) + "px Inter, system-ui, sans-serif", F2 = Math.round(12 * k) + "px Inter, system-ui, sans-serif";
      var m = document.createElement("canvas").getContext("2d");
      m.font = F1; var w1 = m.measureText("@DataLabEc").width; m.font = F2; var w2 = m.measureText(fecha).width, w3 = m.measureText(CREDITO).width;
      var dos = w1 + w2 + w3 + 24 * k > cv.width;          // pantalla angosta: créditos en una segunda línea
      var pie = Math.round((dos ? 66 : 46) * k);
      var out = document.createElement("canvas");
      out.width = cv.width + 2 * pad; out.height = cv.height + pie + 2 * pad;
      var x = out.getContext("2d");
      x.fillStyle = fondo(el); x.fillRect(0, 0, out.width, out.height);
      x.drawImage(cv, pad, pad);
      var y = pad + cv.height + Math.round(28 * k);
      x.textBaseline = "middle"; x.textAlign = "left";
      x.font = F1; x.fillStyle = "#7dd3fc"; x.fillText("@DataLabEc", pad, y);
      x.font = F2; x.fillStyle = "#8fb3ba"; x.fillText(fecha, pad + w1, y);
      if (dos) x.fillText(CREDITO, pad, y + Math.round(22 * k));
      else { x.textAlign = "right"; x.fillText(CREDITO, out.width - pad, y); }
      out.toBlob(function (b) {
        var a = document.createElement("a");
        a.href = URL.createObjectURL(b); a.download = nombre(el);
        document.body.appendChild(a); a.click(); a.remove();
        setTimeout(function () { URL.revokeObjectURL(a.href); }, 4000);
      }, "image/png");
    }).catch(function (e) {
      console.warn("descarga", e); alert("No se pudo crear la imagen. Intenta de nuevo cuando termine de cargar.");
    }).then(function () { btn.removeAttribute("aria-busy"); btn.textContent = orig === "…" ? "⬇" : orig; });
  }


  // ── Compartir: enlace a la página (y a la pestaña abierta), nunca al alojamiento técnico ──
  var ICONO_SH = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="18" cy="5" r="3"/><circle cx="6" cy="12" r="3"/><circle cx="18" cy="19" r="3"/><path d="M8.6 13.5l6.8 4M15.4 6.5l-6.8 4"/></svg>';
  function enlace() {
    var h = location.hostname;
    if (h === "datalabecuador.com" || /\.datalabecuador\.com$/.test(h)) return location.origin + location.pathname + location.hash;
    return "https://datalabecuador.com/";
  }
  function aviso(t) {
    var v = document.querySelector(".dl-toast"); if (v) v.remove();
    var d = document.createElement("div"); d.className = "dl-toast"; d.setAttribute("role", "status");
    document.body.appendChild(d); setTimeout(function () { d.textContent = t; }, 30);
    setTimeout(function () { d.remove(); }, t.indexOf("http") === 0 ? 8000 : 2600);
  }
  function copiar(u) {
    function viejo() {
      var ta = document.createElement("textarea"); ta.value = u; ta.setAttribute("readonly", ""); ta.style.position = "fixed"; ta.style.opacity = "0";
      document.body.appendChild(ta); ta.select(); var ok = false; try { ok = document.execCommand("copy"); } catch (e) {} ta.remove();
      aviso(ok ? "Enlace copiado" : u);
    }
    if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(u).then(function () { aviso("Enlace copiado"); }, viejo);
    else viejo();
  }
  function compartir(el) {
    var u = enlace(), t = titulo(el) + " · DataLab Ec";
    if (navigator.share) {
      navigator.share({ title: t, url: u }).catch(function (e) { if (!e || e.name !== "AbortError") copiar(u); });
    } else copiar(u);
  }

  function menu(el) {
    var m = document.createElement("button");
    m.type = "button"; m.className = "dl-btn"; m.textContent = "⋯"; m.title = "Descargar o compartir";
    m.setAttribute("aria-label", "Descargar o compartir «" + titulo(el) + "»"); m.setAttribute("aria-expanded", "false"); m.setAttribute("aria-haspopup", "true");
    var caja = null;
    function cerrar(foco) { if (caja) { caja.remove(); caja = null; m.setAttribute("aria-expanded", "false"); document.removeEventListener("click", fuera, true); if (foco) m.focus(); } }
    function fuera(ev) { if (caja && !caja.contains(ev.target) && ev.target !== m) cerrar(); }
    m.addEventListener("click", function (ev) {
      ev.preventDefault(); ev.stopPropagation();
      if (caja) { cerrar(); return; }
      caja = document.createElement("div"); caja.className = "dl-menu";
      caja.addEventListener("keydown", function (e) { if (e.key === "Escape") { e.stopPropagation(); cerrar(true); } });
      var d = document.createElement("button"); d.type = "button"; d.textContent = "⬇  Descargar imagen";
      d.addEventListener("click", function (e) { e.preventDefault(); e.stopPropagation(); cerrar(true); bajar(el, m); });
      var c = document.createElement("button"); c.type = "button"; c.innerHTML = ICONO_SH + "<span>Compartir</span>";
      c.addEventListener("click", function (e) { e.preventDefault(); e.stopPropagation(); cerrar(true); compartir(el); });
      caja.appendChild(d); caja.appendChild(c); el.appendChild(caja);
      m.setAttribute("aria-expanded", "true"); d.focus();
      setTimeout(function () { document.addEventListener("click", fuera, true); }, 0);
    });
    m.addEventListener("keydown", function (e) { if (e.key === "Escape") cerrar(true); });
    return m;
  }

  function poner() {
    document.querySelectorAll(SEL).forEach(function (el) {
      if (el.querySelector(".dl-btn") || (EXCLUIR && el.matches(EXCLUIR))) return;
      if (el.querySelector(SEL)) return;                 // solo la caja más interna
      if (el.offsetParent === null && !el.closest("[hidden]")) return;
      el.dataset.dl = "1";
      if (getComputedStyle(el).position === "static") el.classList.add("dl-con");
      var b = document.createElement("button");
      b.type = "button"; b.className = "dl-btn"; b.textContent = "⬇";
      b.title = "Descargar como imagen"; b.setAttribute("aria-label", "Descargar «" + titulo(el) + "» como imagen");
      b.addEventListener("click", function (ev) { ev.preventDefault(); ev.stopPropagation(); bajar(el, b); });
      var c = document.createElement("button");
      c.type = "button"; c.className = "dl-btn dl-sh"; c.innerHTML = ICONO_SH;
      c.title = "Compartir enlace"; c.setAttribute("aria-label", "Compartir «" + titulo(el) + "»");
      c.addEventListener("click", function (ev) { ev.preventDefault(); ev.stopPropagation(); compartir(el); });
      var h = cabeza(el);
      // Cajas angostas sin título (p. ej. tarjetas por empresa, ~130–200 px): solo ⬇, como antes del 9 dic, para no tapar el nombre.
      var angosta = !h && el.offsetWidth > 0 && el.offsetWidth < 240;
      if (h) { b.classList.add("en-titulo"); c.classList.add("en-titulo"); h.appendChild(b); h.appendChild(c); }
      else if (angosta) { el.appendChild(menu(el)); }   // tarjetas angostas: un solo botón "⋯" con Descargar y Compartir (Luis 10 dic)
      else { el.appendChild(b); el.appendChild(c); }
    });
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", poner); else poner();
  // También al mostrar u ocultar secciones (p. ej. pasar de Simple a Detallado, cambiar de pestaña): cambian class/hidden/style, no los nodos.
  // Agrupa los cambios sin reiniciar la espera (las animaciones cambian style a cada rato y no deben frenar a poner()).
  function pronto(ms) { if (poner.t) return; poner.t = setTimeout(function () { poner.t = 0; poner(); }, ms); }
  new MutationObserver(function () { pronto(300); })
    .observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ["class", "hidden", "style"] });
  document.addEventListener("click", function () { pronto(400); }, true);
  window.DataLabDescargar = { poner: poner };
})();
