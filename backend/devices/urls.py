from django.urls import path

from . import views


urlpatterns = [
    path("", views.device_list, name="device-list"),
    path("search/", views.search, name="device-search"),
    path("register/", views.register, name="device-register"),
    path("<int:device_id>/missing/", views.update_missing, name="device-update-missing"),
]
