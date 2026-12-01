from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

app_name = 'users'

urlpatterns = [
    path('login/', views.EmailLoginView.as_view(), name='login'),
    # Django's LogoutView only accepts POST (with CSRF) and redirects to LOGOUT_REDIRECT_URL.
    path('logout/', auth_views.LogoutView.as_view(), name='logout'),
    path('register/', views.register, name='register'),
    path('profile/', views.profile, name='profile'),
    path('profile/edit/', views.profile_edit, name='profile_edit'),
    path('photo/', views.photo, name='photo'),
]
