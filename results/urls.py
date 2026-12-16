from django.urls import path

from . import (
    bulk_views,
    call_views,
    case_views,
    narrative_views,
    order_image_views,
    pathology_views,
    review_views,
    views,
)

app_name = "results"

urlpatterns = [
    path(
        "accessions/<int:pk>/column/<int:revision>/<int:component>/",
        bulk_views.enter,
        name="bulk-entry",
    ),
    path("snippets/", narrative_views.snippet_list, name="snippets"),
    path("snippets/new/", narrative_views.snippet_form, name="snippet-create"),
    path("snippets/<int:pk>/", narrative_views.snippet_detail, name="snippet"),
    path("snippets/<int:pk>/edit/", narrative_views.snippet_form, name="snippet-edit"),
    path(
        "snippets/<int:pk>/retire/",
        narrative_views.snippet_form,
        {"retire": True},
        name="snippet-retire",
    ),
    path("pathology/", pathology_views.worklist, name="pathology-cases"),
    path("pathology/deadline/", pathology_views.deadline_form, name="preliminary-deadline"),
    path("orders/<int:pk>/assign/", pathology_views.assignment_form, name="case-assign"),
    path(
        "orders/<int:pk>/take/", pathology_views.assignment_form, {"claim": True}, name="case-take"
    ),
    path("worklists/", views.worklist_index, name="worklists"),
    path("worklists/<int:pk>/", views.worklist, name="worklist"),
    path("orders/<int:pk>/", views.order_page, name="order"),
    path("orders/<int:pk>/case/", case_views.case_detail, name="case"),
    path("orders/<int:pk>/case/open/", case_views.case_form, {"action": "open"}, name="case-open"),
    path(
        "orders/<int:pk>/case/summary/",
        case_views.case_form,
        {"action": "summary"},
        name="case-summary",
    ),
    path("orders/<int:pk>/case/sign/", case_views.case_form, {"action": "sign"}, name="case-sign"),
    path(
        "orders/<int:pk>/case/disposition/",
        case_views.case_form,
        {"action": "disposition"},
        name="case-disposition",
    ),
    path(
        "orders/<int:pk>/files/new/",
        order_image_views.file_form,
        {"action": "add"},
        name="file-add",
    ),
    path(
        "orders/<int:pk>/files/<int:file_id>/edit/",
        order_image_views.file_form,
        {"action": "change"},
        name="image-edit",
    ),
    path(
        "orders/<int:pk>/files/<int:file_id>/withdraw/",
        order_image_views.file_form,
        {"action": "withdraw"},
        name="file-withdraw",
    ),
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
