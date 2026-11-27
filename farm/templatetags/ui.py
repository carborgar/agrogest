"""Ayudas de plantilla para los componentes de la interfaz (templates/ag/)."""
from django import template

register = template.Library()


@register.filter
def page_window(page, size=5):
    """
    Números de página a mostrar: la primera, la última y una ventana de ``size`` alrededor de la actual.
    Los huecos van como ``None`` (se pintan como «…»). Ej.: 1 None 4 5 6 7 8 None 20.
    """
    total, current = page.paginator.num_pages, page.number
    half = size // 2
    start = max(1, min(current - half, total - size + 1))
    end = min(total, start + size - 1)
    pages = list(range(start, end + 1))
    # Un hueco de una sola página se muestra como esa página: «1 2 3», no «1 … 3»
    if start > 1:
        pages = [1] + ([None] if start > 3 else list(range(2, start))) + pages
    if end < total:
        pages = pages + ([None] if end < total - 2 else list(range(end + 1, total))) + [total]
    return pages


@register.filter
def drop_param(querystring, name):
    """Quita un parámetro de una query string ya codificada («a=1&page=3» → «a=1»)."""
    from urllib.parse import parse_qsl, urlencode
    query = str(querystring or '').lstrip('&?')
    return urlencode([(k, v) for k, v in parse_qsl(query, keep_blank_values=True) if k != name])
