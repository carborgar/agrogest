"""API del widget del iPhone: token, secciones y mismos criterios que Inicio."""
from datetime import date, timedelta
from unittest.mock import patch

import pytest
from django.test import override_settings
from django.urls import reverse

from accounts.models import User, WidgetToken
from farm.models import Product
from farm.tests.factories import *
from farm.widget import ok_windows

URL = '/api/widget/'


def _days(n):
    return date.today() + timedelta(days=n)


@pytest.fixture
def setup(client):
    org = OrganizationFactory()
    user = User.objects.create_user(username='widget', password='pass', organization=org)
    raw = WidgetToken.issue(user)
    field = FieldFactory(organization=org, name='La Cartuja')
    machine = MachineFactory(organization=org)
    return client, org, user, raw, field, machine


def _get(client, raw, **params):
    return client.get(URL, params, HTTP_AUTHORIZATION=f'Bearer {raw}')


def _spray(org, field, machine, **kwargs):
    return SprayingTreatmentFactory(organization=org, field=field, machine=machine, **kwargs)


@pytest.mark.django_db
class TestAuth:
    def test_url(self):
        assert reverse('api-widget') == URL

    def test_sin_token_401(self, client):
        response = client.get(URL)
        assert response.status_code == 401
        assert 'Token' in response.json()['error']

    @pytest.mark.parametrize('header', ['Bearer agw_noexiste', 'Token agw_x', 'Bearer ', 'agw_x'])
    def test_token_invalido_401(self, setup, header):
        client, *_ = setup
        assert client.get(URL, HTTP_AUTHORIZATION=header).status_code == 401

    def test_la_sesion_no_basta(self, setup):
        """El endpoint es solo para el widget: estar logueado en el navegador no da acceso."""
        client, org, user, *_ = setup
        client.force_login(user)
        assert client.get(URL).status_code == 401

    def test_usuario_inactivo_401(self, setup):
        client, org, user, raw, *_ = setup
        user.is_active = False
        user.save()
        assert _get(client, raw).status_code == 401

    def test_regenerar_invalida_el_anterior(self, setup):
        client, org, user, raw, *_ = setup
        new = WidgetToken.issue(user)
        assert _get(client, raw).status_code == 401
        assert _get(client, new).status_code == 200
        assert WidgetToken.objects.filter(user=user).count() == 1

    def test_solo_se_guarda_el_hash(self, setup):
        client, org, user, raw, *_ = setup
        token = WidgetToken.objects.get(user=user)
        assert raw not in (token.key_hash, token.hint) and token.hint == raw[-4:]
        assert raw.startswith('agw_')

    def test_marca_el_ultimo_uso(self, setup):
        client, org, user, raw, *_ = setup
        _get(client, raw)
        assert WidgetToken.objects.get(user=user).last_used_at is not None

    def test_solo_get(self, setup):
        client, org, user, raw, *_ = setup
        assert client.post(URL, HTTP_AUTHORIZATION=f'Bearer {raw}').status_code == 405

    def test_no_se_cachea(self, setup):
        client, org, user, raw, *_ = setup
        assert _get(client, raw)['Cache-Control'] == 'no-store'


@pytest.mark.django_db
class TestSections:
    def test_todas_por_defecto(self, setup):
        client, org, user, raw, *_ = setup
        data = _get(client, raw).json()
        assert {'treatments', 'products', 'weather'} <= set(data)
        assert data['version'] == 1 and data['home_url'].endswith(reverse('field_list'))

    def test_solo_las_pedidas(self, setup):
        client, org, user, raw, *_ = setup
        data = _get(client, raw, sections='products').json()
        assert 'products' in data and 'treatments' not in data and 'weather' not in data

    def test_seccion_desconocida_400(self, setup):
        client, org, user, raw, *_ = setup
        assert _get(client, raw, sections='treatments,nada').status_code == 400


