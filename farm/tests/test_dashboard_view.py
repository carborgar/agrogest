import re
from datetime import date, timedelta
from unittest.mock import patch

import pytest
from django.test import override_settings
from django.urls import reverse

from accounts.models import User
from farm.models import Treatment
from farm.tests.factories import *


def _days(n):
    return date.today() + timedelta(days=n)


@pytest.fixture
def setup(client):
    org = OrganizationFactory()
    user = User.objects.create_user(username='inicio', password='pass', organization=org)
    client.force_login(user)
    field = FieldFactory(organization=org)
    machine = MachineFactory(organization=org)
    return client, org, field, machine


def _spray(org, field, machine, **kwargs):
    return SprayingTreatmentFactory(organization=org, field=field, machine=machine, **kwargs)


def _get(client):
    return client.get(reverse('field_list'))


@pytest.mark.django_db
class TestDashboardGroups:

    def test_groups_totals_and_preview(self, setup):
        client, org, field, machine = setup
        for i in range(12):
            late = _spray(org, field, machine, date=_days(-1 - i))
        # Estado desfasado: sigue «pending» con fecha pasada → cuenta como atrasado
        Treatment.objects.filter(pk=late.pk).update(status='pending')
        for d in (0, 7):
            _spray(org, field, machine, date=_days(d))
        for d in (8, 12, Treatment.UPCOMING_DAYS):
            _spray(org, field, machine, date=_days(d))
        _spray(org, field, machine, date=_days(Treatment.UPCOMING_DAYS + 1))  # fuera del horizonte
        _spray(org, field, machine, date=_days(-3), finish_date=_days(-2))    # completado

        response = _get(client)
        delayed, soon, later = response.context['groups']

        assert (delayed['total'], soon['total'], later['total']) == (12, 2, 3)
        assert len(delayed['treatments']) == 10  # vista previa
        # Cada chip cuenta lo mismo que su grupo: el de días 8–15 no suma los 7 primeros
        assert [c['count'] for c in response.context['chips']] == [12, 2, 3]
        assert [c['url'] for c in response.context['chips']] == [delayed['url'], soon['url'], later['url']]
        # Los dos grupos de próximos son ámbar (urgency_group 1), igual que en el listado
        assert {t.urgency_group for t in soon['treatments'] + later['treatments']} == {1}
        assert {t.urgency_group for t in delayed['treatments']} == {0}
        assert 'Ver los 12' in response.content.decode()

    def test_group_links_open_the_list_with_the_same_dates(self, setup):
        client, org, field, machine = setup
        response = _get(client)
        delayed, soon, later = response.context['groups']

        assert delayed['url'].endswith('?status=delayed')
        assert f'date_from={_days(0).isoformat()}&date_to={_days(7).isoformat()}' in soon['url']
        assert f'date_from={_days(8).isoformat()}&date_to={_days(Treatment.UPCOMING_DAYS).isoformat()}' in later['url']

    def test_nothing_pending_shows_all_clear(self, setup):
        client, org, field, machine = setup
        _spray(org, field, machine, date=_days(-3), finish_date=_days(-2))

        response = _get(client)

        assert response.context['has_work'] is False
        assert 'Todo al día' in response.content.decode()

    def test_rows_have_finish_button_and_no_menu(self, setup):
        client, org, field, machine = setup
        t = _spray(org, field, machine, date=_days(-1))

        html = _get(client).content.decode()

        assert f'finishTreatment_{t.pk}' in html
        assert 'dropdown-menu' not in html.split('hm-prod-title')[0].split('hm-todo-title')[1]

    def test_other_organization_is_not_shown(self, setup):
        client, org, field, machine = setup
        other_org = OrganizationFactory(name='Otra organización')
        other_field = FieldFactory(organization=other_org)
        SprayingTreatmentFactory(organization=other_org, field=other_field,
                                 machine=MachineFactory(organization=other_org), date=_days(-1))

        response = _get(client)

        assert response.context['groups'][0]['total'] == 0


