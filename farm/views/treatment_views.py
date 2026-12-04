import logging
from datetime import date, timedelta
from decimal import Decimal

from django.contrib import messages
from django.contrib.messages.views import SuccessMessageMixin
from django.db.models import Case, Count, DateField, ExpressionWrapper, F, IntegerField, Q, Value, When
from django.db.models.functions import Coalesce
from django.http import Http404, JsonResponse, QueryDict
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.http import require_POST
from django.views.generic import ListView, DetailView, TemplateView
from django.views.generic.edit import UpdateView

from farm.forms import TreatmentForm, TreatmentProductFormSet
from farm.mixins import BaseSecureViewMixin
from farm.models import Field, Product, ProductType, Treatment, TreatmentProduct
from farm.services import (
    build_treatment_form_data, clone_treatment, create_treatments_for_fields, save_treatment_with_products,
)
from farm.templatetags.custom_filters import treatment_tone
from farm.field_history import field_history

logger = logging.getLogger(__name__)


class TreatmentListView(BaseSecureViewMixin, ListView):
    model = Treatment
    template_name = 'farm/treatments/treatment_list.html'
    context_object_name = 'treatments'
    paginate_by = 24
    ordering = ['-date']
    # Estados de la pestaña «Por hacer»
    TODO_STATUSES = [Treatment.STATUS_PENDING, Treatment.STATUS_DELAYED]

    # ── Etiquetas legibles para el selector de orden ──────────────────────────
    SORT_LABELS = {
        'urgency':   'Por urgencia',
        'date_desc': 'Fecha: más reciente primero',
        'date_asc':  'Fecha: más antigua primero',
        'name_asc':  'Nombre A-Z',
        'name_desc': 'Nombre Z-A',
    }

    def _get_filter_dates(self):
        """Devuelve (date_from, date_to, from_is_default, to_is_default).

        Si el usuario no ha enviado los parámetros, se usa el año en curso
        como rango por defecto para que el listado esté acotado.
        """
        current_year = date.today().year
        default_from, default_to = f'{current_year}-01-01', f'{current_year}-12-31'
        date_from = self.request.GET.get('date_from', default_from)
        date_to = self.request.GET.get('date_to', default_to)
        # Elegir «Este año» a mano equivale al valor por defecto: no cuenta como filtro
        return date_from, date_to, date_from == default_from, date_to == default_to

    @staticmethod
    def _period_text(date_from, date_to):
        """Rango a medida legible: «01/03/2026 – 01/04/2026», «Desde 01/03/2026», «Hasta …»."""
        def fmt(value):
            try:
                return date.fromisoformat(value).strftime('%d/%m/%Y')
            except (TypeError, ValueError):
                return value
        if date_from and date_to:
            return f'{fmt(date_from)} – {fmt(date_to)}'
        return f'Desde {fmt(date_from)}' if date_from else f'Hasta {fmt(date_to)}'

    @staticmethod
    def _period_presets(date_from, date_to):
        """Atajos de periodo del panel de filtros: rellenan Desde/Hasta (que siguen editables)."""
        year = date.today().year
        presets = [
            ('Este año', f'{year}-01-01', f'{year}-12-31'),
            ('Año pasado', f'{year - 1}-01-01', f'{year - 1}-12-31'),
            ('Todo', '', ''),
        ]
        return [
            {'label': label, 'from': f, 'to': t, 'active': (date_from, date_to) == (f, t)}
            for label, f, t in presets
        ]

    def _filtered_queryset(self, apply_status=True):
        """Queryset con todos los filtros del GET aplicados (sin anotar ni ordenar).

        Con ``apply_status=False`` se ignora el filtro de estado: sirve para contar
        los pendientes de la pestaña «Por hacer» aunque se esté viendo «Completados».
        """
        queryset = (
            super()
            .get_queryset()
            .select_related("field", "machine")
            .prefetch_related("treatmentproduct_set__product__product_type")
        )

        field_ids = self.request.GET.getlist('field')
        type_filters = [v for v in self.request.GET.getlist('type') if v]
        status_filters = [v for v in self.request.GET.getlist('status') if v]
        product_ids = self.request.GET.getlist('products')
        date_from, date_to, _, _ = self._get_filter_dates()
        product_type_filters = self.request.GET.getlist('product_types')
        search_query = self.request.GET.get('q', '').strip()

        if field_ids:
            queryset = queryset.filter(field__id__in=field_ids)
        if type_filters:
            queryset = queryset.filter(type__in=type_filters)
        if product_ids:
            queryset = queryset.filter(products__id__in=product_ids)
        # Rango de fechas: los atrasados (sin finalizar y con fecha pasada) aparecen
        # siempre, aunque caigan fuera del rango, porque son lo más urgente.
        today = date.today()
        date_range = Q()
        if date_from:
            date_range &= Q(date__gte=date_from)
        if date_to:
            date_range &= Q(date__lte=date_to)
        if date_range:
            queryset = queryset.filter(date_range | Q(finish_date__isnull=True, date__lt=today))
        if product_type_filters:
            queryset = queryset.filter(products__product_type__in=product_type_filters)
        if apply_status:
            if status_filters:
                queryset = queryset.filter(status__in=status_filters)
            elif 'status' not in self.request.GET:
                # Sin parámetro status → pestaña «Por hacer» (pendientes + atrasados)
                queryset = queryset.filter(status__in=self.TODO_STATUSES)
            # status presente pero vacío → todos los estados
        if search_query:
            queryset = queryset.filter(name__icontains=search_query)
        return queryset

    def get_queryset(self):
        queryset = self._filtered_queryset()
        today = date.today()
        sort = self.request.GET.get('sort', 'urgency')

        sort_map = {
            'date_desc': '-effective_date',
            'date_asc':  'effective_date',
            'name_asc':  'name',
            'name_desc': '-name',
        }
        queryset = queryset.annotate(
            effective_date=ExpressionWrapper(
                Coalesce('finish_date', 'date'),
                output_field=DateField()
            ),
            # Grupo de urgencia calculado a partir de fechas (no del campo status,
            # que puede estar desfasado hasta que se guarde el tratamiento).
            urgency_group=Case(
                When(finish_date__isnull=False, then=Value(3)),            # Completados
                When(date__lt=today, then=Value(0)),                       # Atrasados
                When(date__lte=today + timedelta(days=Treatment.UPCOMING_DAYS), then=Value(1)),  # Próximos 15 días
                default=Value(2),                                          # Más adelante
                output_field=IntegerField(),
            ),
            pending_date=Case(When(finish_date__isnull=True, then=F('date')), output_field=DateField()),
        )
        if sort == 'urgency':
            # Atrasados de más antiguo a más reciente; completados de más reciente a más antiguo
            return queryset.order_by(
                'urgency_group',
                F('pending_date').asc(nulls_last=True),
                F('finish_date').desc(nulls_last=True),
                'name',
            ).distinct()
        order_field = sort_map.get(sort, '-effective_date')
        return queryset.order_by(order_field).distinct()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        selected_fields = self.request.GET.getlist('field')
        selected_types = [v for v in self.request.GET.getlist('type') if v]
        selected_statuses = [v for v in self.request.GET.getlist('status') if v]
        selected_products = self.request.GET.getlist('products')
        selected_product_types = self.request.GET.getlist('product_types')
        date_from, date_to, date_from_is_default, date_to_is_default = self._get_filter_dates()
        search_query = self.request.GET.get('q', '').strip()
        sort = self.request.GET.get('sort', 'urgency')

        context['fields'] = Field.ownership_objects.get_queryset_for_user(self.request.user)
        context['products'] = Product.ownership_objects.get_queryset_for_user(self.request.user)
        context['type_choices'] = Treatment.TYPE_CHOICES
        context['status_choices'] = Treatment.STATUS_CHOICES
        context['selected_fields'] = selected_fields
        context['selected_types'] = selected_types
        context['selected_statuses'] = selected_statuses
        context['selected_products'] = selected_products
        context['date_from'] = date_from
        context['date_to'] = date_to
        context['date_from_is_default'] = date_from_is_default
        context['date_to_is_default'] = date_to_is_default
        context['period_presets'] = self._period_presets(date_from, date_to)
        context['period_label'] = next((p['label'] for p in context['period_presets'] if p['active']), None)
        context['period_display'] = context['period_label'] or self._period_text(date_from, date_to)
        context['product_types'] = ProductType.ownership_objects.get_queryset_for_user(self.request.user)
        context['selected_product_types'] = selected_product_types
        # Contador de «Filtrar por producto» (en la plantilla, length|add con listas daba siempre 0)
        context['advanced_filter_count'] = len(selected_product_types) + len(selected_products)
        context['total_count'] = self.object_list.count()
        context['show_groups'] = (sort == 'urgency')
        # Conteo por grupo sobre el total filtrado (no sobre la página), en una sola consulta
        group_counts = {0: 0, 1: 0, 2: 0, 3: 0}
        for row in self.object_list.order_by().values('urgency_group').annotate(n=Count('id', distinct=True)):
            group_counts[row['urgency_group']] = row['n']
        context['group_counts'] = group_counts
        context['available_fields'] = Field.ownership_objects.get_queryset_for_user(self.request.user)
        context['search_query'] = search_query
        context['sort'] = sort
        context['sort_label'] = self.SORT_LABELS.get(sort, self.SORT_LABELS['urgency'])

        # ── Pestañas de estado: «Por hacer» (pendientes + atrasados) / «Completados» ──
        # Se apoyan en el parámetro `status`, así siguen valiendo los enlaces que ya
        # existen desde otras pantallas (p. ej. ?status=delayed).
        status_set = set(selected_statuses)
        if status_set == {Treatment.STATUS_COMPLETED}:
            status_tab = 'done'
        elif not status_set or status_set <= set(self.TODO_STATUSES):
            status_tab = 'todo'
        else:
            status_tab = 'all'  # combinación antigua (p. ej. todos los estados)
        context['status_tab'] = status_tab
        # Filtro de estado más fino que la pestaña (solo pendientes o solo atrasados)
        context['status_subfilter'] = (
            dict(Treatment.STATUS_CHOICES).get(selected_statuses[0], "")
            if status_tab == 'todo' and len(status_set) == 1 else ''
        )
        context['todo_count'] = (
            self._filtered_queryset(apply_status=False)
            .filter(status__in=self.TODO_STATUSES).order_by().distinct().count()
        )
        base_params = self.request.GET.copy()
        for key in ('status', 'page'):
            base_params.pop(key, None)
        context['todo_url'] = '?' + base_params.urlencode()
        done_params = base_params.copy()
        done_params.setlist('status', [Treatment.STATUS_COMPLETED])
        context['done_url'] = '?' + done_params.urlencode()
        context['by_field_url'] = by_field_url(self.request.GET)

        active_filter_count = (
            len(selected_fields)
            + len(selected_types)
            + len(selected_products)
            + len(selected_product_types)
            + (1 if date_from or date_to else 0)
            + (1 if search_query else 0)
        )
        context['active_filter_count'] = active_filter_count
        # Filtros del panel (sin búsqueda ni fechas por defecto): para el contador del botón «Filtros» en móvil
        context['panel_filter_count'] = (
            len(selected_fields)
            + len(selected_types)
            + len(selected_products)
            + len(selected_product_types)
            + (0 if date_from_is_default and date_to_is_default else 1)
        )

        query_params = self.request.GET.copy()
        if 'page' in query_params:
            del query_params['page']
        context['query_params'] = query_params.urlencode()
        query_params.pop('sort', None)
        context['sort_query'] = query_params.urlencode()

        return context


