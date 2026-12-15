from datetime import timedelta

from django.db.models import Sum
from django.urls import reverse
from django.views.generic import ListView

from farm.field_history import field_history
from farm.mixins import BaseSecureViewMixin
from farm.models import Field, Treatment
from farm.timeutils import local_today
from farm.services import get_shopping_list
from weather.availability import forecast_available


def overdue_batches(treatments):
    """Agrupa atrasados por tanda: mismo tipo, mismo nombre y misma mezcla de productos.

    En el campo los atrasos llegan por tandas (la misma mezcla que no se pudo dar en varias
    parcelas). Cada tanda: {'name', 'type', 'type_label', 'treatments' (por fecha), 'oldest', 'mix',
    'loads' (cubas), 'fields' (parcelas distintas)}.
    `treatments` debe venir ordenado por fecha y con los productos precargados.
    """
    batches = {}
    for t in treatments:
        products = list(t.treatmentproduct_set.all())
        key = (t.type, ' '.join(t.name.split()).lower(), frozenset(tp.product_id for tp in products))
        batch = batches.get(key)
        if batch is None:
            batch = batches[key] = {
                'name': t.name, 'type': t.type, 'type_label': t.get_type_display(), 'treatments': [],
                'oldest': t.date, 'loads': 0, 'field_ids': set(),
                'mix': ' + '.join(tp.product.name for tp in products),
            }
        batch['treatments'].append(t)
        batch['field_ids'].add(t.field_id)
        info = t.calculate_machine_loads()
        if info:
            batch['loads'] += (info['full_loads'] + (1 if info['partial_load'] else 0)) or 1
    for batch in batches.values():
        batch['fields'] = len(batch.pop('field_ids'))   # la misma parcela puede repetirse en otra fecha
    return sorted(batches.values(), key=lambda b: b['oldest'])