@pytest.mark.django_db
class TestTreatments:
    def test_grupos_por_fecha_como_inicio(self, setup):
        client, org, user, raw, field, machine = setup
        _spray(org, field, machine, date=_days(-3), name='Cobre')
        _spray(org, field, machine, date=_days(0), name='Azufre')
        _spray(org, field, machine, date=_days(7), name='Hierro')
        _spray(org, field, machine, date=_days(10), name='Zinc')
        _spray(org, field, machine, date=_days(20), name='Fuera')                 # > 15 días
        _spray(org, field, machine, date=_days(-1), finish_date=_days(-1), name='Hecho')

        tr = _get(client, raw, sections='treatments').json()['treatments']

        assert tr['counts'] == {'overdue': 1, 'soon': 2, 'later': 1}
        assert [(t['name'], t['group'], t['days']) for t in tr['items']] == [
            ('Cobre', 'overdue', -3), ('Azufre', 'soon', 0), ('Hierro', 'soon', 7), ('Zinc', 'later', 10)]
        assert [r['name'] for r in tr['recent']] == ['Hecho']
        first = tr['items'][0]
        assert first['field'] == 'La Cartuja'
        assert first['url'].endswith(reverse('treatment-detail', args=[first['id']]))
        assert tr['overdue_url'].endswith('?status=delayed')

    def test_status_desfasado_no_cuenta(self, setup):
        """Un pendiente con fecha pasada es atrasado aunque `status` siga en pending."""
        client, org, user, raw, field, machine = setup
        t = _spray(org, field, machine, date=_days(2))
        type(t).objects.filter(pk=t.pk).update(date=_days(-2), status='pending')

        counts = _get(client, raw, sections='treatments').json()['treatments']['counts']
        assert counts['overdue'] == 1

    def test_no_ve_otras_organizaciones(self, setup):
        client, org, user, raw, field, machine = setup
        other = OrganizationFactory(name="Org ajena")
        _spray(other, FieldFactory(organization=other), MachineFactory(organization=other), date=_days(-1))

        tr = _get(client, raw, sections='treatments').json()['treatments']
        assert tr['counts'] == {'overdue': 0, 'soon': 0, 'later': 0} and tr['items'] == []

    def test_limite_de_filas(self, setup):
        client, org, user, raw, field, machine = setup
        for i in range(12):
            _spray(org, field, machine, date=_days(1), name=f'T{i:02}')
        tr = _get(client, raw, sections='treatments').json()['treatments']
        assert len(tr['items']) == 8 and tr['counts']['soon'] == 12


@pytest.mark.django_db
class TestProducts:
    def _with_product(self, org, field, machine, name, **kwargs):
        t = _spray(org, field, machine, **kwargs)
        product = Product.objects.filter(organization=org, name=name).first() or \
            SprayingProductFactory(organization=org, name=name)
        TreatmentProductFactory(treatment=t, product=product, organization=org)
        return t

    def test_atrasados_y_proximos_7_dias(self, setup):
        client, org, user, raw, field, machine = setup
        late = self._with_product(org, field, machine, 'COBRE', date=_days(-2))
        soon = self._with_product(org, field, machine, 'COBRE', date=_days(5))
        self._with_product(org, field, machine, 'AZUFRE', date=_days(10))

        pr = _get(client, raw, sections='products').json()['products']

        expected = sum(tp.total_dose for t in (late, soon) for tp in t.treatmentproduct_set.all())
        assert pr['total'] == 1
        assert pr['items'][0]['name'] == 'COBRE' and pr['items'][0]['treatments'] == 2
        assert pr['items'][0]['dose'] == round(float(expected), 2)
        assert pr['url'].endswith(reverse('treatment-shopping-list'))

    def test_sin_urgentes_no_lista_todo(self, setup):
        client, org, user, raw, field, machine = setup
        self._with_product(org, field, machine, 'AZUFRE', date=_days(10))
        assert _get(client, raw, sections='products').json()['products'] == {
            'total': 0, 'items': [], 'url': 'http://testserver' + reverse('treatment-shopping-list')}


GEOMETRY = '{"type": "Polygon", "coordinates": [[[-0.4, 39.4], [-0.39, 39.4], [-0.39, 39.41], [-0.4, 39.4]]]}'


def _hour(day, h, level):
    return {'date': day, 'hour': f'{h:02}:00', 'level': level, 'temperature': 18, 'wind_speed': 8,
            'precipitation_probability': 0, 'icon': 'fa-sun'}


