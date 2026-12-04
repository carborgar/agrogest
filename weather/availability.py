"""¿Se puede pedir previsión para estas parcelas? Lo comparten Inicio y el detalle de tratamiento."""
from django.conf import settings

from core.models import is_enabled


def forecast_available(fields):
    """Módulo activo, clave de AEMET configurada y alguna parcela con contorno (sin él no hay coordenadas)."""
    return (
        is_enabled('WEATHER')
        and bool(getattr(settings, 'AEMET_API_KEY', ''))
        and fields.exclude(geometry='').exists()
    )
