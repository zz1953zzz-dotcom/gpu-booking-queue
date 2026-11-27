from django.urls import include, path

from devices.views import (
    cancel_reservation, change_reservation, release_usage, reservation_list, start_reservation,
    submit_application, update_usage_estimate, usage_list, extend_usage, notification_list,
    query_application, retry_application, waits, query_wait_request, claim_allocation_detail, claim_allocation,
    cancel_wait, query_wait_cancel_request, preview_maintenance,
)


urlpatterns = [
    path("api/auth/", include("accounts.urls")),
    path("api/coordination/", include("devices.coordination_urls")),
    path("api/maintenance/preview/", preview_maintenance),
    path("api/maintenance/", include("devices.maintenance_urls")),
    path("api/devices/", include("devices.urls")),
    path("api/applications/", submit_application),
    path("api/applications/<uuid:request_id>/", query_application),
    path("api/applications/<uuid:request_id>/retry/", retry_application),
    path("api/waits/", waits),
    path("api/waits/<int:wait_id>/cancel/", cancel_wait),
    path("api/wait-cancel-requests/<uuid:request_id>/", query_wait_cancel_request),
    path("api/wait-requests/<uuid:request_id>/", query_wait_request),
    path("api/claim-allocations/<int:allocation_id>/", claim_allocation_detail),
    path("api/claim-allocations/<int:allocation_id>/claim/", claim_allocation),
    path("api/reservations/", reservation_list),
    path("api/reservations/<int:reservation_id>/", change_reservation),
    path("api/reservations/<int:reservation_id>/cancel/", cancel_reservation),
    path("api/reservations/<int:reservation_id>/start/", start_reservation),
    path("api/uses/", usage_list),
    path("api/notifications/", notification_list),
    path("api/notifications/<int:notification_id>/", notification_list),
    path("api/uses/<int:usage_id>/estimate/", update_usage_estimate),
    path("api/uses/<int:usage_id>/release/", release_usage),
    path("api/uses/<int:usage_id>/extend/", extend_usage),
]