@pytest.mark.django_db
class TestWeather:
    def test_no_disponible_sin_parcelas_con_contorno(self, setup):
        client, org, user, raw, *_ = setup
        with patch('weather.availability.is_enabled', return_value=True), override_settings(AEMET_API_KEY='k'):
            assert _get(client, raw, sections='weather').json()['weather'] == {'available': False}

    def test_ventanas_de_hoy_y_manana(self, setup):
        client, org, user, raw, field, machine = setup
        FieldFactory(organization=org, geometry=GEOMETRY)
        from farm.timeutils import local_now
        now = local_now()
        today, tomorrow = now.date().isoformat(), (now.date() + timedelta(days=1)).isoformat()
        summary = {'municipalities': [{
            'name': 'Alcalá del Río', 'fields': [{'id': 1, 'name': 'x'}], 'updated_at': now.isoformat(), 'stale': False,
            'daily': [
                {'date': today, 'label': 'Hoy', 'max_temp': 20, 'min_temp': 8, 'level': 'ok', 'icon': 'fa-sun',
                 'hours': [_hour(today, h, 'ok') for h in range(24)]},
                {'date': tomorrow, 'label': 'Mañana', 'hours': [_hour(tomorrow, 9, 'bad'), _hour(tomorrow, 10, 'ok'),
                                                                 _hour(tomorrow, 11, 'ok')]},
            ]}], 'errors': []}
        with patch('weather.availability.is_enabled', return_value=True), override_settings(AEMET_API_KEY='k'), \
                patch('weather.services.get_weather_summary', return_value=summary) as get:
            wx = _get(client, raw, sections='weather').json()['weather']

        assert get.call_args.kwargs['budget'] < 12   # el widget no espera tanto como Inicio
        assert wx['municipality'] == 'Alcalá del Río'
        assert wx['days'][0]['windows'] == [{'from': now.hour, 'to': 24}]   # solo las horas que quedan
        assert wx['days'][1]['windows'] == [{'from': 10, 'to': 12}]
        assert len(wx['days'][0]['hours']) <= 6

    def test_error_de_aemet(self, setup):
        client, org, user, raw, *_ = setup
        FieldFactory(organization=org, geometry=GEOMETRY)
        summary = {'municipalities': [], 'errors': [{'reason': 'AEMET no responde.', 'fields': ['x']}]}
        with patch('weather.availability.is_enabled', return_value=True), override_settings(AEMET_API_KEY='k'), \
                patch('weather.services.get_weather_summary', return_value=summary):
            wx = _get(client, raw, sections='weather').json()['weather']
        assert wx == {'available': True, 'error': 'AEMET no responde.'}


def test_ok_windows():
    hours = [{'hour': f'{h:02}:00', 'level': lv} for h, lv in
             [(8, 'bad'), (9, 'ok'), (10, 'ok'), (11, 'warn'), (12, 'ok'), (14, 'ok')]]
    assert ok_windows(hours) == [{'from': 9, 'to': 11}, {'from': 12, 'to': 13}, {'from': 14, 'to': 15}]


def test_sin_horas_con_datos_no_afirma_nada():
    from django.utils import timezone

    from farm.widget import _day
    now = timezone.localtime()
    day = {'date': (now.date() + timedelta(days=1)).isoformat(), 'hours': [{'hour': '10:00', 'level': None}]}
    assert _day(day, now)['windows'] is None


def test_local_now_es_hora_de_espana():
    """TIME_ZONE es UTC: a las 23:30 UTC de invierno en España ya es el día siguiente."""
    from datetime import datetime, timezone as dt_tz

    from farm.timeutils import local_now, local_today
    with patch('django.utils.timezone.now', return_value=datetime(2026, 12, 15, 23, 30, tzinfo=dt_tz.utc)):
        now = local_now()
        assert (now.date().isoformat(), now.hour) == ('2026-12-16', 0)
        assert local_today().isoformat() == '2026-12-16'


@pytest.mark.django_db
def test_horas_de_hoy_en_hora_de_espana(setup):
    """A las 08:30 UTC (09:30 en España) no se cuentan las 8 como horas que quedan."""
    from datetime import datetime, timezone as dt_tz
    from zoneinfo import ZoneInfo

    client, org, user, raw, field, machine = setup
    FieldFactory(organization=org, geometry=GEOMETRY)
    now = datetime(2026, 12, 15, 8, 30, tzinfo=dt_tz.utc).astimezone(ZoneInfo('Europe/Madrid'))
    day = now.date().isoformat()
    summary = {'municipalities': [{
        'name': 'Alcalá del Río', 'fields': [{'id': 1, 'name': 'x'}], 'updated_at': now.isoformat(), 'stale': False,
        'daily': [{'date': day, 'hours': [_hour(day, h, 'ok') for h in range(8, 13)]}]}], 'errors': []}
    with patch('weather.availability.is_enabled', return_value=True), override_settings(AEMET_API_KEY='k'), \
            patch('weather.services.get_weather_summary', return_value=summary), \
            patch('farm.widget.local_now', return_value=now):
        wx = _get(client, raw, sections='weather').json()['weather']
    assert wx['days'][0]['windows'] == [{'from': 9, 'to': 13}]
