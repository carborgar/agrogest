// AgroGest · widget para iPhone (Scriptable)
// icon-color: deep-green; icon-glyph: leaf;
//
// Instalación:
//   1. Copia este script en Scriptable (app gratuita) como un script nuevo.
//   2. Ejecútalo una vez dentro de Scriptable y pega el token que genera AgroGest
//      (Cuenta → Widget del iPhone). Se guarda en el llavero del iPhone.
//   3. Añade un widget de Scriptable a la pantalla de inicio o de bloqueo, elige este script y,
//      en «Parameter», el modo: tratamientos (por defecto), productos, tiempo o resumen.
//
// Tamaños: pequeño, mediano y grande; en la pantalla de bloqueo, circular, rectangular y en línea.
// iOS decide cuándo se refresca (normalmente cada 15-30 min). Si no hay conexión se enseña lo
// último que se recibió, con la hora.

const BASE_URL = "__AGROGEST_URL__";
const KEY_TOKEN = "agrogest_widget_token";
const KEY_URL = "agrogest_widget_url";
const REFRESH_MIN = 15;

const C = {
  bg: new Color("#0F2419"),
  card: new Color("#163626"),
  text: new Color("#E1F5EE"),
  muted: new Color("#9FE1CB"),
  dim: new Color("#5DCAA5"),
  red: new Color("#F09595"),
  redStrong: new Color("#F7C1C1"),
  amber: new Color("#FAC775"),
  green: new Color("#5DCAA5"),
};

const MODES = {
  tratamientos: { title: "Tratamientos", sections: ["treatments"] },
  productos: { title: "Productos", sections: ["products"] },
  tiempo: { title: "Tiempo", sections: ["weather"] },
  resumen: { title: "Resumen", sections: ["treatments", "products", "weather"] },
};
const ALIASES = { t: "tratamientos", tratamiento: "tratamientos", p: "productos", producto: "productos",
                  w: "tiempo", clima: "tiempo", meteo: "tiempo", r: "resumen", todo: "resumen" };

const SKY = {
  "fa-sun": "sun.max", "fa-cloud-sun": "cloud.sun", "fa-cloud": "cloud", "fa-cloud-drizzle": "cloud.drizzle",
  "fa-cloud-rain": "cloud.rain", "fa-cloud-showers-heavy": "cloud.heavyrain", "fa-snowflake": "snowflake",
  "fa-bolt": "cloud.bolt.rain", "fa-smog": "cloud.fog", "fa-cloud-sun-rain": "cloud.sun.rain",
};
const LEVEL_COLOR = { ok: C.green, warn: C.amber, bad: C.red };
const DAY_NAMES = ["Dom", "Lun", "Mar", "Mié", "Jue", "Vie", "Sáb"];

// ── Utilidades ────────────────────────────────────────────────────────
const pad = (n) => String(n).padStart(2, "0");
const hh = (h) => `${pad(h)}:00`;
const nf = (v) => v == null ? "—" : Number(v).toLocaleString("es-ES", { maximumFractionDigits: 2 });

function parseDate(iso) {
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  return new Date(y, m - 1, d);
}

function whenLabel(t) {
  if (t.days < 0) return t.days === -1 ? "Ayer" : `Hace ${-t.days} d`;
  if (t.days === 0) return "Hoy";
  if (t.days === 1) return "Mañana";
  if (t.days < 7) return DAY_NAMES[parseDate(t.date).getDay()];
  const d = parseDate(t.date);
  return `${d.getDate()}/${d.getMonth() + 1}`;
}

const groupColor = (g) => g === "overdue" ? C.red : g === "soon" ? C.amber : C.muted;

function windowsText(day, short) {
  if (!day || day.windows == null) return null;
  if (!day.windows.length) return short ? "Sin horas" : "Sin horas buenas";
  return day.windows.slice(0, 2).map(w => short ? `${w.from}–${w.to} h` : `${hh(w.from)}–${hh(w.to)}`).join(" · ");
}

