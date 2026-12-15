from datetime import date, datetime, timedelta
from decimal import Decimal

from django.db.models import Sum
from django.db.models.functions import Coalesce
from django.http import JsonResponse
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_GET, require_POST

from accounts.widget_auth import widget_token_required
from core.decorators import api_login_required

from .models import Field, Machine, Product, Treatment, TreatmentProduct


def _fmt_dose(value):
    """Formatea un Decimal de dosis eliminando ceros finales innecesarios."""
    if value is None:
        return None
    return f"{value:.4f}".rstrip('0').rstrip('.')


def _effective_status(treatment):
    """Estado calculado por fechas: el campo `status` solo se actualiza al guardar
    (o con el comando update_delayed_treatments), así que puede estar desfasado."""
    if treatment.finish_date:
        return Treatment.STATUS_COMPLETED
    if treatment.date < date.today():
        return Treatment.STATUS_DELAYED
    return Treatment.STATUS_PENDING


def get_fields(request):
    fields = Field.ownership_objects.get_queryset_for_user(request.user)
    fields_data = [
        {
            'id': field.id,
            'name': field.name,
            'area': field.area,
            'crop': field.crop
        }
        for field in fields
    ]
    return JsonResponse(fields_data, safe=False)


def get_machines(request):
    machines = Machine.ownership_objects.get_queryset_for_user(request.user)
    machines_data = [
        {
            'id': machine.id,
            'name': machine.name,
            'type': machine.type,
            'capacity': machine.capacity
        }
        for machine in machines
    ]
    return JsonResponse(machines_data, safe=False)


def get_products(request, application_type):
    products = Product.ownership_objects.get_queryset_for_user(request.user)
    products = [p for p in products if p.supports_application_type(application_type)]

    products_data = [
        {
            'id': product.id,
            'name': product.name,
            'dose': _fmt_dose(product.get_dose(application_type)),
            'dose_type': product.get_dose_type(application_type),
            'dose_type_display': product.get_dose_type_name(application_type),
            'price': float(product.price),

        }
        for product in products
    ]
    return JsonResponse(products_data, safe=False)


@api_login_required
def get_calendar_treatments(request):
    """
    API para obtener tratamientos para el calendario.
    Cada tratamiento se sitúa en su fecha efectiva (finalización si está completado,
    prevista si no), que es también la que se filtra por rango.
    """
    start_date = parse_date(request.GET.get('start') or '')
    end_date = parse_date(request.GET.get('end') or '')  # exclusivo, como FullCalendar
    field_ids = request.GET.get('fields', '')
    treatment_types = request.GET.get('types', '')
    statuses = [s for s in request.GET.get('statuses', '').split(',') if s]

    treatments = (
        Treatment.ownership_objects.get_queryset_for_user(request.user)
        .select_related('field')
        .annotate(effective_date=Coalesce('finish_date', 'date'))
    )

    if start_date:
        treatments = treatments.filter(effective_date__gte=start_date)
    if end_date:
        treatments = treatments.filter(effective_date__lt=end_date)

    if field_ids and field_ids != 'all':
        field_id_list = [int(i) for i in field_ids.split(',') if i.isdigit()]
        if field_id_list:
            treatments = treatments.filter(field_id__in=field_id_list)

    if treatment_types:
        type_list = treatment_types.split(',')
        if type_list:
            treatments = treatments.filter(type__in=type_list)

    type_labels = dict(Treatment.TYPE_CHOICES)
    status_labels = dict(Treatment.STATUS_CHOICES)
    result = []
    for t in treatments:
        status = _effective_status(t)
        if statuses and status not in statuses:
            continue
        result.append({
            'id': t.id,
            'name': t.name,
            'date': t.effective_date.isoformat(),
            'planned_date': t.date.isoformat(),
            'finish_date': t.finish_date.isoformat() if t.finish_date else None,
            'status': status,
            'status_display': status_labels[status],
            'type': t.type,
            'type_display': type_labels.get(t.type, ''),
            'field_name': t.field.name,
            'editable': True,
        })

    return JsonResponse(result, safe=False)


@require_POST
@api_login_required
def move_treatment(request, treatment_id):
    """Reprograma un tratamiento desde el calendario: cambia la fecha prevista si no está
    completado y la fecha de finalización si lo está."""
    treatment = (Treatment.ownership_objects.get_queryset_for_user(request.user)
                 .filter(pk=treatment_id).first())
    if treatment is None:
        return JsonResponse({'error': 'Tratamiento no encontrado'}, status=404)

    new_date = parse_date(request.POST.get('date') or '')
    if new_date is None:
        return JsonResponse({'error': 'Fecha no válida'}, status=400)

    if treatment.finish_date:
        treatment.finish_date = new_date
    else:
        treatment.date = new_date
    treatment.save()
    return JsonResponse({
        'success': True,
        'date': (treatment.finish_date or treatment.date).isoformat(),
        'status': _effective_status(treatment),
    })


