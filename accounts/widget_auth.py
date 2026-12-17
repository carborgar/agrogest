"""Autenticación por token para la API del widget del iPhone."""
from datetime import timedelta
from functools import wraps

from django.http import JsonResponse
from django.utils import timezone

from accounts.models import WidgetToken

# `last_used_at` solo se escribe si han pasado más de 10 min: el widget pide cada 15-30 min
# y no hace falta una escritura en la base de datos por cada petición.
_TOUCH_EVERY = timedelta(minutes=10)


def user_from_token(request):
    """Usuario del token `Authorization: Bearer agw_…`, o None si falta o no es válido."""
    header = request.META.get('HTTP_AUTHORIZATION', '')
    scheme, _, raw = header.partition(' ')
    raw = raw.strip()
    if scheme.lower() != 'bearer' or not raw.startswith(WidgetToken.PREFIX):
        return None
    token = (WidgetToken.objects.select_related('user')
             .filter(key_hash=WidgetToken.hash_key(raw)).first())
    if token is None or not token.user.is_active:
        return None
    now = timezone.now()
    if token.last_used_at is None or now - token.last_used_at > _TOUCH_EVERY:
        WidgetToken.objects.filter(pk=token.pk).update(last_used_at=now)
    return token.user


def widget_token_required(view):
    """Pone en `request.user` el dueño del token; si no hay token válido, 401 en JSON."""
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        user = user_from_token(request)
        if user is None:
            return JsonResponse({'error': 'Token no válido. Genera uno nuevo en AgroGest.'}, status=401)
        request.user = user
        return view(request, *args, **kwargs)
    return wrapper
