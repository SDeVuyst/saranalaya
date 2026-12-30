from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone, translation

from . import checkout, themes
from .attendance import AttendanceError, check_in
from .models import (DiscountCode, DiscountType, Event, EventFAQ, Extra, OrderExtra, Participant, Payment, PaymentStatus,
                     Question, Ticket)
from .views import preview_token

EVENTS_HOST = {"HTTP_HOST": "vanakaam.be"}
ADMIN_HOST = {"HTTP_HOST": "care-india.be"}


def make_event(**kwargs):
    start = timezone.now() + timedelta(days=30)
    defaults = dict(title="Benefiet", slug="benefiet", status="published", start_date=start,
                    end_date=start + timedelta(hours=4), max_participants=10, location_short="Brugge",
                    description="<p>Mooi</p>", email_text="<p>Tot dan</p>", image="events/x.jpg")
    defaults.update(kwargs)
    return Event.objects.create(**defaults)


def make_ticket(event, **kwargs):
    defaults = dict(title="Volwassene", price=Decimal("20"), max_participants=8)
    defaults.update(kwargs)
    return Ticket.objects.create(event=event, **defaults)


def buyer():
    return {"first_name": "An", "last_name": "Peeters", "email": "an@example.com"}


class SelectionTests(TestCase):
    def setUp(self):
        self.event = make_event()
        self.ticket = make_ticket(self.event, max_per_order=5)

    def test_valid_selection(self):
        checkout.validate_selection(self.event, {self.ticket.pk: 2})

    def test_rejects_empty_and_too_many(self):
        for quantities in ({}, {self.ticket.pk: 0}, {self.ticket.pk: 6}):
            with self.assertRaises(checkout.CheckoutError):
                checkout.validate_selection(self.event, quantities)

    def test_rejects_more_than_remaining(self):
        Participant.objects.bulk_create([Participant(first_name="x", last_name="y", mail="x@y.be", ticket=self.ticket)
                                         for _ in range(7)])
        with self.assertRaisesMessage(checkout.CheckoutError, "nog maar 1"):
            checkout.validate_selection(self.event, {self.ticket.pk: 2})

    def test_unlimited_when_no_maximum(self):
        Event.objects.filter(pk=self.event.pk).update(max_participants=None)
        Ticket.objects.filter(pk=self.ticket.pk).update(max_participants=None)
        self.event.refresh_from_db()
        ticket = Ticket.objects.get(pk=self.ticket.pk)
        Participant.objects.bulk_create([Participant(first_name="x", last_name="y", mail="x@y.be", ticket=ticket)
                                         for _ in range(30)])
        self.assertIsNone(ticket.remaining_tickets)
        self.assertFalse(ticket.is_sold_out or self.event.is_sold_out)
        self.assertEqual(ticket.max_orderable, 5)
        checkout.validate_selection(self.event, {ticket.pk: 5})

    def test_extras_need_a_ticket_and_respect_stock(self):
        extra = Extra.objects.create(event=self.event, title="Drankjeton", price=Decimal("2"), stock=3)
        with self.assertRaises(checkout.CheckoutError):
            checkout.validate_selection(self.event, {}, {extra.pk: 1})
        with self.assertRaisesMessage(checkout.CheckoutError, "maximaal 3"):
            checkout.validate_selection(self.event, {self.ticket.pk: 1}, {extra.pk: 4})
        checkout.validate_selection(self.event, {self.ticket.pk: 1}, {extra.pk: 3})

    def test_event_limit_counts_across_tickets(self):
        other = make_ticket(self.event, title="Kind", max_participants=8)
        Participant.objects.bulk_create([Participant(first_name="x", last_name="y", mail="x@y.be", ticket=other)
                                         for _ in range(8)])
        with self.assertRaises(checkout.CheckoutError):
            checkout.validate_selection(self.event, {self.ticket.pk: 3})

    def test_failed_payments_release_seats(self):
        payment = Payment.objects.create(status=PaymentStatus.EXPIRED, event=self.event)
        Participant.objects.bulk_create([Participant(first_name="x", last_name="y", mail="x@y.be", ticket=self.ticket,
                                                     payment=payment) for _ in range(8)])
        self.assertEqual(self.ticket.remaining_tickets, 8)

    def test_closed_sales(self):
        for change in ({"status": "draft"}, {"enable_selling": False}, {"sales_end": timezone.now() - timedelta(hours=1)}):
            event = Event.objects.get(pk=self.event.pk)
            for k, v in change.items():
                setattr(event, k, v)
            with self.assertRaises(checkout.CheckoutError):
                checkout.validate_selection(event, {self.ticket.pk: 1})

    def test_disabled_ticket(self):
        self.ticket.disabled = True
        self.ticket.save()
        with self.assertRaises(checkout.CheckoutError):
            checkout.validate_selection(self.event, {self.ticket.pk: 1})


