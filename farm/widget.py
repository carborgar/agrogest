"""Datos del widget del iPhone (Scriptable): un resumen pequeño de lo que enseña Inicio.

Mismos criterios que Inicio para que el widget nunca diga otra cosa:
  - Grupos por fechas y no por `status` (puede estar desfasado): atrasados, próximos 7 días y
    del día 8 al 15 (`Treatment.UPCOMING_DAYS`).
  - «Producto que vas a necesitar»: atrasados + próximos 7 días, con `get_shopping_list`.
  - Ventanas para tratar: horas con `level == 'ok'` (umbrales de weather/treatment_rules.py).
El widget pide solo las secciones que pinta (`sections`): el tiempo puede tardar si hay que ir a AEMET.
"""
from datetime import timedelta

from django.urls import reverse

from farm.models import Field, Treatment
from farm.services import get_shopping_list
from farm.timeutils import local_now, local_today
from farm.views.dashboard_views import FieldDashboardView
from weather.availability import forecast_available

SECTIONS = ('treatments', 'products', 'weather')
TREATMENTS_LIMIT = 8    # el widget grande cabe unos 6; algo de margen para el pequeño y el mediano
RECENT_LIMIT = 3
PRODUCTS_LIMIT = 10
WEATHER_BUDGET = 6      # segundos para AEMET: iOS corta el widget si tarda demasiado
FORECAST_HOURS = 6      # próximas horas que se mandan para el widget grande


def _num(value, digits=2):
    return None if value is None else round(float(value), digits)


def _group(day, today, soon_limit):
    if day < today:
        return 'overdue'
    return 'soon' if day <= soon_limit else 'later'


def _loads(treatment):
    info = treatment.calculate_machine_loads()
    if not info:
        return None
    return info['full_loads'] + (1 if info['partial_load'] else 0)


def _treatments(request, fields, today):
    soon_limit = today + timedelta(days=FieldDashboardView.soon_days)
    upcoming_limit = today + timedelta(days=Treatment.UPCOMING_DAYS)
    todo = (
        Treatment.objects.filter(field__in=fields, finish_date__isnull=True, date__lte=upcoming_limit)
        .select_related('field', 'machine')
        .prefetch_related('treatmentproduct_set__product')
        .order_by('date', 'name')
    )
    counts = {
        'overdue': todo.filter(date__lt=today).count(),
        'soon': todo.filter(date__gte=today, date__lte=soon_limit).count(),
        'later': todo.filter(date__gt=soon_limit).count(),
    }
    items = []
    for t in todo[:TREATMENTS_LIMIT]:
        products = [tp.product.name for tp in t.treatmentproduct_set.all()]
        items.append({
            'id': t.id,
            'name': t.name,
            'type': t.type,
            'type_label': t.get_type_display(),
            'date': t.date.isoformat(),
            'days': (t.date - today).days,   # negativo: días de retraso
            'group': _group(t.date, today, soon_limit),
            'field': t.field.name,
            'area': _num(t.effective_area),
            'products': products,
            'loads': _loads(t),
            'url': request.build_absolute_uri(reverse('treatment-detail', args=[t.id])),
        })
    recent = (
        Treatment.objects.filter(field__in=fields, finish_date__gte=today - timedelta(days=7),
                                 finish_date__lte=today)
        .select_related('field').order_by('-finish_date', '-update_timestamp', 'name')[:RECENT_LIMIT]
    )
    list_url = reverse('treatment-list')
    return {
        'counts': counts,
        'items': items,
        'recent': [{'id': t.id, 'name': t.name, 'field': t.field.name,
                    'finish_date': t.finish_date.isoformat()} for t in recent],
        'url': request.build_absolute_uri(list_url),
        'overdue_url': request.build_absolute_uri(f'{list_url}?status=delayed'),
    }


