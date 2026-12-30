from django.urls import include, path

from . import views

# Root urlconf for the events domain; include() gives it the "events" namespace.
patterns = [
    path("", views.index, name="index"),
    path("events/<int:id>/", views.eventpage_by_id),
    path("events/<slug:slug>/", views.eventpage, name="eventpage"),
    path("events/<slug:slug>/tickets/", views.checkout_tickets, name="checkout_tickets"),
    path("events/<slug:slug>/tickets/gegevens/", views.checkout_details, name="checkout_details"),
    path("events/<slug:slug>/tickets/overzicht/", views.checkout_overview, name="checkout_overview"),
    path("events/<slug:slug>/bedankt/", views.checkout_success, name="checkout_success"),
    path("ticket/<int:payment_id>/success/", views.legacy_payment_success),
    path("beleid/", views.beleid, name="beleid"),
    path("mollie-webhook/", views.mollie_webhook, name="mollie_webhook"),
    path("admin/", views.redirect_to_care, name="admin_redirect"),
]

urlpatterns = [path("", include((patterns, "events")))]
