from django.urls import path

from . import call_views, review_views, views

app_name = "results"

urlpatterns = [
    path("worklists/", views.worklist_index, name="worklists"),
    path("worklists/<int:pk>/", views.worklist, name="worklist"),
    path("orders/<int:pk>/", views.order_page, name="order"),
    path("orders/<int:pk>/enter/", views.enter, name="enter"),
    path("orders/<int:pk>/comment/", views.comment, name="comment"),
    path("orders/<int:pk>/complete/", views.complete, name="complete"),
    path("orders/<int:pk>/review/", review_views.review, name="review"),
    path("review/", review_views.review_queue_page, name="review-queue"),
    path("returned/", review_views.returned_page, name="returned"),
    path("critical/", call_views.critical_results, name="critical-results"),
    path("accessions/<int:pk>/calls/", call_views.call_log, name="call-log"),
    path("accessions/<int:pk>/calls/new/", call_views.call_form, name="record-call"),
    path(
        "accessions/<int:pk>/calls/<int:call_id>/correct/",
        call_views.call_form,
        name="correct-call",
    ),
]