@pytest.mark.django_db
class TestDashboardRows:

    def test_rows_are_compact_without_chips_or_machine_loads(self, setup):
        client, org, field, machine = setup
        t = _spray(org, field, machine, date=_days(1))
        for _ in range(2):
            TreatmentProductFactory(treatment=t, organization=org)

        html = _get(client).content.decode()
        todo = html.split('id="hm-todo-title"')[1].split('id="hm-recent-title"')[0]

        # Sin columnas de productos ni cubas: el número de productos va en la línea de datos
        assert 'tl-row--compact' in todo
        assert 'tl-load' not in todo and 'tl-chips' not in todo
        assert '· 2 productos' in todo


@pytest.mark.django_db
class TestDashboardRecentlyDone:

    def _done(self, setup, days_ago, **kwargs):
        _, org, field, machine = setup
        return _spray(org, field, machine, date=_days(-days_ago - 2), finish_date=_days(-days_ago), **kwargs)

    def test_lists_last_7_days_most_recent_first(self, setup):
        client = setup[0]
        three = self._done(setup, 3, name='TRES')
        today = self._done(setup, 0, name='HOY')
        seven = self._done(setup, 7, name='SIETE')
        self._done(setup, 8, name='OCHO')  # fuera de los 7 días
        _, org, field, machine = setup
        _spray(org, field, machine, date=_days(-1))  # pendiente: no es «hecho»

        response = _get(client)

        assert response.context['recent'] == [today, three, seven]
        assert response.context['recent_total'] == 3

    def test_filters_by_finish_date_not_planned_date(self, setup):
        client, org, field, machine = setup
        # Prevista hace 30 días, hecha ayer: cuenta como hecha ayer
        done = _spray(org, field, machine, date=_days(-30), finish_date=_days(-1))

        assert _get(client).context['recent'] == [done]

    def test_preview_is_capped_and_counts_the_rest(self, setup):
        client = setup[0]
        for i in range(7):
            self._done(setup, i % 7)

        response = _get(client)

        assert len(response.context['recent']) == 5
        assert response.context['recent_total'] == 7
        # En móvil solo se ven 3 filas; el resto, desde md
        html = response.content.decode()
        assert html.count('hm-done d-none d-md-flex') == 2

    def test_yesterday_and_today_are_written_as_words(self, setup):
        client = setup[0]
        self._done(setup, 1)
        self._done(setup, 0)

        html = _get(client).content.decode()

        assert 'Ayer' in html and 'Hoy' in html

    def test_view_all_link_opens_completed_without_date_range(self, setup):
        client = setup[0]
        self._done(setup, 1)

        response = _get(client)

        url = response.context['recent_url']
        assert url == reverse('treatment-list') + '?status=completed&sort=date_desc&date_from=&date_to='
        assert url.replace('&', '&amp;') in response.content.decode()  # el HTML lo escapa

    def test_empty_state_and_other_organization(self, setup):
        client = setup[0]
        other_org = OrganizationFactory(name='Otra organización')
        SprayingTreatmentFactory(organization=other_org, field=FieldFactory(organization=other_org),
                                 machine=MachineFactory(organization=other_org),
                                 date=_days(-2), finish_date=_days(-1))

        response = _get(client)

        assert response.context['recent'] == [] and response.context['recent_total'] == 0
        assert 'Nada finalizado en los últimos 7 días' in response.content.decode()