@api_login_required
def treatment_detail(request, treatment_id):
    try:
        treatment = (Treatment.ownership_objects.get_queryset_for_user(request.user).select_related('field', 'machine')
                     .prefetch_related('treatmentproduct_set')
                     .get(id=treatment_id))
        products = treatment.treatmentproduct_set.select_related('product')
        loads = treatment.calculate_machine_loads()  # None si no es pulverización o faltan datos
        status = _effective_status(treatment)

        def per_load(tp):
            if not loads:
                return None, None
            full = tp.get_dose_per_load()
            partial = treatment.calculate_product_for_partial_load(tp) if loads['partial_load'] else None
            return full, partial

        return JsonResponse({
            'id': treatment.id,
            'name': treatment.name,
            'date': treatment.date.isoformat(),
            'finish_date': treatment.finish_date.isoformat() if treatment.finish_date else None,
            'status': status,
            'status_display': dict(Treatment.STATUS_CHOICES)[status],
            'can_finish': status != Treatment.STATUS_COMPLETED,
            'type': treatment.type,
            'type_display': dict(Treatment.TYPE_CHOICES).get(treatment.type, ''),
            'field': treatment.field_id,
            'field_name': treatment.field.name,
            'field_area': treatment.effective_area,
            'field_crop': treatment.field.crop,
            'machine_name': str(treatment.machine) if treatment.machine else None,
            'machine_capacity': treatment.machine.capacity if treatment.machine else None,
            'loads': loads,
            'water_per_ha': treatment.water_per_ha,
            'real_water_per_ha': treatment.real_water_per_ha,
            'products': [
                {
                    'id': tp.product.id,
                    'name': tp.product.name,
                    'dose': _fmt_dose(tp.dose),
                    'dose_type': tp.dose_type,
                    'dose_type_display': dict(tp.product.ALL_DOSE_TYPE_CHOICES).get(tp.dose_type, ''),
                    'total_dose': _fmt_dose(tp.total_dose),
                    'total_dose_unit': tp.total_dose_unit,
                    'dose_per_load': _fmt_dose(per_load(tp)[0]),
                    'dose_partial_load': _fmt_dose(per_load(tp)[1]),
                } for tp in products
            ]
        })

    except Treatment.DoesNotExist:
        return JsonResponse({'error': 'Tratamiento no encontrado'}, status=404)


def _parse_date_param(value):
    """Fecha ISO de un parámetro GET; None si falta o no es válida (antes, una fecha mala daba un 500)."""
    try:
        return parse_date(value) if value else None
    except ValueError:
        return None


@api_login_required
def field_costs_data(request):
    # Por defecto, el último año; «all=1» (pestaña «Todos») no limita por fechas
    end_date = datetime.now().date()
    start_date = end_date - timedelta(days=365)

    if request.GET.get('all'):
        start_date, end_date = date.min, date.max
    else:
        start_date = _parse_date_param(request.GET.get('date_from')) or start_date
        end_date = _parse_date_param(request.GET.get('date_to')) or end_date

    # Obtener IDs de campos específicos o todos (los que no son números se ignoran)
    field_ids = [i for i in request.GET.getlist('field_ids') if i.isascii() and i.isdigit() and len(i) < 10]
    fields = Field.ownership_objects.get_queryset_for_user(request.user)
    if field_ids:
        fields = fields.filter(id__in=field_ids)

    # Datos de costes por parcela
    field_costs = []
    total_area = 0
    total_cost = 0

    for field in fields:
        # Obtener desglose por tipo de producto y productos individuales
        field_products = get_field_product_breakdown(request.user, field, start_date, end_date)

        # Calcular coste total sumando los totales de los productos
        # (evita una consulta adicional)
        field_total_cost = sum(product_type['total'] for product_type in field_products)

        # Calcular coste por hectárea
        cost_per_ha = Decimal(field_total_cost) / Decimal(field.area) if field.area > 0 else 0

        # Actualizar totales
        total_area += field.area
        total_cost += field_total_cost

        field_costs.append({
            'id': field.id,
            'name': field.name,
            'total_cost': float(field_total_cost),
            'cost_per_ha': float(cost_per_ha),
            'product_breakdown': field_products,
            'area': field.area
        })

    # Obtener desglose general por tipo de producto para todas las parcelas
    # Solo si tenemos múltiples campos
    if len(fields) > 1:
        general_product_breakdown = get_field_product_breakdown(request.user, fields, start_date, end_date)
    else:
        # Si solo hay un campo, reutilizamos su desglose de productos
        general_product_breakdown = field_costs[0]['product_breakdown'] if field_costs else []

    no_price_products = get_no_price_products(request.user, fields, start_date, end_date)

    return JsonResponse({
        'fields': field_costs,
        'total_area': total_area,
        'total_cost': float(total_cost),
        'cost_per_ha': float(total_cost / total_area) if total_area > 0 else 0,
        'product_breakdown': general_product_breakdown,
        'no_price_products': no_price_products,
    })


