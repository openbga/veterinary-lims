from django.urls import path

from . import bulk_views, review_views, views

app_name = "results"

urlpatterns = [
    path(
        "accessions/<int:pk>/column/<int:revision>/<int:component>/",
        bulk_views.enter,
        name="bulk-entry",
    ),
    path("worklists/", views.worklist_index, name="worklists"),
    path("worklists/<int:pk>/", views.worklist, name="worklist"),
    path("orders/<int:pk>/", views.order_page, name="order"),
    path("orders/<int:pk>/enter/", views.enter, name="enter"),
    path("orders/<int:pk>/comment/", views.comment, name="comment"),
    path("orders/<int:pk>/complete/", views.complete, name="complete"),
    path("orders/<int:pk>/review/", review_views.review, name="review"),
    path("review/", review_views.review_queue_page, name="review-queue"),
    path("returned/", review_views.returned_page, name="returned"),
]