@pytest.mark.django_db
class TestDashboardProducts:

    def _with_product(self, org, field, machine, name, **kwargs):
        t = _spray(org, field, machine, **kwargs)
        # El mismo nombre es el mismo producto (la lista de compra agrupa por producto)
        product = Product.objects.filter(organization=org, name=name).first() or \
            SprayingProductFactory(organization=org, name=name)
        # La dosis total la recalcula el modelo al guardar (dosis × superficie × mojado)
        TreatmentProductFactory(treatment=t, product=product, organization=org)
        return t

    def test_only_overdue_and_next_7_days_count(self, setup):
        client, org, field, machine = setup
        late = self._with_product(org, field, machine, 'COBRE', date=_days(-2))
        soon = self._with_product(org, field, machine, 'COBRE', date=_days(5))
        self._with_product(org, field, machine, 'AZUFRE', date=_days(10))   # >7 días: no entra

        response = _get(client)

        expected = sum(tp.total_dose for t in (late, soon) for tp in t.treatmentproduct_set.all())
        assert expected > 0
        assert [(p['product_name'], p['total_dose']) for p in response.context['products']] == [('COBRE', expected)]
        assert response.context['products_total'] == 1

    def test_no_urgent_treatments_does_not_list_everything(self, setup):
        client, org, field, machine = setup
        # Solo hay un tratamiento a 10 días: get_shopping_list con una lista vacía devolvería todo
        self._with_product(org, field, machine, 'AZUFRE', date=_days(10))

        response = _get(client)

        assert response.context['products'] == []
        assert 'Nada pendiente de aplicar' in response.content.decode()

    def test_preview_is_capped_and_counts_the_rest(self, setup):
        client, org, field, machine = setup
        for i in range(8):
            self._with_product(org, field, machine, f'P{i}', date=_days(-1))

        response = _get(client)

        assert len(response.context['products']) == 6
        assert response.context['products_hidden'] == 2


@pytest.mark.django_db
class TestDashboardWeather:
    GEOMETRY = '{"type": "Polygon", "coordinates": [[[-0.4, 39.4], [-0.39, 39.4], [-0.39, 39.41], [-0.4, 39.4]]]}'

    def _show(self, client, flag=True, key='clave'):
        with patch('weather.availability.is_enabled', return_value=flag), \
                override_settings(AEMET_API_KEY=key):
            return _get(client)

    def test_shown_when_any_field_has_coordinates(self, setup):
        client, org, field, machine = setup
        FieldFactory(organization=org, geometry=self.GEOMETRY)  # una cualquiera, no la del tratamiento

        response = self._show(client)

        assert response.context['show_weather'] is True
        html = response.content.decode()
        assert reverse('api-weather-summary') in html
        # Esqueleto visible desde el principio, no una tarjeta oculta que aparece de golpe
        assert 'Cargando previsión' in html and 'aria-busy="true"' in html

    def test_shown_even_without_pending_treatments(self, setup):
        client, org, *_ = setup
        FieldFactory(organization=org, geometry=self.GEOMETRY)

        assert self._show(client).context['show_weather'] is True

    @pytest.mark.parametrize('flag,key,geometry', [
        (False, 'clave', True),   # módulo apagado
        (True, '', True),         # sin clave de AEMET
        (True, 'clave', False),   # ninguna parcela con geometría
    ])
    def test_hidden_when_it_cannot_work(self, setup, flag, key, geometry):
        client, org, field, machine = setup
        if geometry:
            FieldFactory(organization=org, geometry=self.GEOMETRY)

        response = self._show(client, flag=flag, key=key)

        assert response.context['show_weather'] is False
        assert 'hmWeather' not in response.content.decode()


