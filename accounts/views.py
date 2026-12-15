from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.views import LoginView
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.generic import ListView, TemplateView, UpdateView

from accounts.forms import NotificationPreferencesForm
from accounts.models import Notification, NotificationPreferences, WidgetToken


class CustomLoginView(LoginView):
    template_name = 'accounts/login.html'
    redirect_authenticated_user = True

    def get_success_url(self):
        next_url = self.request.POST.get('next') or self.request.GET.get('next')
        if next_url and url_has_allowed_host_and_scheme(
            next_url, allowed_hosts={self.request.get_host()}, require_https=self.request.is_secure()
        ):
            return next_url
        return str(reverse_lazy('home'))

    def form_valid(self, form):
        remember_me = self.request.POST.get('remember')
        if not remember_me:
            self.request.session.set_expiry(0)
        return super().form_valid(form)


class NotificationPreferencesView(LoginRequiredMixin, UpdateView):
    model = NotificationPreferences
    form_class = NotificationPreferencesForm
    template_name = 'accounts/notification_preferences.html'
    success_url = reverse_lazy('accounts:notification-preferences')

    def get_object(self, queryset=None):
        obj, _ = NotificationPreferences.objects.get_or_create(user=self.request.user)
        return obj

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Pasamos los valores como strings simples para evitar pasar BoundField a includes
        obj = self.object
        context['created_channel'] = obj.treatment_created_channel
        context['finished_channel'] = obj.treatment_finished_channel
        return context

    def form_valid(self, form):
        messages.success(self.request, 'Preferencias de notificación actualizadas.')
        return super().form_valid(form)


class NotificationInboxView(LoginRequiredMixin, ListView):
    template_name = 'accounts/inbox.html'
    context_object_name = 'notifications'

    def get_queryset(self):
        # Nota: NO aplicar slice aquí; se aplica en get() después de filtrar no-leídas
        return Notification.objects.filter(user=self.request.user).order_by('-created_at')

    def get(self, request, *args, **kwargs):
        base_qs = Notification.objects.filter(user=request.user)

        # Capturar IDs no-leídas ANTES de marcarlas (para resaltarlas en la plantilla)
        unread_pks = set(base_qs.filter(read=False).values_list('pk', flat=True))

        # Marcar todas como leídas
        base_qs.filter(read=False).update(read=True)

        # Las 50 más recientes
        notifications = list(base_qs.order_by('-created_at')[:50])
        for n in notifications:
            n.is_new = n.pk in unread_pks

        # Auto-purga: borrar todo lo que quede fuera de las 50 más recientes
        if len(notifications) == 50:
            kept_pks = [n.pk for n in notifications]
            base_qs.exclude(pk__in=kept_pks).delete()

        # MultipleObjectMixin requiere self.object_list antes de llamar get_context_data
        self.object_list = notifications
        context = self.get_context_data(new_count=len(unread_pks))
        return self.render_to_response(context)


@login_required
def dashboard_view(request):
    return render(request, 'accounts/dashboard.html', {'user': request.user})


# ── Widget del iPhone (Scriptable) ─────────────────────────────────────
WIDGET_SCRIPT = 'widget/agrogest-widget.js'
WIDGET_URL_PLACEHOLDER = '__AGROGEST_URL__'


def _widget_script(request) -> str:
    """El script de Scriptable con la dirección de esta instalación ya puesta (sin el token)."""
    from django.contrib.staticfiles import finders

    path = finders.find(WIDGET_SCRIPT)
    with open(path, encoding='utf-8') as fh:
        source = fh.read()
    return source.replace(WIDGET_URL_PLACEHOLDER, request.build_absolute_uri('/').rstrip('/'))


class WidgetSetupView(LoginRequiredMixin, TemplateView):
    """Generar o revocar el token del widget y copiar el script.

    El token en claro solo se enseña en la respuesta del POST que lo crea (no se guarda), así que
    esa respuesta no se cachea. Generar otro invalida el anterior.
    """
    template_name = 'accounts/widget.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['token'] = WidgetToken.objects.filter(user=self.request.user).first()
        context['script'] = _widget_script(self.request)
        context['app_url'] = self.request.build_absolute_uri('/').rstrip('/')
        return context

    def post(self, request, *args, **kwargs):
        action = request.POST.get('action')
        if action == 'revoke':
            WidgetToken.objects.filter(user=request.user).delete()
            messages.success(request, 'Token revocado. El widget dejará de actualizarse.')
            return redirect('accounts:widget-setup')
        if action != 'generate':
            return redirect('accounts:widget-setup')
        raw = WidgetToken.issue(request.user)
        response = self.render_to_response(self.get_context_data(new_token=raw))
        response['Cache-Control'] = 'no-store'
        return response


@login_required
def widget_script(request):
    """Descarga del script (`AgroGest.js`) para abrirlo con Scriptable desde Archivos."""
    response = HttpResponse(_widget_script(request), content_type='text/javascript; charset=utf-8')
    response['Content-Disposition'] = 'attachment; filename="AgroGest.js"'
    return response