class DiscountTests(TestCase):
    def setUp(self):
        self.event = make_event()
        self.adult = make_ticket(self.event)
        self.child = make_ticket(self.event, title="Kind", price=Decimal("10"))
        self.q = {self.adult.pk: 2, self.child.pk: 1}  # 50 euro

    def test_percent_and_fixed(self):
        DiscountCode.objects.create(code="TIEN", amount=10)
        DiscountCode.objects.create(code="VIJF", amount=5, discount_type=DiscountType.FIXED)
        self.assertEqual(checkout.validate_discount("tien", self.event, self.q)[1], Decimal("5.00"))
        self.assertEqual(checkout.validate_discount("VIJF", self.event, self.q)[1], Decimal("5"))

    def test_fixed_never_exceeds_total(self):
        DiscountCode.objects.create(code="GROOT", amount=500, discount_type=DiscountType.FIXED)
        self.assertEqual(checkout.price_breakdown(self.event, self.q, *checkout.validate_discount("GROOT", self.event, self.q))[2], 0)

    def test_ticket_scope(self):
        code = DiscountCode.objects.create(code="KIND", amount=50)
        code.tickets.add(self.child)
        self.assertEqual(checkout.validate_discount("KIND", self.event, self.q)[1], Decimal("5.00"))
        with self.assertRaises(checkout.CheckoutError):
            checkout.validate_discount("KIND", self.event, {self.adult.pk: 1})

    def test_invalid_codes(self):
        DiscountCode.objects.create(code="OUD", amount=10, valid_until=timezone.now() - timedelta(days=1))
        DiscountCode.objects.create(code="OP", amount=10, max_uses=1, times_used=1)
        DiscountCode.objects.create(code="MIN", amount=10, min_order_amount=100)
        other = DiscountCode.objects.create(code="ANDER", amount=10)
        other.events.add(make_event(slug="ander"))
        for code in ("BESTAATNIET", "OUD", "OP", "MIN", "ANDER"):
            with self.assertRaises(checkout.CheckoutError, msg=code):
                checkout.validate_discount(code, self.event, self.q)

    def test_usage_counted_once_when_paid(self):
        code = DiscountCode.objects.create(code="TIEN", amount=10)
        payment = Payment.objects.create(event=self.event, discount_code=code, mail="a@b.be")
        Participant.objects.create(first_name="a", last_name="b", mail="a@b.be", ticket=self.adult, payment=payment)
        payment.status = PaymentStatus.PAID
        payment.save()
        payment.save()
        code.refresh_from_db()
        self.assertEqual(code.times_used, 1)
        self.assertEqual(len(mail.outbox), 1)


