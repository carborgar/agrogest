from datetime import date, timedelta

import pytest
from django.urls import reverse

from accounts.models import User
from farm.tests.factories import *


def _days(n):
    return date.today() + timedelta(days=n)


@pytest.fixture
def setup(client):
    org = OrganizationFactory()
    user = User.objects.create_user(username='detalle', password='pass', organization=org)
    client.force_login(user)
    field = FieldFactory(organization=org, area=2.2)
    return client, org, field


def _html(client, treatment):
    response = client.get(reverse('treatment-detail', args=[treatment.pk]))
    assert response.status_code == 200
    return response, response.content.decode()


@pytest.mark.django_db
class TestTreatmentDetailView:

    def test_spraying_pending_shows_prep_first_with_both_loads(self, setup):
        client, org, field = setup
        machine = MachineFactory(organization=org, capacity=2000)
        t = SprayingTreatmentFactory(organization=org, field=field, machine=machine, water_per_ha=1500, date=_days(2))
        SprayingTreatmentProductFactory(treatment=t, product=SprayingProductFactory(organization=org))

        response, html = _html(client, t)

        assert response.context['load_info']['full_loads'] == 1
        assert response.context['tone'] == 1
        assert 'Marcar como hecho' in html
        assert '<dt>Mojado</dt>' in html and '<dt>Agua total</dt>' in html
        # Las dos recetas: las cubas llenas (×N) y la última
        assert '1 cuba llena' in html and '1 cuba de ' in html
        assert html.index('Preparación') < html.index('Costes')

    def test_completed_shows_costs_first_and_no_finish_button(self, setup):
        client, org, field = setup
        machine = MachineFactory(organization=org, capacity=2000)
        t = SprayingTreatmentFactory(organization=org, field=field, machine=machine, water_per_ha=1500,
                                     date=_days(-3), finish_date=_days(-2))
        SprayingTreatmentProductFactory(treatment=t, product=SprayingProductFactory(organization=org))

        response, html = _html(client, t)

        assert response.context['tone'] == 3
        assert 'Marcar como hecho' not in html
        assert html.index('Costes') < html.index('Preparación')
        assert '+1 día de retraso' in html

    def test_fertigation_has_no_water_nor_loads(self, setup):
        client, org, field = setup
        t = FertigationTreatmentFactory(organization=org, field=field, date=_days(5))
        FertigationTreatmentProductFactory(treatment=t, product=FertigationProductFactory(organization=org))

        response, html = _html(client, t)

        assert response.context['load_info'] is None
        assert '<dt>Mojado</dt>' not in html and '<dt>Agua total</dt>' not in html
        assert 'dt-load' not in html
        assert 'Fertirrigación: cantidades para toda la parcela' in html

    def test_spraying_without_machine_explains_missing_loads(self, setup):
        client, org, field = setup
        t = SprayingTreatmentFactory(organization=org, field=field, machine=None, date=_days(1))
        SprayingTreatmentProductFactory(treatment=t, product=SprayingProductFactory(organization=org))

        response, html = _html(client, t)

        assert response.context['load_info'] is None
        assert 'no se pueden calcular las cubas' in html
        assert 'dt-load' not in html

    def test_single_partial_load_is_a_single_recipe(self, setup):
        client, org, field = setup
        machine = MachineFactory(organization=org, capacity=5000)  # 2,2 ha × 1000 L = 2200 L < 1 cuba
        t = SprayingTreatmentFactory(organization=org, field=field, machine=machine, water_per_ha=1000, date=_days(1))
        SprayingTreatmentProductFactory(treatment=t, product=SprayingProductFactory(organization=org))

        response, html = _html(client, t)

        assert response.context['load_info']['full_loads'] == 0
        assert 'cuba llena' not in html
        assert 'Cuba única de 2200 L' in html

    def test_products_numbered_by_position(self, setup):
        client, org, field = setup
        machine = MachineFactory(organization=org, capacity=2000)
        t = SprayingTreatmentFactory(organization=org, field=field, machine=machine, date=_days(1))
        SprayingTreatmentProductFactory(treatment=t, position=1, product=SprayingProductFactory(organization=org, name='SEGUNDO'))
        SprayingTreatmentProductFactory(treatment=t, position=0, product=SprayingProductFactory(organization=org, name='PRIMERO'))

        _, html = _html(client, t)

        assert html.index('PRIMERO') < html.index('SEGUNDO')

    def test_overdue_pending_highlights_delay_and_shows_capacity(self, setup):
        client, org, field = setup
        machine = MachineFactory(organization=org, capacity=2000, name='Atomizador viejo')
        t = SprayingTreatmentFactory(organization=org, field=field, machine=machine, water_per_ha=1500, date=_days(-3))
        SprayingTreatmentProductFactory(treatment=t, product=SprayingProductFactory(organization=org))

        _, html = _html(client, t)

        assert 'dt-tone-0">3 días de retraso' in html
        assert '<b>1 cuba llena</b> de 2000 L' in html
        assert 'Atomizador viejo' not in html

    def test_completed_is_an_application_record_with_machine(self, setup):
        client, org, field = setup
        machine = MachineFactory(organization=org, capacity=2000)
        t = SprayingTreatmentFactory(organization=org, field=field, machine=machine, water_per_ha=1500,
                                     date=_days(-3), finish_date=_days(-3))
        SprayingTreatmentProductFactory(treatment=t, product=SprayingProductFactory(organization=org, name='COBRE'))

        _, html = _html(client, t)

        assert 'Aplicado el' in html and 'Productos aplicados' in html and 'En plazo' in html
        assert '<dt>Máquina</dt>' in html and 'Cuba de 2000 L' in html
        assert html.index('Productos aplicados') < html.index('COBRE')

    def test_pending_partial_shows_zone_in_the_work_sheet(self, setup):
        client, org, field = setup
        t = SprayingTreatmentFactory(organization=org, field=field, machine=None, date=_days(1),
                                     applied_area=1.0, zone_notes='Filas 1 a 10')

        _, html = _html(client, t)
        hero = html.split('class="ag-hero dt-hero"')[1].split('</section>')[0]

        assert 'Zona: Filas 1 a 10' in hero

    def test_work_sheet_draws_full_and_partial_loads(self, setup):
        client, org, field = setup   # 2,2 ha × 1500 L = 3300 L → 1 llena de 2000 + 1 de 1300
        machine = MachineFactory(organization=org, capacity=2000)
        t = SprayingTreatmentFactory(organization=org, field=field, machine=machine, water_per_ha=1500, date=_days(2))
        SprayingTreatmentProductFactory(treatment=t, product=SprayingProductFactory(organization=org))

        response, html = _html(client, t)
        hero = html.split('class="ag-hero dt-hero"')[1].split('</section>')[0]

        assert list(response.context['cuba_icons']) == [0]
        assert response.context['cuba_partial_pct'] == 65
        assert hero.count('class="dt-cuba"') == 1 and '--lvl: 65%' in hero
        assert '<b>1 cuba llena</b> de 2000 L' in hero and '<b>+ 1 cuba</b> de 1300 L' in hero
        assert '<dt>Mojado</dt>' in hero and '1500 L/ha' in hero
        assert '<dt>Agua total</dt>' in hero and '3300 L' in hero

    def test_work_sheet_with_many_loads_and_tiny_volume(self, setup):
        client, org, field = setup
        machine = MachineFactory(organization=org, capacity=100)   # 2,2 ha × 1000 L = 2200 L → 22 llenas
        many = SprayingTreatmentFactory(organization=org, field=field, machine=machine, water_per_ha=1000, date=_days(2))
        response, _ = _html(client, many)
        assert len(response.context['cuba_icons']) == 12 and response.context['cuba_icons_more'] == 10

        tiny_field = FieldFactory(organization=org, area=0.01)          # 10 L: ni cuba parcial
        tiny = SprayingTreatmentFactory(organization=org, field=tiny_field, machine=machine, water_per_ha=1000, date=_days(2))
        _, html = _html(client, tiny)
        assert '<b>10 L</b> de caldo en total' in html

    def test_fertigation_work_sheet_shows_area(self, setup):
        client, org, field = setup
        t = FertigationTreatmentFactory(organization=org, field=field, date=_days(5))

        _, html = _html(client, t)
        hero = html.split('class="ag-hero dt-hero"')[1].split('</section>')[0]

        assert '<dt>Superficie</dt>' in hero and 'dt-cuba' not in hero
