/**
 * AgDialog — diálogos y avisos propios con <dialog> nativo (sustituye a SweetAlert2).
 *
 * Misma forma de uso que tenía la app con SweetAlert2, para no cambiar comportamiento:
 *   AgDialog.fire({title, text, html, icon, input:'text', inputLabel, inputAttributes,
 *                  showCancelButton, confirmButtonText, cancelButtonText, preConfirm, didOpen,
 *                  allowOutsideClick, allowEscapeKey, showConfirmButton})        → Promise<{isConfirmed, isDismissed, value}>
 *   AgDialog.fire({toast:true, icon, title, timer, showConfirmButton, confirmButtonText}) → aviso abajo (con «Deshacer», p. ej.)
 *   AgDialog.showValidationMessage(msg) · showLoading() · isLoading() · isVisible() · close()
 * Y los atajos de siempre: showNotification, showConfirm, showLoading.
 */
(function () {
    'use strict';
    const ICONS = {
        success: ['fa-circle-check', 'ok'], error: ['fa-circle-xmark', 'bad'], warning: ['fa-triangle-exclamation', 'warn'],
        info: ['fa-circle-info', 'info'], question: ['fa-circle-question', 'info'],
    };
    let current = null;   // {dlg, resolve, opts, loading}
    let toastEl = null;
    let seq = 0;          // ids únicos: el diálogo que se cierra sigue en el DOM durante la animación

    const el = (tag, cls, html) => { const n = document.createElement(tag); if (cls) n.className = cls; if (html != null) n.innerHTML = html; return n; };
    const esc = (s) => String(s).replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));

    function finish(result) {
        if (!current) return;
        const {dlg, resolve} = current;
        current = null;
        dlg.classList.add('is-closing');
        const done = () => { dlg.close(); dlg.remove(); };
        if (matchMedia('(prefers-reduced-motion: reduce)').matches) done(); else setTimeout(done, 160);
        resolve(result);
    }

    function toast(opts) {
        if (toastEl) toastEl._end(false);   // el aviso sustituido también resuelve su promesa
        return new Promise(resolve => {
            const [icon, tone] = ICONS[opts.icon] || ICONS.info;
            const t = el('div', `ag-toast ag-toast--${tone}`);
            t.setAttribute('role', opts.icon === 'error' ? 'alert' : 'status');
            t.innerHTML = `<i aria-hidden="true" class="fa ${icon}"></i><span></span>`;
            const end = (isConfirmed) => { clearTimeout(t._timer); t.classList.add('is-closing'); setTimeout(() => t.remove(), 160); if (toastEl === t) toastEl = null; resolve({isConfirmed, isDismissed: !isConfirmed}); };
            t._end = end;
            if (opts.showConfirmButton) {
                const b = el('button', 'ag-toast-btn', esc(opts.confirmButtonText || 'Aceptar'));
                b.type = 'button';
                b.addEventListener('click', () => end(true));
                t.appendChild(b);
            }
            document.body.appendChild(t);
            toastEl = t;
            // El texto se pone después de insertar la región viva para que los lectores de pantalla lo anuncien
            setTimeout(() => { t.querySelector('span').textContent = opts.title || ''; }, 50);
            if (opts.timer) t._timer = setTimeout(() => end(false), opts.timer);
        });
    }

    function fire(opts = {}) {
        if (opts.toast) return toast(opts);
        if (current) finish({isConfirmed: false, isDismissed: true});
        return new Promise(resolve => {
            const dlg = el('dialog', 'ag-dialog');
            const box = el('form', 'ag-dialog-box');
            box.method = 'dialog';
            box.noValidate = true;
            if (opts.icon && ICONS[opts.icon]) {
                const [icon, tone] = ICONS[opts.icon];
                box.appendChild(el('div', `ag-dialog-icon ag-dialog-icon--${tone}`, `<i aria-hidden="true" class="fa ${icon}"></i>`));
            }
            const uid = ++seq;
            if (opts.title) { const h = el('h2', 'ag-dialog-title', esc(opts.title)); h.id = `agDialogTitle${uid}`; box.appendChild(h); dlg.setAttribute('aria-labelledby', h.id); }
            const body = el('div', 'ag-dialog-body');
            if (opts.html) body.innerHTML = opts.html; else if (opts.text) body.textContent = opts.text;
            let input = null;
            if (opts.input) {
                const id = `agDialogInput${uid}`;
                if (opts.inputLabel) { const l = el('label', 'form-label', esc(opts.inputLabel)); l.htmlFor = id; body.appendChild(l); }
                input = el('input', 'form-control');
                input.type = opts.input; input.id = id;
                Object.entries(opts.inputAttributes || {}).forEach(([k, v]) => input.setAttribute(k, v));
                body.appendChild(input);
            }
            if (body.childNodes.length) box.appendChild(body);
            const msg = el('div', 'ag-dialog-error');
            msg.setAttribute('role', 'alert');
            msg.hidden = true;
            box.appendChild(msg);

            const actions = el('div', 'ag-dialog-actions');
            const ok = el('button', opts.danger ? 'btn btn-danger' : 'btn btn-primary', esc(opts.confirmButtonText || 'Aceptar'));
            ok.type = 'submit';
            if (opts.showConfirmButton === false) ok.hidden = true;
            if (opts.showCancelButton) {
                const cancel = el('button', 'btn btn-outline-secondary', esc(opts.cancelButtonText || 'Cancelar'));
                cancel.type = 'button';
                cancel.addEventListener('click', () => { if (!current?.loading) finish({isConfirmed: false, isDismissed: true}); });
                actions.appendChild(cancel);
            }
            actions.appendChild(ok);
            box.appendChild(actions);
            dlg.appendChild(box);
            document.body.appendChild(dlg);

            current = {dlg, resolve, opts, loading: false, msg, ok};

            box.addEventListener('submit', async (e) => {
                e.preventDefault();
                if (current?.loading) return;
                msg.hidden = true;
                let value = input ? input.value : true;
                if (typeof opts.preConfirm === 'function') {
                    setLoading(true);
                    let r;
                    try {
                        r = await opts.preConfirm(input ? input.value : undefined);
                    } catch (err) {
                        AgDialog.showValidationMessage(err?.message || 'Ha habido un error. Inténtalo de nuevo.');
                    } finally { setLoading(false); }
                    if (r === false || !msg.hidden) return;
                    if (r !== undefined) value = r;
                }
                finish({isConfirmed: true, isDismissed: false, value});
            });
            dlg.addEventListener('cancel', (e) => {
                e.preventDefault();
                if (opts.allowEscapeKey === false || current?.loading) return;
                finish({isConfirmed: false, isDismissed: true});
            });
            // Si el navegador cierra el <dialog> por su cuenta (Esc repetido en Chrome), no dejar el estado colgado
            dlg.addEventListener('close', () => {
                if (current?.dlg !== dlg) return;
                current = null;
                dlg.remove();
                resolve({isConfirmed: false, isDismissed: true});
            });
            dlg.addEventListener('click', (e) => {
                if (e.target !== dlg) return;   // clic fuera de la caja
                const allow = typeof opts.allowOutsideClick === 'function' ? opts.allowOutsideClick() : opts.allowOutsideClick !== false;
                if (allow && !current?.loading) finish({isConfirmed: false, isDismissed: true});
            });

            dlg.showModal();
            (input || box.querySelector('input, select, textarea') || ok).focus();
            if (typeof opts.didOpen === 'function') opts.didOpen(box);
        });
    }

    function setLoading(on) {
        if (!current) return;
        current.loading = on;
        current.dlg.classList.toggle('is-loading', on);
        current.ok.disabled = on;
        current.ok.innerHTML = on ? '<span class="spinner-border spinner-border-sm" aria-hidden="true"></span> Un momento…'
            : esc(current.opts.confirmButtonText || 'Aceptar');
    }

    window.AgDialog = {
        fire,
        showValidationMessage(text) { if (!current) return; current.msg.textContent = text; current.msg.hidden = false; },
        resetValidationMessage() { if (current) current.msg.hidden = true; },
        showLoading() { if (!current) return; current.ok.hidden = false; setLoading(true); },
        isLoading() { return !!current?.loading; },
        isVisible() { return !!current; },
        close() { finish({isConfirmed: false, isDismissed: true}); },
    };

    window.showNotification = function ({icon = 'info', title = '', text = '', reload = false, onOk = null}) {
        fire({icon, title, text}).then(() => {
            if (typeof onOk === 'function') onOk();
            if (reload) location.reload();
        });
    };
    window.showConfirm = function ({title = '¿Estás seguro?', text = '', icon = 'warning', confirmText = 'Sí', cancelText = 'Cancelar', onConfirm}) {
        fire({title, text, icon, showCancelButton: true, confirmButtonText: confirmText, cancelButtonText: cancelText, danger: true}).then(r => {
            if (r.isConfirmed && typeof onConfirm === 'function') onConfirm();
        });
    };
    window.showLoading = function (title = 'Cargando...', html = '') {
        fire({title, html, showConfirmButton: false, allowOutsideClick: false, allowEscapeKey: false});
        setLoading(true);
        current.ok.hidden = true;
        current.dlg.querySelector('.ag-dialog-box').insertAdjacentHTML('afterbegin', '<div class="ag-dialog-spinner"><span class="spinner-border" aria-hidden="true"></span></div>');
    };
})();
