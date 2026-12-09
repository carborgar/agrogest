// Previsión del tiempo: carga y utilidades comunes a Inicio y El Tiempo.
// Los umbrales viven en el servidor (weather/treatment_rules.py): cada día y cada hora traen
// ya su `level` ('ok' | 'warn' | 'bad') y su `wind_level` (0-3). Aquí no se repiten.
window.AgroWeather = (function () {
    const pad = (n) => String(n).padStart(2, '0');

    // Fecha local YYYY-MM-DD (toISOString usa UTC: entre las 00:00 y las 02:00 daría el día anterior)
    function localDate(d = new Date()) {
        return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
    }

    function hourOf(h) {
        return Number.parseInt(h.hour, 10);
    }

    // Horas que aún sirven: las de hoy a partir de la actual; las de otros días, todas
    function upcomingHours(day, now = new Date()) {
        const hours = day.hours || [];
        if (day.date !== localDate(now)) return hours;
        return hours.filter(h => hourOf(h) >= now.getHours());
    }

    // Tramos de horas seguidas aptas para tratar: [{from: 15, to: 19}] = de 15:00 a 19:00
    function okWindows(hours) {
        const windows = [];
        let current = null;
        hours.forEach(h => {
            const hr = hourOf(h);
            if (h.level === 'ok' && current && hr === current.to) {
                current.to = hr + 1;
            } else if (h.level === 'ok') {
                current = { from: hr, to: hr + 1 };
                windows.push(current);
            } else {
                current = null;
            }
        });
        return windows;
    }

    // GET al resumen por municipio. Si falla, lanza {status, msg} para que cada pantalla lo explique.
    async function load(url) {
        const res = await fetch(url, { headers: { 'Accept': 'application/json' } });
        const data = await res.json().catch(() => ({}));   // respuesta sin JSON: sin mensaje
        if (!res.ok) throw { status: res.status, msg: data.error };
        return data;
    }

    // De cuándo es la previsión: «Actualizado a las 10:42» (hoy) o «Actualizado el 28 oct, 18:05».
    // Si AEMET ha fallado, el servidor manda la última buena con `stale: true` y se avisa.
    // Meses fijos: toLocaleString da «sep», «sept» u «oct.» según el navegador
    const MONTHS = ['ene', 'feb', 'mar', 'abr', 'may', 'jun', 'jul', 'ago', 'sept', 'oct', 'nov', 'dic'];

    function updatedNote(muni, now = new Date()) {
        const d = new Date(muni.updated_at || Number.NaN);
        if (Number.isNaN(d.getTime())) return '';
        const time = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
        const when = localDate(d) === localDate(now)
            ? `a las ${time}`
            : `el ${d.getDate()} ${MONTHS[d.getMonth()]}, ${time}`;
        return muni.stale ? `Sin datos nuevos de AEMET · actualizado ${when}` : `Actualizado ${when}`;
    }

    // Horas buenas que quedan hoy en el municipio de una parcela: {muni, windows}, o null si esa
    // parcela no tiene previsión por horas de hoy (sin contorno, fallo de AEMET o horas sin datos
    // de lluvia y viento): sin datos no se puede decir que no queden horas buenas.
    function todayForField(munis, fieldId, now = new Date()) {
        const muni = (munis || []).find(m => (m.fields || []).some(f => f.id === Number(fieldId)));
        const today = muni && (muni.daily || []).find(d => d.date === localDate(now));
        const hours = today ? upcomingHours(today, now) : [];
        return hours.some(h => h.level) ? { muni, windows: okWindows(hours) } : null;
    }

    // Rellena cada [data-wx-field] de `root` con las horas buenas de hoy de su parcela.
    // Sin previsión, el elemento sigue oculto (no se afirma nada que no se sabe).
    const hh = (h) => pad(h) + ':00';
    const esc = (v) => String(v ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));

    function fillTodayLines(root, munis, now = new Date()) {
        root.querySelectorAll('[data-wx-field]').forEach(el => {
            const r = todayForField(munis, el.dataset.wxField, now);
            if (!r) return;
            const where = el.dataset.wxShort ? '' : ` en ${esc(r.muni.name)}`;
            el.innerHTML = r.windows.length
                ? `<i aria-hidden="true" class="fa fa-cloud-sun"></i><span>Hoy se puede tratar${where} <b>${r.windows.map(w => hh(w.from) + '–' + hh(w.to)).join(' · ')}</b></span>`
                : `<i aria-hidden="true" class="fa fa-wind"></i><span>Hoy no quedan horas buenas para tratar${where}</span>`;
            el.classList.toggle('is-bad', !r.windows.length);
            el.hidden = false;
        });
    }

    return { localDate, hourOf, upcomingHours, okWindows, load, updatedNote, todayForField, fillTodayLines, esc, hh };
})();
