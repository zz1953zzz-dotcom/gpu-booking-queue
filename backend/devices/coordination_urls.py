from django.urls import path
from . import coordination_views as views

urlpatterns=[
    path("options/",views.options),path("plans/",views.plans),path("plans/<int:plan_id>/",views.detail),
    path("plans/<int:plan_id>/versions/",views.version),path("plans/<int:plan_id>/transfer/",views.transfer),
    path("plans/<int:plan_id>/execute/",views.execute),path("confirmations/",views.confirmations),
    path("confirmations/<int:plan_id>/decision/",views.decision),path("requests/<uuid:request_id>/",views.receipt),
]