class CheckoutFlowTests(TestCase):
    def setUp(self):
        self.event = make_event()
        self.ticket = make_ticket(self.event)

    def _fill(self, ticket, qty=2, code=""):
        self.client.post(reverse("events:checkout_tickets", args=[self.event.slug], urlconf="events.urls"),
                         {f"ticket_{ticket.pk}": qty}, **EVENTS_HOST)
        data = buyer() | {"email_confirm": buyer()["email"]}
        self.client.post(reverse("events:checkout_details", args=[self.event.slug], urlconf="events.urls"), data, **EVENTS_HOST)
        return self.client.post(reverse("events:checkout_overview", args=[self.event.slug], urlconf="events.urls"),
                                {"discount_code": code}, **EVENTS_HOST)

    def test_free_order_is_paid_and_mailed(self):
        free = make_ticket(self.event, title="Gratis", price=Decimal("0"))
        response = self._fill(free)
        self.assertEqual(response.status_code, 302)
        payment = Payment.objects.get()
        self.assertEqual(payment.status, PaymentStatus.PAID)
        self.assertEqual(payment.participant_set.count(), 2)
        self.assertEqual(len(mail.outbox), 1)
        self.assertTrue(mail.outbox[0].attachments[0][1].startswith(b"%PDF"))

        page = self.client.get(response["Location"], **EVENTS_HOST)
        self.assertContains(page, "Bedankt")

    @patch("events.views.MollieClient")
    @patch("events.checkout.MollieClient")
    def test_paid_order_via_mollie_and_webhook(self, checkout_mollie, views_mollie):
        checkout_mollie.return_value.create_mollie_payment.return_value = SimpleNamespace(id="tr_1", checkout_url="https://mollie.test/pay")
        DiscountCode.objects.create(code="TIEN", amount=10)

        response = self._fill(self.ticket, code="TIEN")
        self.assertEqual(response["Location"], "https://mollie.test/pay")
        payment = Payment.objects.get()
        self.assertEqual((payment.subtotal, payment.discount_amount, payment.amount.amount), (Decimal("40"), Decimal("4"), Decimal("36")))
        self.assertEqual(checkout_mollie.return_value.create_mollie_payment.call_args.kwargs["amount"], Decimal("36.00"))
        self.assertEqual(len(mail.outbox), 0)

        views_mollie.return_value.client.payments.get.return_value = SimpleNamespace(status="paid")
        webhook = reverse("events:mollie_webhook", urlconf="events.urls")
        for _ in range(2):
            self.assertEqual(self.client.post(webhook, {"id": "tr_1"}, **EVENTS_HOST).status_code, 200)
        payment.refresh_from_db()
        self.assertEqual(payment.status, PaymentStatus.PAID)
        self.assertEqual(len(mail.outbox), 1)

    @patch("events.checkout.MollieClient")
    def test_mollie_failure_releases_seats(self, checkout_mollie):
        checkout_mollie.return_value.create_mollie_payment.side_effect = RuntimeError("down")
        response = self._fill(self.ticket)
        self.assertContains(response, "niet gestart worden")
        self.assertEqual(Payment.objects.get().status, PaymentStatus.FAILED)
        self.assertEqual(self.ticket.remaining_tickets, 8)

    def test_steps_redirect_when_skipped(self):
        response = self.client.get(reverse("events:checkout_overview", args=[self.event.slug], urlconf="events.urls"), **EVENTS_HOST)
        self.assertRedirects(response, reverse("events:checkout_tickets", args=[self.event.slug], urlconf="events.urls"),
                             fetch_redirect_response=False)

    @patch("events.checkout.MollieClient")
    def test_extras_and_questions(self, checkout_mollie):
        checkout_mollie.return_value.create_mollie_payment.return_value = SimpleNamespace(id="tr_2", checkout_url="https://mollie.test/pay")
        extra = Extra.objects.create(event=self.event, title="Drankjeton", price=Decimal("2"))
        menu = Question.objects.create(event=self.event, label="Menu", kind=Question.CHOICE, choices="Vlees\nVegetarisch", required=True)
        news = Question.objects.create(event=self.event, label="Nieuwsbrief", kind=Question.CHECKBOX)
        url = lambda name: reverse(f"events:{name}", args=[self.event.slug], urlconf="events.urls")  # noqa: E731

        page = self.client.get(url("checkout_tickets"), **EVENTS_HOST)
        self.assertContains(page, f'name="extra_{extra.pk}"')
        self.client.post(url("checkout_tickets"), {f"ticket_{self.ticket.pk}": 1, f"extra_{extra.pk}": 3}, **EVENTS_HOST)
        details = buyer() | {"email_confirm": buyer()["email"]}
        response = self.client.post(url("checkout_details"), details, **EVENTS_HOST)
        self.assertContains(response, "Menu")
        self.assertEqual(response.status_code, 200)  # required question missing
        self.client.post(url("checkout_details"), details | {f"q_{menu.pk}": "Vegetarisch", f"q_{news.pk}": "on"}, **EVENTS_HOST)
        overview = self.client.get(url("checkout_overview"), **EVENTS_HOST)
        self.assertContains(overview, "3× Drankjeton")
        self.assertContains(overview, "Vegetarisch")

        self.client.post(url("checkout_overview"), {"discount_code": ""}, **EVENTS_HOST)
        payment = Payment.objects.get()
        self.assertEqual(payment.amount.amount, Decimal("26"))
        self.assertEqual(payment.answers, [["Menu", "Vegetarisch"], ["Nieuwsbrief", "Ja"]])
        self.assertEqual(str(OrderExtra.objects.get(payment=payment)), "3× Drankjeton")
        self.assertEqual(payment.participant_set.count(), 1)

    def test_mismatched_email(self):
        self.client.post(reverse("events:checkout_tickets", args=[self.event.slug], urlconf="events.urls"),
                         {f"ticket_{self.ticket.pk}": 1}, **EVENTS_HOST)
        response = self.client.post(reverse("events:checkout_details", args=[self.event.slug], urlconf="events.urls"),
                                    buyer() | {"email_confirm": "other@example.com"}, **EVENTS_HOST)
        self.assertContains(response, "komen niet overeen")


