// Widget del iPhone: botones «Copiar» del token y del script.
(function () {
    document.querySelectorAll('[data-copy]').forEach(btn => {
        btn.addEventListener('click', async () => {
            const field = document.getElementById(btn.dataset.copy);
            const original = btn.innerHTML;
            try {
                await navigator.clipboard.writeText(field.value);
            } catch (e) {
                // Sin permiso de portapapeles: se selecciona para copiarlo a mano
                field.focus();
                field.select();
                return;
            }
            btn.textContent = 'Copiado';
            setTimeout(() => { btn.innerHTML = original; }, 2000);
        });
    });

    // «Generar otro» y «Revocar» dejan sin servicio al widget: se confirman antes (showConfirm de ag-dialog.js)
    document.querySelectorAll('[data-widget-token-form] [data-confirm]').forEach(btn => {
        btn.addEventListener('click', (event) => {
            if (btn.dataset.confirmed) return;
            event.preventDefault();
            showConfirm({
                text: btn.dataset.confirm,
                confirmText: btn.textContent.trim(),
                onConfirm: () => { btn.dataset.confirmed = '1'; btn.click(); },
            });
        });
    });
})();
