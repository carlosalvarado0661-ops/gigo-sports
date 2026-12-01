from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend
from django.core.exceptions import PermissionDenied


class EmailBackend(ModelBackend):
    """Log in with an email address (case-insensitive) and password."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        email = kwargs.get('email') or username
        if not email or password is None:
            return None
        from .throttle import login_blocked
        if login_blocked(request, email):
            request.login_blocked = True
            raise PermissionDenied      # stops every other backend too
        User = get_user_model()
        user = User.objects.filter(email__iexact=email.strip()).order_by('id').first()
        if user is None:
            User().set_password(password)  # keep timing similar for unknown emails
            return None
        if user.check_password(password) and self.user_can_authenticate(user):
            return user
        return None
