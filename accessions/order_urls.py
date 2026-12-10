"""The order and worklist pages, in the accessions namespace (accessions.urls adds them)."""

from django.urls import path

from . import order_views as views

urlpatterns = [
    path("specimens/<int:pk>/orders/new/", views.order_add, name="order-add"),
    path("specimens/<int:pk>/orders/panel/", views.order_panel_add, name="order-panel"),
    path("orders/<int:pk>/", views.order_detail, name="order-detail"),
    path("orders/<int:pk>/cancel/", views.order_cancel, name="order-cancel"),
    path("worklists/", views.worklist_index, name="worklists"),
    path("worklists/<int:pk>/", views.worklist, name="worklist"),
]