def _products(request, fields, today):
    soon_limit = today + timedelta(days=FieldDashboardView.soon_days)
    ids = list(Treatment.objects.filter(field__in=fields, finish_date__isnull=True, date__lte=soon_limit)
               .values_list('id', flat=True))
    # get_shopping_list ignora un filtro vacío y devolvería todos los pendientes
    rows = get_shopping_list(request.user, treatment_ids=ids) if ids else []
    rows = sorted(rows, key=lambda p: (-p['treatment_count'], p['product_name']))
    return {
        'total': len(rows),
        'items': [{
            'name': p['product_name'],
            'type': p['product_type'],
            'dose': _num(p['total_dose']),
            'unit': p['unit'],
            'price': _num(p['total_price']),
            'treatments': p['treatment_count'],
            'fields': len(p['fields']),
        } for p in rows[:PRODUCTS_LIMIT]],
        # Sin `?treatment=` Preparar productos preselecciona lo mismo: atrasados + próximos 7 días
        'url': request.build_absolute_uri(reverse('treatment-shopping-list')),
    }


def ok_windows(hours):
    """Tramos de horas seguidas aptas para tratar: [{'from': 15, 'to': 19}] = de 15:00 a 19:00.

    Igual que `okWindows` de static/js/weather.js (Inicio y El Tiempo).
    """
    windows, current = [], None
    for h in hours:
        hour = int(h['hour'][:2])
        if h.get('level') == 'ok' and current and hour == current['to']:
            current['to'] = hour + 1
        elif h.get('level') == 'ok':
            current = {'from': hour, 'to': hour + 1}
            windows.append(current)
        else:
            current = None
    return windows


def _day(day, now):
    """Resumen de un día; las horas de hoy, solo las que quedan."""
    hours = day.get('hours') or []
    if day['date'] == now.date().isoformat():
        hours = [h for h in hours if int(h['hour'][:2]) >= now.hour]
    known = any(h.get('level') for h in hours)
    return {
        'date': day['date'],
        'label': day.get('label'),
        'min_temp': day.get('min_temp'),
        'max_temp': day.get('max_temp'),
        'rain_prob': day.get('max_precipitation_probability'),
        'wind': day.get('max_wind_speed'),
        'level': day.get('level'),
        'icon': day.get('icon'),
        'sky': day.get('label_weather'),
        # Sin horas con datos no se sabe si quedan horas buenas: None, no una lista vacía
        'windows': ok_windows(hours) if known else None,
        'hours': [{
            'hour': h['hour'][:5], 'temp': h.get('temperature'), 'wind': h.get('wind_speed'),
            'rain_prob': h.get('precipitation_probability'), 'level': h.get('level'), 'icon': h.get('icon'),
        } for h in hours[:FORECAST_HOURS]],
    }


def _weather(request, fields):
    if not forecast_available(fields):
        return {'available': False}
    from weather.services import get_weather_summary

    summary = get_weather_summary(fields.exclude(geometry='').order_by('name'), budget=WEATHER_BUDGET)
    munis = summary['municipalities']
    if not munis:
        reason = summary['errors'][0]['reason'] if summary['errors'] else 'Sin previsión'
        return {'available': True, 'error': reason}
    muni = munis[0]   # el de más parcelas (ya vienen ordenados así)
    now = local_now()   # AEMET da las horas en hora de España; TIME_ZONE es UTC
    days = [_day(d, now) for d in muni['daily'] if d['date'] >= now.date().isoformat()][:2]
    return {
        'available': True,
        'municipality': muni['name'],
        'fields': len(muni['fields']),
        'other_municipalities': len(munis) - 1,
        'updated_at': muni['updated_at'],
        'stale': muni['stale'],
        'days': days,
        'url': request.build_absolute_uri(reverse('weather-overview')),
    }


def build_payload(request, sections=SECTIONS):
    """JSON del widget con las secciones pedidas (`treatments`, `products`, `weather`)."""
    fields = Field.ownership_objects.get_queryset_for_user(request.user)
    today = local_today()
    payload = {
        'version': 1,
        'generated_at': local_now().isoformat(),
        'user': request.user.first_name or request.user.username,
        'home_url': request.build_absolute_uri(reverse('field_list')),
    }
    if 'treatments' in sections:
        payload['treatments'] = _treatments(request, fields, today)
    if 'products' in sections:
        payload['products'] = _products(request, fields, today)
    if 'weather' in sections:
        payload['weather'] = _weather(request, fields)
    return payload
