from django.urls import path

from . import views


urlpatterns = [
    path("csrf/", views.csrf_token),
    path("login/", views.login),
    path("me/", views.current_account),
    path("logout/", views.logout),
]
