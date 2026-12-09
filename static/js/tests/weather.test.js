// Ejecutar con: npm run test:js
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const SCRIPT = fs.readFileSync(path.join(__dirname, '..', 'weather.js'), 'utf8');
const ctx = { window: {} };
vm.runInNewContext(SCRIPT, ctx);
const { updatedNote } = ctx.window.AgroWeather;

const NOW = new Date(2026, 9, 29, 12, 0);   // 29 oct 2026, 12:00 (hora local)
const at = (day, h, m) => new Date(2026, 9, day, h, m).toISOString();

test('hoy: solo la hora', () => {
    assert.equal(updatedNote({ updated_at: at(29, 9, 5) }, NOW), 'Actualizado a las 09:05');
});

test('otro día: día, mes y hora', () => {
    assert.equal(updatedNote({ updated_at: at(28, 18, 5) }, NOW), 'Actualizado el 28 oct, 18:05');
});

test('si AEMET falla se avisa', () => {
    assert.equal(updatedNote({ updated_at: at(29, 9, 5), stale: true }, NOW),
        'Sin datos nuevos de AEMET · actualizado a las 09:05');
});

test('sin fecha no se pinta nada', () => {
    assert.equal(updatedNote({}, NOW), '');
});

test('meses fijos, sin depender del navegador', () => {
    assert.equal(updatedNote({ updated_at: new Date(2026, 8, 3, 7, 0).toISOString() }, NOW), 'Actualizado el 3 sept, 07:00');
});

test('fecha no válida: no se pinta nada', () => {
    assert.equal(updatedNote({ updated_at: 'basura' }, NOW), '');
});

test('fecha del servidor (UTC con microsegundos) en hora de España', () => {
    if (Intl.DateTimeFormat().resolvedOptions().timeZone !== 'Europe/Madrid') return;   // solo con TZ=Europe/Madrid
    assert.equal(updatedNote({ updated_at: '2026-10-29T08:05:00.123456+00:00' }, NOW), 'Actualizado a las 09:05');
});

// ── Horas buenas de hoy por parcela ──
const MUNIS = [
    { name: 'Alcalá', fields: [{ id: 1, name: 'A' }], daily: [{ date: '2026-10-29', hours: [
        { hour: '11', level: 'ok' }, { hour: '12', level: 'ok' }, { hour: '13', level: 'ok' },
        { hour: '14', level: 'bad' }, { hour: '17', level: 'ok' }] }] },
    { name: 'Brenes', fields: [{ id: 2, name: 'B' }], daily: [{ date: '2026-10-29', hours: [{ hour: '15', level: 'bad' }] }] },
];

test('todayForField: solo el municipio de la parcela y desde la hora actual', () => {
    const r = ctx.window.AgroWeather.todayForField(MUNIS, '1', NOW);
    assert.equal(r.muni.name, 'Alcalá');
    assert.deepEqual(JSON.parse(JSON.stringify(r.windows)), [{ from: 12, to: 14 }, { from: 17, to: 18 }]);
});

test('todayForField: parcela sin previsión → null', () => {
    assert.equal(ctx.window.AgroWeather.todayForField(MUNIS, 9, NOW), null);
    assert.equal(ctx.window.AgroWeather.todayForField([], 1, NOW), null);
});

test('todayForField: sin horas o sin datos de AEMET → null (no se afirma que no queden horas buenas)', () => {
    const munis = [
        { name: 'A', fields: [{ id: 1 }], daily: [{ date: '2026-10-29', hours: [] }] },
        { name: 'B', fields: [{ id: 2 }], daily: [{ date: '2026-10-29', hours: [{ hour: '15', level: null }] }] },
    ];
    assert.equal(ctx.window.AgroWeather.todayForField(munis, 1, NOW), null);
    assert.equal(ctx.window.AgroWeather.todayForField(munis, 2, NOW), null);
});

test('todayForField: sin horas buenas → ventanas vacías', () => {
    assert.equal(ctx.window.AgroWeather.todayForField(MUNIS, 2, NOW).windows.length, 0);
});

test('fillTodayLines: rellena cada línea con su parcela y deja oculta la que no tiene previsión', () => {
    const { JSDOM } = require('jsdom');
    const { document } = new JSDOM(`<p data-wx-field="1" hidden></p><p data-wx-field="2" data-wx-short="1" hidden></p>
        <p data-wx-field="9" hidden></p>`).window;
    const munis = JSON.parse(JSON.stringify(MUNIS));
    munis[0].name = '<b>Alcalá</b>';
    ctx.window.AgroWeather.fillTodayLines(document, munis, NOW);
    const [a, b, c] = document.querySelectorAll('p');

    assert.equal(a.hidden, false);
    assert.match(a.textContent, /Hoy se puede tratar en <b>Alcalá<\/b> 12:00–14:00 · 17:00–18:00/);
    assert.equal(b.textContent, 'Hoy no quedan horas buenas para tratar');
    assert.ok(b.classList.contains('is-bad'));
    assert.equal(c.hidden, true);
});