@pytest.mark.django_db
class TestDashboardHero:

    def test_overdue_go_to_the_dark_block_and_not_repeated_in_todo(self, setup):
        client, org, field, machine = setup
        old = _spray(org, field, machine, name='ANTIGUO', date=_days(-9))
        _spray(org, field, machine, name='RECIENTE', date=_days(-2))
        _spray(org, field, machine, name='PROXIMO', date=_days(2))

        response = _get(client)
        html = response.content.decode()
        todo = html.split('id="hm-todo-title"')[1].split('id="hm-recent-title"')[0]

        assert response.context['hero_overdue'] is True
        assert [b['name'] for b in response.context['hero_batches']] == ['ANTIGUO', 'RECIENTE']
        assert '2 atrasados' in html
        assert 'ANTIGUO' not in todo and 'PROXIMO' in todo
        assert html.count(f'function finishTreatment_{old.pk}(') == 1

    def test_dark_block_shows_three_batches_and_the_sheet_all(self, setup):
        client, org, field, machine = setup
        for i in range(12):
            _spray(org, field, machine, name=f'T{i}', date=_days(-1 - i))

        response = _get(client)
        html = response.content.decode()

        assert len(response.context['hero_batches']) == 3
        assert len(response.context['overdue_batches']) == 12
        assert 'Ver los 12' in html and 'id="overdueSheet"' in html
        assert all(f'function finishTreatment_{t.pk}(' in html for t in response.context['overdue_shown'])

    def test_same_name_and_mix_in_several_fields_is_one_batch(self, setup):
        client, org, field, machine = setup
        cobre = ProductFactory(organization=org)
        for i, f in enumerate([field, FieldFactory(organization=org), FieldFactory(organization=org)]):
            t = _spray(org, f, machine, name='Cobre preventivo', date=_days(-3 - i))
            TreatmentProductFactory(treatment=t, product=cobre, organization=org)
        _spray(org, field, machine, name='Cobre preventivo', date=_days(-1))   # otra mezcla: otra tanda

        response = _get(client)
        batches = response.context['overdue_batches']

        assert [len(b['treatments']) for b in batches] == [3, 1]
        assert batches[0]['oldest'] == _days(-5)
        assert '3 parcelas' in response.content.decode()

    def test_a_single_overdue_keeps_the_big_layout(self, setup):
        client, org, field, machine = setup
        t = _spray(org, field, machine, name='SOLO', date=_days(-2))

        response = _get(client)

        assert response.context['hero_items'] == [t] and response.context['overdue_batches'] == []
        assert 'Ver preparación' in response.content.decode()

    def test_without_overdue_the_next_one_is_highlighted_and_stays_in_todo(self, setup):
        client, org, field, machine = setup
        _spray(org, field, machine, name='LUEGO', date=_days(5))
        nxt = _spray(org, field, machine, name='PRIMERO', date=_days(1))

        response = _get(client)
        html = response.content.decode()
        todo = html.split('id="hm-todo-title"')[1].split('id="hm-recent-title"')[0]

        assert response.context['hero_overdue'] is False
        assert response.context['hero_items'] == [nxt]
        assert 'Lo siguiente' in html and 'PRIMERO' in todo

    def test_batch_counts_distinct_fields(self, setup):
        client, org, field, machine = setup
        other = FieldFactory(organization=org)
        for f, d in [(field, -6), (field, -3), (other, -4)]:
            _spray(org, f, machine, name='Cobre', date=_days(d))

        response = _get(client)
        batch = response.context['overdue_batches'][0]

        assert batch['fields'] == 2 and len(batch['treatments']) == 3
        assert '2 parcelas (3 tratamientos)' in response.content.decode()

    def test_overdue_beyond_the_sheet_limit_are_announced(self, setup, monkeypatch):
        client, org, field, machine = setup
        monkeypatch.setattr('farm.views.dashboard_views.FieldDashboardView.sheet_limit', 4)
        for i in range(6):
            _spray(org, field, machine, name=f'T{i}', date=_days(-1 - i))

        html = _get(client).content.decode()

        assert 'Agrupados los 4 más antiguos de 6' in html


@pytest.mark.django_db
class TestDashboardLayout:

    def test_layout_columns(self, setup):
        """Dos columnas independientes: el bloque oscuro no comparte fila con el tiempo (lo cortaba al plegarse)."""
        client, org, field, machine = setup

        def columns():
            html = _get(client).content.decode()
            return [re.findall(r'class="hm-a-(\w+)"', col) for col in html.split('<div class="hm-col">')[1:]]

        assert columns() == [['todo'], ['prod', 'done']]   # sin trabajo ni tiempo

        _spray(org, field, machine, date=_days(-1))
        assert columns() == [['hero', 'todo'], ['prod', 'done']]

        with patch('farm.views.dashboard_views.forecast_available', return_value=True):
            assert columns() == [['hero', 'todo'], ['prod', 'wx', 'done']]