def get_field_product_breakdown(user, fields_or_field, start_date, end_date):
    # Preparar filtro de parcelas
    if hasattr(fields_or_field, '__iter__') and not isinstance(fields_or_field, Field):
        # Es una colección de parcelas
        fields_filter = {'treatment__field__in': fields_or_field}
    else:
        # Es una parcela individual
        fields_filter = {'treatment__field': fields_or_field}

    # Obtener todos los productos agrupados por tipo
    product_query = TreatmentProduct.ownership_objects.get_queryset_for_user(user).filter(
        treatment__date__gte=start_date,
        treatment__date__lte=end_date,
        **fields_filter
    ).select_related('product', 'product__product_type')

    # Obtener el coste total para calcular porcentajes
    total_cost = product_query.aggregate(total=Sum('total_price'))['total'] or Decimal('0')

    # Agrupar productos por tipo
    product_types = {}
    for product in product_query:
        type_name = product.product.product_type.name if product.product.product_type else 'Sin categoría'

        if type_name not in product_types:
            product_types[type_name] = {
                'type_name': type_name,
                'total': Decimal('0'),
                'products': {}
            }

        # Actualizar total del tipo
        product_types[type_name]['total'] += product.total_price

        # Agrupar por producto
        product_name = product.product.name
        if product_name not in product_types[type_name]['products']:
            product_types[type_name]['products'][product_name] = {
                'name': product_name,
                'unit': product.total_dose_unit,
                'total': Decimal('0'),
                'quantity': Decimal('0')
            }

        # Actualizar totales del producto
        product_types[type_name]['products'][product_name]['total'] += product.total_price
        product_types[type_name]['products'][product_name]['quantity'] += product.total_dose or Decimal('0')

    # Convertir a lista y calcular porcentajes
    breakdown = []
    for type_name, type_data in product_types.items():
        type_total = type_data['total']
        type_percentage = (type_total / total_cost * 100) if total_cost else 0

        # Convertir productos de diccionario a lista
        products_list = list(type_data['products'].values())

        # Calcular porcentajes para cada producto (relativo al tipo)
        for product in products_list:
            product['percentage'] = float((product['total'] / type_total * 100) if type_total else 0)
            product['total'] = float(product['total'])
            product['quantity'] = float(product['quantity'])

        # Ordenar productos por total (descendente)
        products_list.sort(key=lambda x: x['total'], reverse=True)

        breakdown.append({
            'type_name': type_name,
            'total': float(type_total),
            'percentage': float(type_percentage),
            'products': products_list
        })

    # Ordenar tipos por total (descendente)
    breakdown.sort(key=lambda x: x['total'], reverse=True)

    return breakdown


def get_no_price_products(user, fields, start_date, end_date):
    """
    Devuelve la lista de productos sin precio (unit_price == 0) que aparecen en los
    tratamientos del rango de fechas, junto con cuántos tratamientos y parcelas les afectan.
    """
    queryset = (
        TreatmentProduct.ownership_objects
        .get_queryset_for_user(user)
        .filter(
            treatment__date__gte=start_date,
            treatment__date__lte=end_date,
            treatment__field__in=fields,
            unit_price=0,
        )
        .select_related('product', 'treatment', 'treatment__field')
    )

    aggregated = {}
    for tp in queryset:
        pid = tp.product_id
        if pid not in aggregated:
            aggregated[pid] = {
                'name': tp.product.name,
                'treatments': set(),
                'fields': set(),
            }
        aggregated[pid]['treatments'].add(tp.treatment_id)
        aggregated[pid]['fields'].add(tp.treatment.field.name)

    result = [
        {
            'name': data['name'],
            'treatment_count': len(data['treatments']),
            'fields': sorted(data['fields']),
        }
        for data in aggregated.values()
    ]
    result.sort(key=lambda x: x['name'])
    return result


@require_GET
@widget_token_required
def widget_data(request):
    """
    Datos del widget del iPhone (Scriptable). Autenticación: `Authorization: Bearer agw_…`.
    GET /api/widget/?sections=treatments,products,weather (sin `sections`, todas).
    """
    from farm.widget import SECTIONS, build_payload

    asked = [s.strip() for s in request.GET.get('sections', '').split(',') if s.strip()]
    unknown = [s for s in asked if s not in SECTIONS]
    if unknown:
        return JsonResponse({'error': f"Sección desconocida: {', '.join(unknown)}"}, status=400)
    response = JsonResponse(build_payload(request, asked or SECTIONS))
    response['Cache-Control'] = 'no-store'   # datos de un usuario: ningún proxy debe guardarlos
    return response
