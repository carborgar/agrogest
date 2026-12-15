import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from accounts.models import Organization, WidgetToken

User = get_user_model()
URL = '/usuarios/widget/'


@pytest.fixture
def user(db):
    org = Organization.objects.create(name='Org widget')
    return User.objects.create_user(username='luis', password='pw12345678', organization=org)


def test_urls():
    assert reverse('accounts:widget-setup') == URL
    assert reverse('accounts:widget-script') == URL + 'AgroGest.js'


@pytest.mark.django_db
def test_requiere_login(client):
    assert client.get(URL).status_code == 302
    assert client.get(URL + 'AgroGest.js').status_code == 302


@pytest.mark.django_db
def test_sin_token_ofrece_generarlo(client, user):
    client.force_login(user)
    html = client.get(URL).content.decode()
    assert 'Generar token' in html and 'Revocar' not in html
    # El script lleva la dirección de esta instalación, no el marcador
    assert 'https://testserver' in html and '__AGROGEST_URL__' not in html


@pytest.mark.django_db
def test_generar_enseña_el_token_una_vez(client, user):
    client.force_login(user)
    response = client.post(URL, {'action': 'generate'})
    # Redirige: recargar la página no genera otro token
    assert response.status_code == 302 and response.url == URL
    response = client.get(URL)
    raw = response.context['new_token']
    assert raw.startswith('agw_') and raw in response.content.decode()
    assert response['Cache-Control'] == 'no-store'
    assert WidgetToken.objects.get(user=user).key_hash == WidgetToken.hash_key(raw)
    # Al volver a entrar ya no sale: solo los últimos caracteres
    html = client.get(URL).content.decode()
    assert raw not in html and f'…{raw[-4:]}' in html and 'Generar otro' in html


@pytest.mark.django_db
def test_regenerar_y_revocar_piden_confirmacion(client, user):
    client.force_login(user)
    WidgetToken.issue(user)
    html = client.get(URL).content.decode()
    assert html.count('data-confirm=') == 2 and 'widget-setup.js' in html


@pytest.mark.django_db
def test_https_fuera_de_debug(client, user, settings):
    settings.DEBUG = False
    client.force_login(user)
    assert 'const BASE_URL = "https://testserver";' in client.get(URL + 'AgroGest.js').content.decode()


@pytest.mark.django_db
def test_sin_fichero_del_script_no_da_500(client, user):
    from unittest.mock import patch
    client.force_login(user)
    with patch('accounts.views.WIDGET_SCRIPT', 'widget/no-existe.js'):
        assert 'No se encuentra el script' in client.get(URL).content.decode()
        assert client.get(URL + 'AgroGest.js').status_code == 404


@pytest.mark.django_db
def test_revocar(client, user):
    client.force_login(user)
    WidgetToken.issue(user)
    response = client.post(URL, {'action': 'revoke'}, follow=True)
    assert not WidgetToken.objects.filter(user=user).exists()
    assert 'Token revocado' in response.content.decode()


@pytest.mark.django_db
def test_accion_desconocida_no_hace_nada(client, user):
    client.force_login(user)
    assert client.post(URL, {'action': 'x'}).status_code == 302
    assert not WidgetToken.objects.exists()


@pytest.mark.django_db
def test_descarga_del_script(client, user):
    client.force_login(user)
    response = client.get(URL + 'AgroGest.js')
    body = response.content.decode()
    assert response['Content-Disposition'] == 'attachment; filename="AgroGest.js"'
    assert 'const BASE_URL = "https://testserver";' in body   # los tests van con DEBUG=False
    assert 'agw_' in body and 'Keychain' in body   # el token se pide en el iPhone, no va en el script


@pytest.mark.django_db
def test_enlazada_desde_el_menu(client, user):
    client.force_login(user)
    html = client.get(reverse('accounts:notification-preferences')).content.decode()
    assert html.count(URL) >= 2   # menú de escritorio y hoja «Más» del móvil
