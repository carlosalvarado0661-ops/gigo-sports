from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_safe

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


def register(request):
    """Player signup. Returns the player to `next` (e.g. a registration) afterwards."""
    nxt = safe_next(request)
    if request.user.is_authenticated:
        return redirect(nxt or 'events:home')
    form = SignupForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        new_user = form.save()
        login(request, new_user, backend='users.backends.EmailBackend')
        messages.success(request, 'Welcome! Your player account is ready.')
        return redirect(nxt or 'events:home')
    return render(request, 'registration/register.html', {'form': form, 'next': nxt})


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
