from django.urls import path
from . import views

app_name = "maintenances"

urlpatterns = [
    path("", views.maintenances_view, name="index"),
    path("api/dashboard/", views.maintenance_dashboard_data, name="dashboard_data"),
    path("api/export/", views.maintenance_export_api, name="api-export"),
    path("api/receive/<int:machine_id>/", views.receive_machine, name="receive_machine"),
    path(
        "api/sync-under-maintenance/",
        views.receive_under_maintenance_machine,
        name="sync_under_maintenance",
    ),
    path(
        "api/records/<int:record_id>/status/",
        views.update_maintenance_status,
        name="update_maintenance_status",
    ),
    path("api/send-to-app/", views.send_maintenance_to_financ_app, name="api-send-to-app"),
]