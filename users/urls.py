from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

app_name = 'users'

urlpatterns = [
    path('login/', views.EmailLoginView.as_view(), name='login'),
    # Django's LogoutView only accepts POST (with CSRF) and redirects to LOGOUT_REDIRECT_URL.
    path('logout/', auth_views.LogoutView.as_view(), name='logout'),
    path('reset/', views.ResetView.as_view(), name='reset'),
    path('reset/sent/', views.ResetSentView.as_view(), name='reset_sent'),
    path('reset/<uidb64>/<token>/', views.ResetConfirmView.as_view(), name='reset_confirm'),
    path('register/', views.register, name='register'),
    path('profile/', views.profile, name='profile'),
    path('profile/edit/', views.profile_edit, name='profile_edit'),
    path('photo/', views.photo, name='photo'),
]
