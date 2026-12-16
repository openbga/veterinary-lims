from django.urls import path

from . import bulk_views, official_views, views

app_name = "accessions"
urlpatterns = [
    path("", views.accession_list, name="list"),
    path("new/", views.accession_receive, name="receive"),
    path("new/animals/", bulk_views.receive, name="bulk-receive"),
    path("numbering/", views.numbering_edit, name="numbering"),
    path("<int:pk>/", views.accession_detail, name="detail"),
    path("<int:pk>/official-form/", official_views.official_form, name="official-form"),
    path("<int:pk>/correct/", views.accession_correct, name="correct"),
    path("<int:pk>/cancel/", views.accession_cancel, name="cancel"),
]

# Specimens and rejection reasons (the specimens item).
from .specimen_urls import urlpatterns as specimen_urlpatterns  # noqa: E402

urlpatterns += specimen_urlpatterns

# Ordered tests and section worklists (the order tests item).
from .order_urls import urlpatterns as order_urlpatterns  # noqa: E402

urlpatterns += order_urlpatterns