class EventPageTests(TestCase):
    def setUp(self):
        self.event = make_event()
        make_ticket(self.event, benefits="Drankje\n- Parking")
        EventFAQ.objects.create(event=self.event, question="Parking?", answer="Ja")
        self.url = reverse("events:eventpage", args=[self.event.slug], urlconf="events.urls")

    def test_every_theme_renders(self):
        for key in themes.THEMES:
            Event.objects.filter(pk=self.event.pk).update(theme=key, **themes.THEMES[key]["defaults"])
            response = self.client.get(self.url, **EVENTS_HOST)
            self.assertContains(response, f"theme-{key}", msg_prefix=key)
            self.assertContains(response, "Veelgestelde vragen")

    def test_every_header_layout_and_media_renders(self):
        for layout, _ in Event.LAYOUT_CHOICES:
            for media, _ in Event.HERO_CHOICES:
                Event.objects.filter(pk=self.event.pk).update(hero_layout=layout, hero_style=media)
                response = self.client.get(self.url, **EVENTS_HOST)
                label = f"{layout}/{media}"
                self.assertContains(response, f"layout-{layout}", msg_prefix=label)
                # Cover puts the media behind the text, the others beside or below it.
                self.assertEqual(b"hero__overlay" in response.content, layout == "cover", label)
                self.assertEqual(b"hero__aside" in response.content, layout != "cover", label)
                if layout != "cover" and media == "gradient":
                    self.assertContains(response, "hero__aside--date", msg_prefix=label)
                    day = timezone.localtime(self.event.start_date).day
                    self.assertContains(response, f'<span class="hero__day">{day}</span>', msg_prefix=label)

    def test_draft_needs_preview_token_and_accepts_design_overrides(self):
        Event.objects.filter(pk=self.event.pk).update(status="draft")
        self.assertEqual(self.client.get(self.url, **EVENTS_HOST).status_code, 404)
        response = self.client.get(self.url, {"preview": preview_token(self.event), "theme": "gala", "color_primary": "#123456",
                                              "color_mode": "nonsense"}, **EVENTS_HOST)
        self.assertContains(response, "theme-gala")
        self.assertContains(response, "#123456")
        self.assertContains(response, "mode-dark")  # invalid value ignored
        self.assertContains(response, "nog niet gepubliceerd")

    def test_old_id_url_redirects(self):
        response = self.client.get(f"/events/{self.event.pk}/", **EVENTS_HOST)
        self.assertRedirects(response, self.url, status_code=301, fetch_redirect_response=False)

    def test_index_redirects_to_only_upcoming_event(self):
        self.assertRedirects(self.client.get("/", **EVENTS_HOST), self.url, fetch_redirect_response=False)
        make_event(slug="tweede", title="Tweede")
        self.assertContains(self.client.get("/", **EVENTS_HOST), "Tweede")


