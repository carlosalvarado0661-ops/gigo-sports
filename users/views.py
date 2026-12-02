from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import (LoginView, PasswordResetConfirmView, PasswordResetDoneView,
                                       PasswordResetView)
from django.db import transaction
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse, reverse_lazy
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_safe

from . import throttle
from .forms import EmailLoginForm, ProfileForm, SignupForm
from .models import player_for


def safe_next(request):
    nxt = request.POST.get('next') or request.GET.get('next') or ''
    if nxt and url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()},
                                               require_https=request.is_secure()):
        return nxt
    return ''


class EmailLoginView(LoginView):
    form_class = EmailLoginForm
    template_name = 'registration/login.html'
    redirect_authenticated_user = True

    def form_invalid(self, form):
        response = super().form_invalid(form)
        if getattr(self.request, 'login_blocked', False):
            response.status_code = 429
        return response


class ResetView(PasswordResetView):
    """The answer is the same whether or not the account exists."""
    template_name = 'registration/reset.html'
    email_template_name = 'registration/reset_email.txt'
    subject_template_name = 'registration/reset_subject.txt'
    success_url = reverse_lazy('users:reset_sent')

    def form_valid(self, form):
        if not throttle.allow_reset(self.request, form.cleaned_data['email']):
            return redirect(self.success_url)
        return super().form_valid(form)


class ResetSentView(PasswordResetDoneView):
    template_name = 'registration/reset_sent.html'


class ResetConfirmView(PasswordResetConfirmView):
    template_name = 'registration/reset_confirm.html'
    success_url = reverse_lazy('users:login')

    def form_valid(self, form):
        response = super().form_valid(form)
        throttle.forget_account(form.user)
        messages.success(self.request, 'Your new password is ready. Log in with it now.')
        return response


def register(request):
    """Signup for players and organizers. Returns to `next` (e.g. a registration) afterwards.

    Choosing "organizer" only sends a request: a site admin decides.
    """
    from events.forms import OrganizerRequestForm
    from events.services import organizers
    start = reverse('events:org_start')
    nxt = safe_next(request)
    role = request.POST.get('role') or request.GET.get('as') or ('organizer' if nxt == start else '')
    organizer = role == 'organizer'
    if request.user.is_authenticated:
        return redirect(nxt or (start if organizer else 'events:home'))
    form = SignupForm(request.POST or None)
    # Hidden fields must not block the browser from submitting, so the server checks them.
    org_form = OrganizerRequestForm(request.POST if request.method == 'POST' and organizer else None,
                                    prefix='org', use_required_attribute=False)
    if request.method == 'POST':
        valid = form.is_valid()
        if organizer:
            valid = org_form.is_valid() and valid
        if valid:
            with transaction.atomic():
                new_user = form.save()
                if organizer:
                    organizers.ask(new_user, org_form.cleaned_data, request.build_absolute_uri(reverse('events:org_requests')))
            login(request, new_user, backend='users.backends.EmailBackend')
            if organizer:
                messages.success(request, 'Welcome! Your organizer request was sent. You can use the app as a player '
                                          'while you wait.')
                return redirect(nxt or start)
            messages.success(request, 'Welcome! Your player account is ready.')
            return redirect(nxt or 'events:home')
    return render(request, 'registration/register.html', {
        'form': form, 'org_form': org_form, 'organizer': organizer, 'next': nxt})


# The three profile pages only ever use request.user: no URL or field can name
# another player, so nobody can open or change someone else's profile.

@login_required
def profile(request):
    from events.services.player_stats import stats_for
    return render(request, 'registration/profile.html', {
        'player': player_for(request.user), 'stats': stats_for(request.user)})


@login_required
def profile_edit(request):
    player = player_for(request.user)
    form = ProfileForm(request.POST or None, request.FILES or None, instance=player)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, 'Profile saved.')
        return redirect('users:profile')
    # A failed save must not show unsaved values in the header, so use the stored profile there.
    return render(request, 'registration/profile_edit.html', {
        'form': form, 'player': type(player).objects.select_related('user').get(pk=player.pk)})


@require_safe
@login_required
def photo(request):
    """The signed-in player's own photo. Uploads are never served from a public folder."""
    player = player_for(request.user)
    if not player.photo:
        raise Http404
    try:
        with player.photo.open('rb') as f:      # small (512px); closing it lets Windows delete it later
            response = HttpResponse(f.read(), content_type='image/jpeg')
    except FileNotFoundError:
        raise Http404
    response['Cache-Control'] = 'private, max-age=86400'
    response['X-Content-Type-Options'] = 'nosniff'
    return response