class TreatmentDetailView(BaseSecureViewMixin, DetailView):
    model = Treatment
    template_name = 'farm/treatments/treatment_detail.html'
    context_object_name = 'treatment'

    def get_queryset(self):
        return (
            super()
            .get_queryset()
            .select_related("field", "machine")
            .prefetch_related("treatmentproduct_set__product__product_type")
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['status_choices'] = Treatment.STATUS_CHOICES

        products = self.object.treatmentproduct_set.all()
        context['products'] = products

        total_cost = sum(product.total_price for product in products)
        cost_per_ha = 0
        if self.object.effective_area and self.object.effective_area > 0:
            cost_per_ha = total_cost / Decimal(str(self.object.effective_area))

        context['total_cost'] = total_cost
        context['cost_per_ha'] = cost_per_ha
        context['has_prices'] = any(p.unit_price > 0 for p in products)

        # Cubas (solo pulverización con máquina y mojado; fertirrigación no lleva)
        context['load_info'] = self.object.calculate_machine_loads()
        # Cubas dibujadas en la hoja de trabajo: hasta 12 llenas (el resto, «+N») y la última con su nivel
        load_info = context['load_info']
        if load_info:
            full = load_info['full_loads']
            context['cuba_icons'] = range(min(full, 12))
            context['cuba_icons_more'] = max(full - 12, 0)
            capacity = self.object.machine.capacity
            context['cuba_partial_pct'] = max(4, round(load_info['partial_water'] * 100 / capacity)) if capacity else 0

        # Tono de la pastilla de fecha: mismo criterio que los grupos del listado
        # 0 atrasado · 1 próximos 15 días · 2 más adelante · 3 completado
        tone = treatment_tone(self.object)
        context['tone'] = tone

        context['available_fields'] = (
            Field.ownership_objects
            .get_queryset_for_user(self.request.user)
            .exclude(pk=self.object.field_id)
        )

        return context


def collect_form_errors(form, formset):
    """
    Errores del formulario y del formset en un dict serializable, para que la plantilla
    los pinte en su sección o línea (sin alert()).
    {form: {campo: [msg]}, non_field: [msg], formset: {non_form: [msg], lines: {"índice": {campo: [msg]}}}}
    """
    field_errors = {name: [str(e) for e in errs] for name, errs in form.errors.items() if name != '__all__'}
    lines = {}
    for index, errs in enumerate(formset.errors):
        if errs:
            lines[str(index)] = {name: [str(e) for e in msgs] for name, msgs in errs.items()}
    return {
        'form': field_errors,
        'non_field': [str(e) for e in form.non_field_errors()],
        'formset': {
            'non_form': [str(e) for e in formset.non_form_errors()],
            'lines': lines,
        },
    }


class TreatmentFormView(BaseSecureViewMixin, SuccessMessageMixin, UpdateView):
    model = Treatment
    form_class = TreatmentForm
    template_name = 'farm/treatments/treatment_form.html'

    def get_object(self, queryset=None):
        if 'pk' not in self.kwargs:
            return None
        return super().get_object(queryset)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        # El formulario filtra parcelas y máquinas por la organización del usuario
        kwargs['user'] = self.request.user
        return kwargs

    def get_initial(self):
        initial = super().get_initial()
        if 'pk' in self.kwargs:
            return initial
        # ?date=YYYY-MM-DD (p. ej. desde el calendario) preselecciona la fecha al crear
        preset = self.request.GET.get('date')
        if preset:
            try:
                initial['date'] = date.fromisoformat(preset).isoformat()
            except ValueError:
                pass
        # ?field=<id> (p. ej. desde el detalle de parcela): solo si es de la organización
        field_id = self.request.GET.get('field', '')
        if field_id.isdigit():
            allowed = Field.ownership_objects.get_queryset_for_user(self.request.user)
            if allowed.filter(pk=int(field_id)).exists():
                initial['field'] = int(field_id)
        return initial

    def _products_formset_for(self, data=None):
        return TreatmentProductFormSet(
            data, instance=self.object, form_kwargs={'user': self.request.user},
        )

    def get_success_url(self):
        if len(getattr(self, '_created_treatments', [])) > 1:
            return reverse('treatment-list')
        return reverse('treatment-detail', kwargs={'pk': self.object.id})

    def get_success_message(self, cleaned_data):
        created = getattr(self, '_created_treatments', [])
        if len(created) > 1:
            return f"{len(created)} tratamientos creados"
        return f"Tratamiento '{cleaned_data['name']}' guardado exitosamente"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['is_edit'] = bool(self.object and self.object.pk)
        context['form_title'] = 'Editar tratamiento' if context['is_edit'] else 'Nuevo tratamiento'

        # Usar el formset ya validado (con errores) si existe; si no, crear uno nuevo.
        if hasattr(self, '_products_formset'):
            context['products_formset'] = self._products_formset
        elif self.request.POST:
            context['products_formset'] = self._products_formset_for(self.request.POST)
        else:
            context['products_formset'] = self._products_formset_for()

        # Indicar al template si hay errores en el formset para navegar al paso 2
        fs = context['products_formset']
        context['has_formset_errors'] = bool(
            any(fs.errors) or fs.non_form_errors()
        ) if hasattr(self, '_products_formset') else False

        # Datos para pintar el formulario sin peticiones (json_script en la plantilla)
        context['form_data'] = build_treatment_form_data(self.request.user, self.object)
        context['form_data']['bound'] = context['form'].is_bound
        context['form_errors'] = (
            collect_form_errors(context['form'], fs) if context['form'].is_bound else None
        )

        return context

    def post(self, request, *args, **kwargs):
        self.object = self.get_object()
        form = self.get_form()
        # Guardar referencia al formset validado para reutilizarlo en get_context_data
        self._products_formset = self._products_formset_for(request.POST)
        form_ok = form.is_valid()
        if form_ok:
            # Parcelas extra ya validadas (sin la principal): el formset decide con ellas si es multi-parcela
            self._products_formset.extra_field_ids = [str(f.pk) for f in form.cleaned_data.get('extra_fields') or []]
        if form_ok and self._products_formset.is_valid():
            extra_fields = form.cleaned_data.get('extra_fields') or []
            if self.object is None and extra_fields:
                # Varias parcelas: un tratamiento por parcela, todo o nada, una notificación
                created = create_treatments_for_fields(form, self._products_formset, extra_fields)
                self._created_treatments = created
                self.object = created[0]
                self._audit_created(created[1:])
            else:
                self.object = save_treatment_with_products(form, self._products_formset)
            return self.form_valid(form)
        return self.form_invalid(form)

    def _audit_created(self, treatments):
        """Registro de auditoría de los tratamientos extra (el principal lo registra AuditableMixin)."""
        from accounts.models import AuditLog
        forwarded = self.request.META.get('HTTP_X_FORWARDED_FOR')
        ip = forwarded.split(',')[0] if forwarded else self.request.META.get('REMOTE_ADDR')
        for t in treatments:
            AuditLog.objects.create(
                user=self.request.user, action='create', model_name=t._meta.model_name,
                object_id=t.pk, object_repr=str(t), ip_address=ip,
            )


class TreatmentCalendarView(BaseSecureViewMixin, TemplateView):
    template_name = 'farm/treatments/calendar.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['fields'] = Field.ownership_objects.get_queryset_for_user(self.request.user)
        context['treatment_types'] = Treatment.TYPE_CHOICES
        return context


@method_decorator(require_POST, name='dispatch')
class FinishTreatmentView(BaseSecureViewMixin, View):
    def post(self, request, pk):
        treatment = get_object_or_404(
            Treatment.ownership_objects.get_queryset_for_user(request.user), pk=pk)
        finish_date = request.POST.get('finish_date')
        real_water_used = request.POST.get('real_water_used')

        if not finish_date:
            return JsonResponse({'success': False}, status=400)

        from datetime import date
        try:
            finish_date_obj = date.fromisoformat(finish_date) if finish_date else None
        except (ValueError, TypeError):
            finish_date_obj = None

        treatment.finish_treatment(finish_date_obj, real_water_used)

        from accounts.models import Notification
        from accounts.notification_service import notify_org_users
        from farm.services import build_treatment_email_html
        products = list(treatment.treatmentproduct_set.select_related('product').order_by('position'))
        product_names = ', '.join(tp.product.name for tp in products) if products else 'Sin productos'
        finish_date_display = finish_date_obj.strftime('%d/%m/%Y') if finish_date_obj else ''
        extra_rows = [('Fecha de finalización', finish_date_display)]
        if treatment.is_spraying() and treatment.real_water_per_ha:
            extra_rows.append(('Mojado real', f'{treatment.real_water_per_ha} L/ha'))
        if treatment.is_partial_treatment:
            extra_rows.append(('Área tratada', f'{treatment.applied_area} ha de {treatment.field.area} ha'))
        if treatment.zone_notes:
            extra_rows.append(('Zona', treatment.zone_notes))
        notify_org_users(
            event_type=Notification.EVENT_TREATMENT_FINISHED,
            title=f'Tratamiento finalizado: {treatment.name}',
            body=(
                f'El tratamiento "{treatment.name}" en {treatment.field.name} ha sido marcado como completado.'
                + (f' Productos: {product_names}.' if products else '')
            ),
            link=reverse('treatment-detail', kwargs={'pk': treatment.pk}),
            organization=treatment.organization,
            html_body=build_treatment_email_html(treatment, extra_rows=extra_rows),
        )

        return JsonResponse({'success': True})


@method_decorator(require_POST, name='dispatch')
class DeleteTreatmentView(BaseSecureViewMixin, View):
    def post(self, request, pk):
        treatment = get_object_or_404(
            Treatment.ownership_objects.get_queryset_for_user(request.user), pk=pk)
        treatment.delete()
        messages.success(request, f'Tratamiento "{treatment.name}" eliminado')
        return redirect('treatment-list')


class CloneTreatmentView(BaseSecureViewMixin, View):
    template_name = 'farm/treatments/treatment_clone.html'

    def get_treatment(self, pk):
        # Solo tratamientos de la organización del usuario (sin este filtro se podía clonar el de otra)
        queryset = (
            Treatment.ownership_objects.get_queryset_for_user(self.request.user)
            .select_related('field')
            .prefetch_related('treatmentproduct_set__product')
        )
        return get_object_or_404(queryset, pk=pk)

    def get(self, request, pk):
        treatment = self.get_treatment(pk)
        available_fields = (
            Field.ownership_objects
            .get_queryset_for_user(request.user)
            .exclude(pk=treatment.field_id)
        )
        return render(request, self.template_name, {
            'treatment': treatment,
            'available_fields': available_fields,
        })

    def post(self, request, pk):
        treatment = self.get_treatment(pk)

        field_ids = request.POST.getlist('field_id')
        date_str = request.POST.get('date')

        if not field_ids:
            messages.error(request, 'Debes seleccionar al menos una parcela de destino.')
            return redirect('treatment-clone', pk=pk)

        cloned = []
        for field_id in field_ids:
            if not (field_id.isascii() and field_id.isdigit()):
                raise Http404('Parcela no válida.')
            target_field = get_object_or_404(
                Field.ownership_objects.get_queryset_for_user(request.user), pk=field_id)
            new_name = request.POST.get(f'name_{field_id}', '').strip() or None
            per_field_date = request.POST.get(f'date_{field_id}', '').strip()
            try:
                new_date = date.fromisoformat(per_field_date) if per_field_date else (
                    date.fromisoformat(date_str) if date_str else None
                )
            except ValueError:
                new_date = None
            cloned.append(clone_treatment(treatment, target_field, new_date, new_name))

        if len(cloned) == 1:
            messages.success(request, f'Tratamiento clonado en {cloned[0].field.name}.')
            return redirect('treatment-detail', pk=cloned[0].pk)
        else:
            field_names = ', '.join(t.field.name for t in cloned)
            messages.success(request, f'Tratamiento clonado en: {field_names}.')
            return redirect('treatment-list')


class RepeatTreatmentView(BaseSecureViewMixin, View):
    """
    Genera copias de un tratamiento en la misma parcela para un conjunto de fechas.
    Permite seleccionar fechas individualmente o mediante un patrón recurrente
    (ej: todos los viernes entre dos fechas).
    """
    template_name = 'farm/treatments/treatment_repeat.html'

    def get_treatment(self, pk):
        queryset = (
            Treatment.ownership_objects.get_queryset_for_user(self.request.user)
            .select_related('field')
            .prefetch_related('treatmentproduct_set__product')
        )
        return get_object_or_404(queryset, pk=pk)

    def get(self, request, pk):
        treatment = self.get_treatment(pk)
        return render(request, self.template_name, {'treatment': treatment})

    def post(self, request, pk):
        treatment = self.get_treatment(pk)

        # La lista de fechas llega como valores múltiples de 'dates'
        raw_dates = request.POST.getlist('dates')

        if not raw_dates:
            messages.error(request, 'Debes seleccionar al menos una fecha.')
            return render(request, self.template_name, {'treatment': treatment})

        created = []
        errors = []
        for raw in raw_dates:
            raw = raw.strip()
            if not raw:
                continue
            try:
                new_date = date.fromisoformat(raw)
            except ValueError:
                errors.append(raw)
                continue
            created.append(treatment.clone_to_field(treatment.field, new_date=new_date))

        if errors:
            messages.warning(request, f'Algunas fechas no eran válidas y se ignoraron: {", ".join(errors)}')

        if not created:
            messages.error(request, 'No se pudo crear ningún tratamiento. Revisa las fechas.')
            return render(request, self.template_name, {'treatment': treatment})

        if len(created) == 1:
            messages.success(request, f'Tratamiento repetido el {created[0].date.strftime("%d/%m/%Y")}.')
            return redirect('treatment-detail', pk=created[0].pk)

        messages.success(
            request,
            f'Se han creado {len(created)} tratamientos para las fechas seleccionadas.'
        )
        return redirect('treatment-list')


class TreatmentExportView(BaseSecureViewMixin, DetailView):
    model = Treatment
    template_name = 'farm/treatments/treatment_export.html'
    context_object_name = 'treatment'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['products'] = TreatmentProduct.ownership_objects.get_queryset_for_user(self.request.user).filter(
            treatment=self.object)
        context['now'] = timezone.now()
        return context


class ShoppingListView(BaseSecureViewMixin, TemplateView):
    """Preparar productos: qué sacar del almacén y qué dejar en cada casetilla.

    El servidor manda los tratamientos sin hacer, agrupados por fechas como el listado, y las
    líneas de producto de cada uno (`pp_data`). El navegador suma lo marcado al momento, sin
    recargar: los datos ya están en la página y en el campo la cobertura puede ser mala.
    """
    template_name = 'farm/treatments/shopping_list.html'
    # Preselección: atrasados + próximos 7 días, lo mismo que suma «Producto que vas a necesitar» en Inicio
    soon_days = 7

    def _selected_ids(self):
        """Ids marcados en la URL, o None si no viene `treatment` (se usa la preselección)."""
        if 'treatment' not in self.request.GET:
            return None
        return {int(t) for t in self.request.GET.getlist('treatment') if t.isdigit()}

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        today = timezone.localdate()
        soon_limit = today + timedelta(days=self.soon_days)
        upcoming_limit = today + timedelta(days=Treatment.UPCOMING_DAYS)

        # Por fechas y no por `status` (puede estar desfasado), igual que el listado e Inicio
        treatments = list(
            Treatment.ownership_objects.get_queryset_for_user(self.request.user)
            .filter(finish_date__isnull=True)
            .select_related('field', 'field__storage_point')
            .prefetch_related('treatmentproduct_set__product')
            .order_by('date', 'name')
        )

        def group_of(t):
            if t.date < today:
                return 0
            if t.date <= soon_limit:
                return 1
            if t.date <= upcoming_limit:
                return 2
            return 3

        selected = self._selected_ids()
        groups = [
            {'index': 0, 'tone': 0, 'label': 'Atrasados', 'treatments': []},
            {'index': 1, 'tone': 1, 'label': f'Próximos {self.soon_days} días', 'treatments': []},
            {'index': 2, 'tone': 1, 'label': '', 'treatments': [],
             'range_start': soon_limit + timedelta(days=1), 'range_end': upcoming_limit},
            {'index': 3, 'tone': 2, 'label': 'Más adelante', 'treatments': []},
        ]
        data = []
        for t in treatments:
            g = group_of(t)
            t.checked = g <= 1 if selected is None else t.id in selected
            t.tone = groups[g]['tone']
            groups[g]['treatments'].append(t)
            field = t.field
            data.append({
                'id': t.id,
                'field': {
                    'id': field.id,
                    'name': field.name,
                    'ha': float(field.area or 0),
                    'sp': field.storage_point_id,
                    'spName': field.storage_point.name if field.storage_point_id else None,
                },
                'lines': [
                    {
                        'p': tp.product_id,
                        'n': tp.product.name,
                        'u': tp.total_dose_unit,
                        'q': float(tp.total_dose or 0),
                        'c': float(tp.total_price or 0),
                    }
                    for tp in t.treatmentproduct_set.all()
                ],
            })

        context['groups'] = [g for g in groups if g['treatments']]
        context['total_count'] = len(treatments)
        context['pp_data'] = data
        return context


class TreatmentExcelExportView(BaseSecureViewMixin, View):
    """Exporta tratamientos filtrados a Excel para contabilidad."""
    
    def get(self, request):
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
        from django.http import HttpResponse
        
        # Reutilizar la lógica de filtrado de TreatmentListView
        list_view = TreatmentListView()
        list_view.request = request
        queryset = list_view.get_queryset()
        
        # Crear workbook
        wb = Workbook()
        ws = wb.active
        ws.title = "Tratamientos"
        
        # Estilos
        header_fill = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
        header_font = Font(bold=True, color="FFFFFF", size=11)
        border = Border(
            left=Side(style='thin'),
            right=Side(style='thin'),
            top=Side(style='thin'),
            bottom=Side(style='thin')
        )
        
        # Headers
        headers = [
            "Fecha",
            "Parcela",
            "Tipo",
            "Nombre",
            "Estado",
            "Productos",
            "Costo Total",
            "Área (ha)",
            "Notas"
        ]
        ws.append(headers)
        
        # Aplicar estilos al header
        for cell in ws[1]:
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.border = border
        
        # Datos
        for treatment in queryset:
            # Calcular costo total de productos
            total_cost = sum(tp.total_price for tp in treatment.treatmentproduct_set.all())
            
            # Obtener productos
            products = ", ".join([
                f"{tp.product.name}" for tp in treatment.treatmentproduct_set.all()
            ])
            
            row = [
                treatment.date.strftime("%d/%m/%Y") if treatment.date else "",
                treatment.field.name,
                dict(Treatment.TYPE_CHOICES).get(treatment.type, treatment.type),
                treatment.name,
                dict(Treatment.STATUS_CHOICES).get(treatment.status, treatment.status),
                products,
                f"{total_cost:.2f}€",
                treatment.applied_area or "",
                treatment.zone_notes or "",
            ]
            ws.append(row)
            
            # Aplicar estilos a datos
            for cell in ws[ws.max_row]:
                cell.border = border
                cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
        
        # Ajustar ancho de columnas
        ws.column_dimensions['A'].width = 12  # Fecha
        ws.column_dimensions['B'].width = 15  # Parcela
        ws.column_dimensions['C'].width = 12  # Tipo
        ws.column_dimensions['D'].width = 20  # Nombre
        ws.column_dimensions['E'].width = 12  # Estado
        ws.column_dimensions['F'].width = 30  # Productos
        ws.column_dimensions['G'].width = 12  # Costo
        ws.column_dimensions['H'].width = 10  # Área
        ws.column_dimensions['I'].width = 25  # Notas
        
        # Crear respuesta HTTP
        response = HttpResponse(
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        response['Content-Disposition'] = 'attachment; filename="tratamientos.xlsx"'
        wb.save(response)
        return response


# Filtros que comparten el listado y «Por parcela»: al cambiar de pestaña se conservan
SHARED_FILTERS = ('field', 'type', 'product_types', 'products')


def _shared_params(get, with_dates):
    params = QueryDict(mutable=True)
    for key in SHARED_FILTERS:
        values = [v for v in get.getlist(key) if v]
        if values:
            params.setlist(key, values)
    if with_dates:
        for key in ('date_from', 'date_to'):
            if get.get(key):
                params[key] = get[key]
    return params


def by_field_url(get):
    """«Por parcela» con los filtros del listado. Las fechas solo si se han puesto a mano: por defecto
    el listado se limita al año en curso, y aquí se quiere ver lo último aunque sea del año pasado."""
    query = _shared_params(get, with_dates=True).urlencode()
    return reverse('treatment-by-field') + ('?' + query if query else '')


def list_urls(filters, date_from=None, date_to=None):
    """(Por hacer, Completados) del listado con los filtros de «Por parcela», ya validados (un id que
    no existe haría fallar el listado). En «Completados» el periodo va sobre la fecha programada y
    aquí sobre la de finalización: casi siempre coinciden, y es lo más cercano que admite el listado."""
    base = reverse('treatment-list')
    todo = QueryDict(mutable=True)
    for key in SHARED_FILTERS:
        if filters.get(key):
            todo.setlist(key, filters[key])
    done = todo.copy()
    if date_from:
        done['date_from'] = date_from.isoformat()
    if date_to:
        done['date_to'] = date_to.isoformat()
    done.setlist('status', [Treatment.STATUS_COMPLETED])
    return (base + ('?' + todo.urlencode() if todo else ''), base + '?' + done.urlencode())


def todo_count_for_list(user, filters):
    """Lo mismo que cuenta la pestaña «Por hacer» del listado sin fechas en la URL: pendientes y
    atrasados del año en curso, más los atrasados de antes (el listado los enseña siempre)."""
    today = date.today()
    qs = Treatment.ownership_objects.get_queryset_for_user(user).filter(
        Q(date__year=today.year) | Q(finish_date__isnull=True, date__lt=today),
        status__in=TreatmentListView.TODO_STATUSES,
    )
    if filters.get('field'):
        qs = qs.filter(field_id__in=filters['field'])
    if filters.get('type'):
        qs = qs.filter(type__in=filters['type'])
    if filters.get('product_types'):
        qs = qs.filter(products__product_type_id__in=filters['product_types'])
    if filters.get('products'):
        qs = qs.filter(products__id__in=filters['products'])
    return qs.order_by().distinct().count()


class TreatmentByFieldView(BaseSecureViewMixin, TemplateView):
    """Últimos tratamientos hechos de cada parcela, en filas para compararlas.

    Con varias parcelas los tratamientos van por tandas (araña, fungicida…): poniendo
    las parcelas una debajo de otra se ve cuál va por delante o si se ha cambiado el orden.
    No se clasifican tandas; los parecidos (productos y nombre) se pintan del mismo color
    para que salten a la vista (ver `farm.treatment_similarity`). Solo cuentan los hechos
    (con fecha de finalización, no por `status`, que puede estar desfasado).

    Filtros (mismos nombres de parámetro que el listado): parcela, tipo, tipo de producto,
    producto y periodo. El periodo va sobre la fecha de finalización y los «últimos N» se
    cuentan dentro de él. Las parcelas filtradas por producto siguen saliendo aunque no
    tengan ninguno: que una parcela no tenga la pasada también es información.
    """
    template_name = 'farm/treatments/treatment_by_field.html'
    LIMIT_CHOICES = (3, 5, 10)
    DEFAULT_LIMIT = 5

    @staticmethod
    def _is_id(value):
        # isdigit() acepta «²» y números enormes que no caben en un entero de la BD
        return value.isascii() and value.isdigit() and len(value) <= 9

    def _limit(self):
        # Se devuelve la constante, no el valor del GET: N solo puede ser una de las opciones
        value = self.request.GET.get('n', '')
        return next((n for n in self.LIMIT_CHOICES if str(n) == value), self.DEFAULT_LIMIT)

    def _ids(self, name, valid):
        """Ids del GET que existen en las opciones (de la organización), sin repetir."""
        return [v for v in dict.fromkeys(self.request.GET.getlist(name)) if self._is_id(v) and v in valid]

    def _date(self, name):
        value = self.request.GET.get(name, '')
        try:
            return date.fromisoformat(value) if value else None
        except ValueError:
            return None

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        limit = self._limit()
        user = self.request.user
        all_fields = list(Field.ownership_objects.get_queryset_for_user(user))
        options = {
            'field': [(str(x.id), x.name) for x in all_fields],
            'type': list(Treatment.TYPE_CHOICES),
            'product_types': [(str(x.id), x.name)
                              for x in ProductType.ownership_objects.get_queryset_for_user(user)],
            'products': [(str(x.id), x.name)
                         for x in Product.ownership_objects.get_queryset_for_user(user).order_by('name')],
        }
        f = {
            name: self._ids(name, {v for v, _ in options[name]}) for name in ('field', 'product_types', 'products')
        }
        f['type'] = [t for t in dict.fromkeys(self.request.GET.getlist('type')) if t in dict(options['type'])]
        date_from, date_to = self._date('date_from'), self._date('date_to')
        if date_from and date_to and date_from > date_to:  # puestas al revés: se entiende el rango igual
            date_from, date_to = date_to, date_from

        history = field_history(user, all_fields, limit, f, date_from, date_to)

        # Enlaces del selector N: conservan los filtros
        params = self.request.GET.copy()
        params.pop('n', None)
        filter_qs = params.urlencode()
        panel_count = (len(f['field']) + len(f['type']) + len(f['product_types']) + len(f['products'])
                       + (1 if date_from or date_to else 0))

        todo_url, done_url = list_urls(f, date_from, date_to)

        context.update({
            'status_tab': 'by_field',
            'todo_url': todo_url,
            'done_url': done_url,
            'by_field_url': '?' + self.request.GET.urlencode(),
            'todo_count': todo_count_for_list(user, f),
            **history,
            'limit_choices': self.LIMIT_CHOICES,
            'has_fields': bool(all_fields),
            'filter_qs': filter_qs,
            'panel_filter_count': panel_count,
            'advanced_count': len(f['product_types']) + len(f['products']),
            'selected': f,
            'date_from': date_from.isoformat() if date_from else '',
            'date_to': date_to.isoformat() if date_to else '',
            'options': options,
        })
        return context