class CheckInTests(TestCase):
    def setUp(self):
        self.event = make_event()
        self.ticket = make_ticket(self.event)
        self.payment = Payment.objects.create(event=self.event, status=PaymentStatus.PAID)
        self.participant = Participant.objects.create(first_name="An", last_name="P", mail="a@b.be",
                                                      ticket=self.ticket, payment=self.payment)

    def test_check_in_once(self):
        self.assertTrue(check_in(self.participant.qr_payload, self.event.pk)["success"])
        with self.assertRaisesMessage(AttendanceError, "al gebruikt"):
            check_in(self.participant.qr_payload)

    def test_rejections(self):
        with self.assertRaises(AttendanceError):
            check_in("garbage")
        with self.assertRaises(AttendanceError):
            check_in(f"participant_id:{self.participant.pk}seed:wrong")
        with self.assertRaisesMessage(AttendanceError, "ander evenement"):
            check_in(self.participant.qr_payload, make_event(slug="x").pk)
        Payment.objects.filter(pk=self.payment.pk).update(status=PaymentStatus.OPEN)
        with self.assertRaisesMessage(AttendanceError, "niet betaald"):
            check_in(self.participant.qr_payload)

    def test_extras_given_to_first_arrival(self):
        extra = Extra.objects.create(event=self.event, title="Drankjeton", price=Decimal("2"))
        OrderExtra.objects.create(payment=self.payment, extra=extra, quantity=10, unit_price=2)
        second = Participant.objects.create(first_name="B", last_name="P", mail="a@b.be", ticket=self.ticket, payment=self.payment)
        self.assertIn("Geef ook mee: 10× Drankjeton", check_in(self.participant.qr_payload)["message"])
        self.assertNotIn("Drankjeton", check_in(second.qr_payload)["message"])

    def test_pdf_has_all_tickets(self):
        Participant.objects.create(first_name="B", last_name="P", mail="a@b.be", ticket=self.ticket, payment=self.payment)
        self.assertTrue(self.payment.generate_ticket(for_email=True).getvalue().startswith(b"%PDF"))


class AdminTests(TestCase):
    def setUp(self):
        self.event = make_event()
        ticket = make_ticket(self.event)
        payment = Payment.objects.create(event=self.event, status=PaymentStatus.PAID, amount=Decimal("20"), mail="a@b.be")
        self.participant = Participant.objects.create(first_name="An", last_name="P", mail="a@b.be", ticket=ticket, payment=payment)
        self.user = User.objects.create_superuser("admin", "admin@example.com", "pw")

    def test_pages_load(self):
        self.client.force_login(self.user)
        urls = [
            reverse("admin:index"),
            reverse("admin:events_event_changelist"),
            reverse("admin:events_event_add"),
            reverse("admin:events_event_change", args=[self.event.pk]),
            reverse("admin:events_event_stats", args=[self.event.pk]),
            reverse("admin:events_event_scanner"),
            reverse("admin:events_participant_changelist"),
            reverse("admin:events_payment_changelist"),
            reverse("admin:events_participant_change", args=[self.participant.pk]),
            reverse("admin:events_payment_change", args=[self.participant.payment.pk]),
            reverse("admin:events_participant_changelist") + f"?ticket__event__id__exact={self.event.pk}",
            reverse("admin:events_discountcode_changelist"),
            reverse("admin:events_discountcode_add"),
        ]
        for url in urls:
            self.assertEqual(self.client.get(url, **ADMIN_HOST).status_code, 200, url)

    def test_event_form_has_one_tab_row(self):
        self.client.force_login(self.user)
        with translation.override("nl"):
            response = self.client.get(reverse("admin:events_event_change", args=[self.event.pk]), **ADMIN_HOST)
        for tab in ("Algemeen", "Verkoop", "Tickets", "Extra&#x27;s", "Vragen bij bestellen", "Inhoud", "FAQ", "Galerij", "Ontwerp"):
            self.assertContains(response, tab)
        self.assertContains(response, 'class="ev-tabs"', count=1)

    def test_check_in_endpoint_requires_staff(self):
        with translation.override("nl"):
            url = reverse("admin:events_event_check_in")
        body = {"qr": self.participant.qr_payload}
        self.assertEqual(self.client.post(url, body, content_type="application/json", **ADMIN_HOST).status_code, 302)
        self.client.force_login(self.user)
        response = self.client.post(url, body, content_type="application/json", **ADMIN_HOST)
        self.assertTrue(response.json()["success"])

    def test_csv_export(self):
        self.client.force_login(self.user)
        response = self.client.post(reverse("admin:events_participant_changelist"),
                                    {"action": "export_csv", "_selected_action": [self.participant.pk]}, **ADMIN_HOST)
        self.assertIn("An;P;a@b.be", response.content.decode("utf-8-sig"))