class FieldDashboardView(BaseSecureViewMixin, ListView):
    model = Field
    template_name = "farm/fields/field_dashboard.html"
    context_object_name = "fields"

    # Inicio es un vistazo: hasta 10 filas por grupo (cabe lo normal sin que Atrasados tape el resto)
    # y «Ver los N» al listado, que es donde se trabaja
    group_preview = 10
    # Atrasados en el bloque oscuro: hasta 3 tandas a la vista; todas (hasta sheet_limit) en la hoja «Ver los N»
    hero_preview = 3
    sheet_limit = 30   # cada atrasado lleva su script de finalizar: la hoja no debe crecer sin límite
    # El grupo «Próximos» se parte en los primeros 7 días y el resto hasta UPCOMING_DAYS
    soon_days = 7
    # Productos que se muestran en «Producto que vas a necesitar»; el resto, en Preparar productos
    products_preview = 6
    # «Hecho últimamente»: finalizados en los últimos 7 días (la última vuelta de una pasada de
    # tratamientos), hasta 5 filas. «Ver todos» abre el listado de completados, lo más reciente primero
    recent_days = 7
    recent_preview = 5
    # «Cómo van las parcelas»: los últimos 3 hechos de cada parcela (la vista completa, en Tratamientos)
    history_preview = 3

    def get_queryset(self):
        return Field.ownership_objects.get_queryset_for_user(self.request.user)

    def _group(self, qs, index):
        """Primeras filas de un grupo + total.

        `urgency_group` lo usa la fila del listado para colorear la fecha. Los dos grupos de próximos
        (≤ 7 días y hasta UPCOMING_DAYS) son ámbar, como en el listado y el detalle: el horizonte
        de «próximos» es único en toda la app.
        """
        tone = min(index, 1)
        rows = list(qs[:self.group_preview])
        for treatment in rows:
            treatment.urgency_group = tone
        return rows, qs.count(), tone

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        fields = context['fields']

        total_area = fields.aggregate(Sum('area'))['area__sum']
        context['total_area'] = round(total_area, 2) if total_area else 0

        # Por fechas y no por `status` (puede estar desfasado), igual que los grupos del listado
        today = local_today()   # el «hoy» de España, igual que el widget y Preparar productos
        soon_limit = today + timedelta(days=self.soon_days)
        upcoming_limit = today + timedelta(days=Treatment.UPCOMING_DAYS)

        todo = (
            Treatment.objects.filter(field__in=fields, finish_date__isnull=True)
            .select_related('field', 'machine')
            .prefetch_related('treatmentproduct_set__product__product_type')
            .order_by('date', 'name')
        )
        group_querysets = [
            todo.filter(date__lt=today),
            todo.filter(date__gte=today, date__lte=soon_limit),
            todo.filter(date__gt=soon_limit, date__lte=upcoming_limit),
        ]
        groups = []
        for index, qs in enumerate(group_querysets):
            rows, total, tone = self._group(qs, index)
            groups.append({'index': index, 'tone': tone, 'treatments': rows, 'total': total})
        delayed, soon, later = groups
        delayed['label'] = 'Atrasados'
        soon['label'] = f'Próximos {self.soon_days} días'
        later['range_start'] = soon_limit + timedelta(days=1)
        later['range_end'] = upcoming_limit

        # «Ver los N» de cada grupo abre el listado con exactamente las mismas fechas
        list_url = reverse('treatment-list')
        delayed['url'] = f'{list_url}?status=delayed'
        soon['url'] = (f'{list_url}?status=pending&date_from={today.isoformat()}'
                       f'&date_to={soon_limit.isoformat()}')
        later['url'] = (f'{list_url}?status=pending&date_from={later["range_start"].isoformat()}'
                        f'&date_to={upcoming_limit.isoformat()}')
        context['groups'] = groups
        context['has_work'] = any(g['total'] for g in groups)
        # Bloque oscuro de arriba. Con atrasados, son ellos (los más antiguos, hasta hero_preview) y
        # «Qué toca» ya no repite ese grupo. Sin atrasados, el primero de los próximos 7 días, que
        # sigue también en su grupo.
        context['hero_overdue'] = bool(delayed['total'])
        context['hero_items'] = (delayed['treatments'][:1] if delayed['total'] == 1
                                 else soon['treatments'][:1] if not delayed['total'] else [])
        context['overdue_batches'] = context['hero_batches'] = context['overdue_shown'] = []
        if delayed['total'] > 1:
            # Varios atrasados: por tandas (mismo nombre y misma mezcla), las más antiguas primero.
            # El bloque enseña hero_preview tandas; «Ver los N» abre la hoja con todas.
            overdue = list(group_querysets[0][:self.sheet_limit])
            for treatment in overdue:
                treatment.urgency_group = 0
            batches = overdue_batches(overdue)
            context['overdue_batches'] = batches
            context['hero_batches'] = batches[:self.hero_preview]
            context['overdue_shown'] = overdue
        # El primero que se nombra arriba (fecha del rótulo): el único destacado o el atrasado más antiguo
        shown = context['hero_items'] or context['overdue_shown']
        context['hero_first'] = shown[0] if shown else None
        # Chips: uno por grupo de «Qué toca», con su mismo total y su mismo enlace. El tercero no
        # acumula los 7 primeros días: si lo hiciera, sin nada entre el día 8 y el 15 los dos
        # chips de próximos mostraban el mismo número. «En 8–15 días» y no «Del día 8 al 15»,
        # que se lee como días del mes.
        context['chips'] = [
            {'label': 'Atrasados', 'count': delayed['total'], 'tone': 0, 'url': delayed['url']},
            {'label': f'Próximos {self.soon_days} días', 'count': soon['total'], 'tone': 1, 'url': soon['url']},
            {'label': f'En {self.soon_days + 1}–{Treatment.UPCOMING_DAYS} días', 'count': later['total'],
             'tone': 1, 'url': later['url']},
        ]
        context['upcoming_days'] = Treatment.UPCOMING_DAYS

        # ── Hecho últimamente ──
        # Se filtra por `finish_date`, no por `date` (la prevista): lo que cuenta es cuándo se hizo.
        recent_qs = (
            Treatment.objects.filter(
                field__in=fields,
                finish_date__gte=today - timedelta(days=self.recent_days),
                finish_date__lte=today,
            )
            .select_related('field')
            .order_by('-finish_date', '-update_timestamp', 'name')
        )
        context['recent'] = list(recent_qs[:self.recent_preview])
        context['recent_total'] = recent_qs.count()
        context['recent_days'] = self.recent_days
        # El listado filtra por la fecha prevista, no por la de fin; sin rango (parámetros vacíos) y
        # ordenado por fecha efectiva (la de fin en los completados) arriba salen los últimos hechos
        context['recent_url'] = (f'{list_url}?status={Treatment.STATUS_COMPLETED}'
                                 f'&sort=date_desc&date_from=&date_to=')

        # ── Producto que vas a necesitar: atrasados + próximos 7 días ──
        urgent_ids = list(
            todo.filter(date__lte=soon_limit).values_list('id', flat=True)
        )
        products = []
        # get_shopping_list ignora un filtro vacío y devolvería todos los pendientes
        if urgent_ids:
            products = sorted(
                get_shopping_list(self.request.user, treatment_ids=urgent_ids),
                key=lambda p: (-p['treatment_count'], p['product_name']),
            )
        context['products'] = products[:self.products_preview]
        context['products_total'] = len(products)
        context['products_hidden'] = max(len(products) - self.products_preview, 0)

        # ── Cómo van las parcelas: los últimos hechos de cada una, con los parecidos en color ──
        context['field_history'] = field_history(self.request.user, list(fields), self.history_preview,
                                                 color_base=self.history_preview)
        context['field_history_url'] = reverse('treatment-by-field')

        # ── Tiempo: si el módulo está activo y alguna parcela tiene coordenadas ──
        # La previsión se pide aparte (JS) para no frenar Inicio con las llamadas a AEMET.
        context['show_weather'] = forecast_available(fields)
        return context


class FieldCostView(BaseSecureViewMixin, ListView):
    model = Field
    template_name = "farm/fields/field_costs.html"
    context_object_name = "fields"

    def get_queryset(self):
        return Field.ownership_objects.get_queryset_for_user(self.request.user)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Pestañas de periodo: «Todos» y el año en curso con los dos anteriores (el JS pinta los datos por la API)
        year = local_today().year
        context['current_year'] = year
        context['period_tabs'] = [{'label': 'Todos', 'value': 'all'}] + [
            {'label': str(y), 'value': str(y)} for y in (year, year - 1, year - 2)
        ]
        return context