function timeOf(iso) {
  const d = new Date(iso);
  return isNaN(d) ? "" : `${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

// ── Configuración (llavero) ───────────────────────────────────────────
function baseUrl() {
  if (Keychain.contains(KEY_URL)) return Keychain.get(KEY_URL);
  return BASE_URL.startsWith("http") ? BASE_URL : null;
}

async function askConfig() {
  const a = new Alert();
  a.title = "AgroGest";
  a.message = "Pega el token que has generado en AgroGest (Cuenta → Widget del iPhone).";
  a.addTextField("Dirección de AgroGest", baseUrl() || "https://");
  a.addSecureTextField("Token (agw_…)", "");
  a.addAction("Guardar");
  a.addCancelAction("Cancelar");
  if (await a.presentAlert() === -1) return false;
  const url = a.textFieldValue(0).trim().replace(/\/+$/, "");
  const token = a.textFieldValue(1).trim();
  // https obligatorio (el token no debe ir sin cifrar), salvo una instalación local de pruebas
  const local = /^http:\/\/(localhost|127\.|192\.168\.|10\.)/.test(url);
  if (!(url.startsWith("https://") || local) || !token.startsWith("agw_")) {
    const e = new Alert();
    e.title = "Datos no válidos";
    e.message = "La dirección empieza por https:// y el token por agw_.";
    e.addAction("Vale");
    await e.presentAlert();
    return false;
  }
  Keychain.set(KEY_URL, url);
  Keychain.set(KEY_TOKEN, token);
  return true;
}

// ── Datos (con copia local para cuando no hay conexión) ───────────────
const fm = FileManager.local();
const cachePath = (mode) => fm.joinPath(fm.cacheDirectory(), `agrogest-widget-${mode}.json`);

async function load(mode) {
  const url = baseUrl();
  if (!url || !Keychain.contains(KEY_TOKEN)) return { error: "config" };
  const req = new Request(`${url}/api/widget/?sections=${MODES[mode].sections.join(",")}`);
  req.headers = { Authorization: `Bearer ${Keychain.get(KEY_TOKEN)}`, Accept: "application/json" };
  req.timeoutInterval = 20;
  try {
    const data = await req.loadJSON();
    const status = req.response.statusCode;
    if (status === 401) return { error: "token" };
    if (status !== 200) throw new Error(data.error || `HTTP ${status}`);
    fm.writeString(cachePath(mode), JSON.stringify(data));
    return { data };
  } catch (e) {
    if (fm.fileExists(cachePath(mode))) {
      return { data: JSON.parse(fm.readString(cachePath(mode))), offline: true };
    }
    return { error: "offline", detail: String(e.message || e) };
  }
}

// ── Piezas de dibujo ──────────────────────────────────────────────────
function text(stack, value, size, color, weight) {
  const t = stack.addText(String(value));
  t.font = weight === "bold" ? Font.boldSystemFont(size)
    : weight === "medium" ? Font.mediumSystemFont(size) : Font.systemFont(size);
  t.textColor = color || C.text;
  t.lineLimit = 1;
  t.minimumScaleFactor = 0.75;
  return t;
}

function symbol(stack, name, size, color) {
  const sym = SFSymbol.named(name) || SFSymbol.named("circle");
  sym.applyFont(Font.systemFont(size));
  const img = stack.addImage(sym.image);
  img.imageSize = new Size(size, size);
  img.tintColor = color || C.muted;
  return img;
}

function hstack(parent, spacing) {
  const s = parent.addStack();
  s.layoutHorizontally();
  s.centerAlignContent();
  if (spacing != null) s.spacing = spacing;
  return s;
}

function vstack(parent, spacing) {
  const s = parent.addStack();
  s.layoutVertically();
  if (spacing != null) s.spacing = spacing;
  return s;
}

function header(w, title, res) {
  const h = hstack(w, 4);
  symbol(h, "leaf.fill", 12, C.muted);
  text(h, "AgroGest", 12, C.muted, "medium");
  h.addSpacer();
  if (res.offline) {
    symbol(h, "wifi.slash", 10, C.amber);
    text(h, timeOf(res.data.generated_at), 10, C.amber);
  } else if (title) {
    text(h, title, 10, C.dim);
  }
  w.addSpacer(6);
}

function bigCount(parent, n, label, color, size) {
  const s = vstack(parent, 0);
  text(s, n, size || 28, color, "bold");
  text(s, label, 11, color);
  return s;
}

function treatmentRow(parent, t, detailed) {
  const row = hstack(parent, 6);
  row.url = t.url;
  const pill = hstack(row);
  pill.size = new Size(52, 0);
  text(pill, whenLabel(t), 11, groupColor(t.group), "medium");
  const col = vstack(row, 0);
  text(col, t.name, 13, C.text, "medium");
  const extra = [t.field];
  if (detailed && t.products.length) extra.push(t.products.join(" + "));
  if (t.loads) extra.push(`${t.loads} ${t.loads === 1 ? "cuba" : "cubas"}`);
  text(col, extra.join(" · "), 11, C.dim);
  row.addSpacer();
}

function productRow(parent, p, showTreatments) {
  const row = hstack(parent, 6);
  text(row, p.name, 13, C.text, "medium");
  row.addSpacer();
  if (showTreatments) text(row, `${p.treatments} trat.`, 11, C.dim);
  text(row, `${nf(p.dose)} ${p.unit}`, 13, C.amber, "medium");
}

function weatherDay(parent, day, title, compact) {
  const s = vstack(parent, 2);
  const top = hstack(s, 4);
  symbol(top, SKY[day.icon] || "cloud", 14, C.text);
  text(top, title, 12, C.muted, "medium");
  if (!compact) {
    const t = hstack(s, 6);
    text(t, `${nf(day.max_temp)}° / ${nf(day.min_temp)}°`, 12, C.text);
    text(t, `${nf(day.rain_prob)}%`, 11, C.dim);
    text(t, `${nf(day.wind)} km/h`, 11, C.dim);
  }
  const win = windowsText(day, compact);
  if (win) {
    const box = hstack(s, 4);
    box.backgroundColor = C.card;
    box.cornerRadius = 6;
    box.setPadding(3, 6, 3, 6);
    const good = day.windows && day.windows.length;
    symbol(box, good ? "checkmark.circle" : "xmark.circle", 11, good ? C.green : C.red);
    text(box, win, 12, good ? C.text : C.red, "medium");
  }
  return s;
}

function message(w, icon, title, body) {
  w.addSpacer();
  const h = hstack(w, 6);
  symbol(h, icon, 16, C.amber);
  text(h, title, 14, C.text, "medium");
  if (body) {
    w.addSpacer(4);
    const b = w.addText(body);
    b.font = Font.systemFont(12);
    b.textColor = C.muted;
  }
  w.addSpacer();
}

// ── Pantalla de inicio ────────────────────────────────────────────────
function drawTreatments(w, d, family) {
  const tr = d.treatments, c = tr.counts, items = tr.items;
  w.url = c.overdue ? tr.overdue_url : tr.url;
  if (family === "small") {
    const top = hstack(w, 12);
    if (c.overdue) bigCount(top, c.overdue, "atrasados", C.redStrong);
    bigCount(top, c.soon, "en 7 días", C.amber, c.overdue ? 20 : 28);
    w.addSpacer();
    const next = items.find(t => t.group !== "overdue") || items[0];
    if (next) {
      text(w, next.name, 13, C.text, "medium");
      text(w, `${whenLabel(next)} · ${next.field}`, 11, C.dim);
    } else {
      text(w, "Nada pendiente", 13, C.green, "medium");
    }
    return;
  }
  if (family === "medium") {
    const body = hstack(w, 12);
    const left = vstack(body, 6);
    bigCount(left, c.overdue, "atrasados", c.overdue ? C.redStrong : C.muted, 24);
    bigCount(left, c.soon, "en 7 días", C.amber, 18);
    const right = vstack(body, 6);
    if (!items.length) text(right, "Nada pendiente en 15 días", 13, C.green, "medium");
    items.slice(0, 3).forEach(t => treatmentRow(right, t, false));
    right.addSpacer();
    body.addSpacer();
    return;
  }
  // grande
  const chips = hstack(w, 14);
  bigCount(chips, c.overdue, "atrasados", c.overdue ? C.redStrong : C.muted, 24);
  bigCount(chips, c.soon, "en 7 días", C.amber, 24);
  bigCount(chips, c.later, "en 8–15 días", C.muted, 24);
  chips.addSpacer();
  w.addSpacer(10);
  const list = vstack(w, 8);
  if (!items.length) text(list, "Nada pendiente en 15 días", 14, C.green, "medium");
  items.slice(0, 6).forEach(t => treatmentRow(list, t, true));
  w.addSpacer();
  if (tr.recent.length) {
    const r = hstack(w, 4);
    symbol(r, "checkmark.circle", 11, C.green);
    text(r, `Hecho: ${tr.recent.map(x => `${x.name} (${x.field})`).join(", ")}`, 11, C.dim);
  }
}

function drawProducts(w, d, family) {
  const pr = d.products;
  w.url = pr.url;
  if (!pr.total) {
    message(w, "checkmark.circle", "Sin producto pendiente", "Nada que preparar para los próximos 7 días.");
    return;
  }
  if (family === "small") {
    bigCount(w, pr.total, pr.total === 1 ? "producto" : "productos", C.amber, 26);
    w.addSpacer();
    pr.items.slice(0, 2).forEach(p => {
      text(w, p.name, 12, C.text, "medium");
      text(w, `${nf(p.dose)} ${p.unit}`, 11, C.amber);
    });
    return;
  }
  const sub = hstack(w, 4);
  text(sub, "Para atrasados y próximos 7 días", 11, C.dim);
  w.addSpacer(6);
  const list = vstack(w, family === "large" ? 7 : 4);
  const n = family === "large" ? 10 : 4;
  pr.items.slice(0, n).forEach(p => productRow(list, p, family === "large"));
  w.addSpacer();
  if (pr.total > n) text(w, `y ${pr.total - n} más en Preparar productos`, 11, C.dim);
}

function weatherError(w, wx) {
  if (!wx.available) message(w, "cloud", "Sin previsión", "Dibuja el contorno de alguna parcela para ver el tiempo.");
  else message(w, "exclamationmark.triangle", "Sin previsión", wx.error);
}

function drawWeather(w, d, family) {
  const wx = d.weather;
  w.url = d.home_url;
  if (!wx.available || wx.error || !wx.days.length) return weatherError(w, wx);
  w.url = wx.url;
  const [today, tomorrow] = wx.days;
  if (family === "small") {
    text(w, wx.municipality, 12, C.muted);
    w.addSpacer(4);
    weatherDay(w, today, "Hoy", false);
    w.addSpacer();
    if (tomorrow) {
      const m = hstack(w, 4);
      text(m, "Mañana", 11, C.dim);
      text(m, windowsText(tomorrow, true) || "—", 11, C.text, "medium");
    }
    return;
  }
  const where = hstack(w, 4);
  text(where, wx.municipality + (wx.other_municipalities ? ` y ${wx.other_municipalities} más` : ""), 12, C.muted);
  if (wx.stale) text(where, "· AEMET sin datos nuevos", 11, C.amber);
  w.addSpacer(6);
  const cols = hstack(w, 14);
  weatherDay(cols, today, "Hoy", false);
  if (tomorrow) weatherDay(cols, tomorrow, "Mañana", false);
  cols.addSpacer();
  if (family !== "large") return;
  w.addSpacer(12);
  const hours = vstack(w, 6);
  (today.hours.length ? today.hours : (tomorrow ? tomorrow.hours : [])).forEach(h => {
    const r = hstack(hours, 8);
    text(r, h.hour, 12, C.muted);
    symbol(r, SKY[h.icon] || "cloud", 12, C.text);
    text(r, `${nf(h.temp)}°`, 12, C.text);
    text(r, `${nf(h.rain_prob)}%`, 12, C.dim);
    text(r, `${nf(h.wind)} km/h`, 12, C.dim);
    r.addSpacer();
    symbol(r, "circle.fill", 8, LEVEL_COLOR[h.level] || C.dim);
  });
  w.addSpacer();
  text(w, `Actualizado ${timeOf(wx.updated_at)}`, 10, C.dim);
}

function drawSummary(w, d, family) {
  const c = d.treatments.counts, items = d.treatments.items, wx = d.weather;
  const today = wx && wx.days && wx.days[0];
  w.url = d.home_url;
  if (family === "small") {
    const top = hstack(w, 12);
    bigCount(top, c.overdue, "atrasados", c.overdue ? C.redStrong : C.muted, 26);
    bigCount(top, c.soon, "en 7 días", C.amber, 20);
    w.addSpacer();
    text(w, `${d.products.total} productos`, 12, C.text);
    const win = windowsText(today, true);
    if (win) text(w, `Tratar: ${win}`, 12, today.windows.length ? C.green : C.red, "medium");
    return;
  }
  const body = hstack(w, 12);
  const left = vstack(body, 6);
  bigCount(left, c.overdue, "atrasados", c.overdue ? C.redStrong : C.muted, 24);
  bigCount(left, c.soon, "en 7 días", C.amber, 18);
  const right = vstack(body, 6);
  const next = items.find(t => t.group !== "overdue") || items[0];
  if (next) treatmentRow(right, next, family === "large");
  if (today) weatherDay(right, today, wx.municipality, true);
  right.addSpacer();
  body.addSpacer();
  if (family !== "large") return;
  w.addSpacer(10);
  text(w, "Próximos", 12, C.muted, "medium");
  w.addSpacer(4);
  const list = vstack(w, 6);
  items.filter(t => t !== next).slice(0, 3).forEach(t => treatmentRow(list, t, false));
  w.addSpacer(10);
  text(w, "Producto que vas a necesitar", 12, C.muted, "medium");
  w.addSpacer(4);
  const pl = vstack(w, 4);
  d.products.items.slice(0, 3).forEach(p => productRow(pl, p, false));
  if (!d.products.total) text(pl, "Nada que preparar", 12, C.green);
  w.addSpacer();
}

// ── Pantalla de bloqueo ───────────────────────────────────────────────
function lockLines(mode, d) {
  if (mode === "productos") {
    const p = d.products;
    return { n: p.total, unit: "prod.",
             line: `${p.total} productos para 7 días`,
             rows: p.items.slice(0, 2).map(x => `${x.name}: ${nf(x.dose)} ${x.unit}`) };
  }
  if (mode === "tiempo") {
    const wx = d.weather, day = wx.days && wx.days[0];
    const win = windowsText(day, true) || "Sin previsión";
    return { n: day ? `${nf(day.max_temp)}°` : "—", unit: "",
             line: `Tratar hoy: ${win}`,
             rows: [`Hoy: ${win}`, wx.days && wx.days[1] ? `Mañana: ${windowsText(wx.days[1], true) || "—"}` : ""] };
  }
  const c = d.treatments.counts, next = d.treatments.items[0];
  const rows = [`${c.overdue} atrasados · ${c.soon} en 7 días`];
  if (next) rows.push(`${whenLabel(next)}: ${next.name}`);
  if (mode === "resumen" && d.weather && d.weather.days && d.weather.days[0]) {
    rows.push(`Tratar: ${windowsText(d.weather.days[0], true) || "—"}`);
  }
  return { n: c.overdue || c.soon, unit: c.overdue ? "atras." : "7 días", line: rows[0], rows };
}

function drawLock(w, mode, d, family) {
  const l = lockLines(mode, d);
  if (family === "accessoryInline") {
    text(w, `AgroGest · ${l.line}`, 12, Color.white());
    return;
  }
  if (family === "accessoryCircular") {
    w.addAccessoryWidgetBackground = true;
    const s = vstack(w, 0);
    s.centerAlignContent();
    text(s, l.n, 18, Color.white(), "bold").centerAlignText();
    if (l.unit) text(s, l.unit, 9, Color.white()).centerAlignText();
    return;
  }
  const h = hstack(w, 3);
  symbol(h, "leaf.fill", 11, Color.white());
  text(h, "AgroGest", 12, Color.white(), "bold");
  l.rows.filter(Boolean).slice(0, 2).forEach(r => text(w, r, 12, Color.white()));
}

// ── Montaje ───────────────────────────────────────────────────────────
function parseMode(param) {
  const p = String(param || "").trim().toLowerCase();
  if (MODES[p]) return p;
  return ALIASES[p] || "tratamientos";
}

async function build(mode, family) {
  if (family === "extraLarge") family = "large";   // widget extragrande del iPad: como el grande
  const w = new ListWidget();
  const lock = family.startsWith("accessory");
  if (!lock) {
    w.backgroundColor = C.bg;
    w.setPadding(14, 14, 12, 14);
  }
  w.refreshAfterDate = new Date(Date.now() + REFRESH_MIN * 60 * 1000);
  const res = await load(mode);
  if (res.error) {
    const msgs = {
      config: ["Falta configurar", "Abre el script en Scriptable y pega el token."],
      token: ["Token no válido", "Genera otro en AgroGest y vuelve a abrir el script."],
      offline: ["Sin conexión", "No se ha podido cargar AgroGest."],
    };
    const [title, body] = msgs[res.error];
    if (lock) text(w, `AgroGest · ${title}`, 12);
    else { header(w, null, res); message(w, "exclamationmark.triangle", title, family === "small" ? null : body); }
    return w;
  }
  if (lock) {
    drawLock(w, mode, res.data, family);
    return w;
  }
  header(w, family === "small" ? null : MODES[mode].title, res);
  const draw = { tratamientos: drawTreatments, productos: drawProducts, tiempo: drawWeather, resumen: drawSummary }[mode];
  draw(w, res.data, family);
  return w;
}

async function main() {
  if (config.runsInWidget) {
    Script.setWidget(await build(parseMode(args.widgetParameter), config.widgetFamily || "medium"));
    Script.complete();
    return;
  }
  // Dentro de la app: configurar y ver una vista previa de cada modo y tamaño
  if (!Keychain.contains(KEY_TOKEN) && !(await askConfig())) {
    Script.complete();
    return;
  }
  while (true) {
    const menu = new Alert();
    menu.title = "AgroGest";
    menu.message = "Vista previa del widget o cambiar el token.";
    const options = [];
    for (const m of Object.keys(MODES)) {
      for (const [fam, label] of [["small", "pequeño"], ["medium", "mediano"], ["large", "grande"]]) {
        options.push([m, fam]);
        menu.addAction(`${MODES[m].title} · ${label}`);
      }
    }
    menu.addAction("Cambiar dirección o token");
    menu.addCancelAction("Salir");
    const i = await menu.presentSheet();
    if (i === -1) break;
    if (i === options.length) { await askConfig(); continue; }
    const [m, fam] = options[i];
    const w = await build(m, fam);
    if (fam === "small") await w.presentSmall();
    else if (fam === "medium") await w.presentMedium();
    else await w.presentLarge();
  }
  Script.complete();
}

await main();
