from django.urls import path
from . import maintenance_views as views

urlpatterns = [
    path("release-verifications/", views.release_verification_list),
    path("release-verifications/<int:usage_id>/mark/", views.release_verification_action, {"operation": "mark"}),
    path("release-verifications/<int:usage_id>/verify/", views.release_verification_action, {"operation": "verify"}),
    path("release-verifications/<int:usage_id>/proxy/", views.release_verification_action, {"operation": "proxy"}),
    path("release-verification-requests/<uuid:request_id>/", views.release_verification_receipt),
    path("faults/", views.fault_collection),
    path("faults/<int:issue_id>/repair/", views.fault_repair),
    path("fault-requests/<uuid:request_id>/", views.fault_receipt),
    path("plans/", views.plans),
    path("plans/<int:plan_id>/", views.detail),
    path("plans/<int:plan_id>/versions/", views.version),
    path("plans/<int:plan_id>/activate/", views.activate),
    path("confirmations/", views.confirmations),
    path("confirmations/<int:plan_id>/decision/", views.decision),
]
