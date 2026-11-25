from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme

from .forms import EmailLoginForm, ProfileForm, SignupForm
from .models import Player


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
    if request.method != 'POST':
        form = SignupForm()
    else:
        form = SignupForm(data=request.POST)
        if form.is_valid():
            new_user = form.save()
            login(request, new_user, backend='users.backends.EmailBackend')
            messages.success(request, 'Welcome! Your player account is ready.')
            return redirect(nxt or 'events:home')
    return render(request, 'registration/register.html', {'form': form, 'next': nxt})


@login_required
def profile(request):
    player, _ = Player.objects.get_or_create(
        user=request.user,
        defaults={'display_name': request.user.get_full_name() or request.user.email or request.user.username})
    nxt = safe_next(request)
    if request.method == 'POST':
        form = ProfileForm(request.POST, instance=player)
        if form.is_valid():
            form.save()
            messages.success(request, 'Profile saved.')
            return redirect(nxt or 'users:profile')
    else:
        form = ProfileForm(instance=player)
    return render(request, 'registration/profile.html', {'form': form, 'next': nxt})
