"""Ticket checkout: the 3-step wizard state (kept in the session), validation, discount codes and
payment creation. Ported from the Chudartz ticket wizard."""

from decimal import Decimal

from django.db import transaction
from django.urls import reverse

from .models import DiscountCode, Event, Participant, Payment, PaymentStatus, Ticket
from .payment import MollieClient

STEPS = [(1, "Tickets", "events:checkout_tickets"), (2, "Gegevens", "events:checkout_details"), (3, "Overzicht", "events:checkout_overview")]


class CheckoutError(Exception):
    pass


# --- wizard state -------------------------------------------------------------

def _key(event):
    return f"checkout_{event.pk}"


def pending_key(event):
    return f"checkout_pending_{event.pk}"


def get_data(request, event):
    return request.session.get(_key(event), {})


def set_data(request, event, data):
    request.session[_key(event)] = data
    request.session.modified = True


def clear_data(request, event):
    request.session.pop(_key(event), None)


def get_quantities(data):
    return {int(k): int(v) for k, v in data.get("quantities", {}).items() if int(v) > 0}


def steps_context(current):
    return [{"number": n, "label": label, "url_name": url, "reachable": n < current, "current": n == current} for n, label, url in STEPS]


def available_tickets(event):
    return event.ticket_set.filter(disabled=False)


# --- validation & pricing -----------------------------------------------------

def validate_selection(event, quantities):
    if not event.sales_open:
        raise CheckoutError("De ticketverkoop voor dit evenement is gesloten.")
    if not quantities:
        raise CheckoutError("Kies minstens één ticket.")

    tickets = {t.pk: t for t in available_tickets(event).filter(pk__in=quantities)}
    total = 0
    for ticket_id, qty in quantities.items():
        ticket = tickets.get(ticket_id)
        if ticket is None:
            raise CheckoutError("Eén of meer tickets zijn niet meer beschikbaar.")
        if qty < 0:
            raise CheckoutError("Ongeldig aantal tickets.")
        if qty > ticket.max_per_order:
            raise CheckoutError(f"Je kan maximaal {ticket.max_per_order} × {ticket.title} per bestelling kopen.")
        if qty > ticket.remaining_tickets:
            raise CheckoutError(f"Er zijn nog maar {ticket.remaining_tickets} tickets '{ticket.title}' beschikbaar.")
        total += qty

    if total < 1:
        raise CheckoutError("Kies minstens één ticket.")
    if total > event.remaining_tickets:
        raise CheckoutError(f"Er zijn nog maar {event.remaining_tickets} tickets beschikbaar voor dit evenement.")
    return tickets


def _lines(event, quantities):
    tickets = Ticket.objects.filter(event=event, pk__in=quantities).order_by("order", "pk")
    return [(t, quantities[t.pk], (quantities[t.pk] * t.price.amount).quantize(Decimal("0.01"))) for t in tickets]


def subtotal(event, quantities):
    return sum((amount for _t, _q, amount in _lines(event, quantities)), Decimal("0.00"))


def validate_discount(code, event, quantities):
    """Returns (DiscountCode or None, discount amount)."""
    code = (code or "").strip()
    if not code:
        return None, Decimal("0")

    discount = DiscountCode.objects.filter(code__iexact=code).first()
    if discount is None:
        raise CheckoutError("Deze kortingscode bestaat niet.")
    if not discount.is_valid_now():
        raise CheckoutError("Deze kortingscode is niet (meer) geldig.")

    event_ids = set(discount.events.values_list("pk", flat=True))
    if event_ids and event.pk not in event_ids:
        raise CheckoutError("Deze kortingscode is niet geldig voor dit evenement.")

    lines = _lines(event, quantities)
    total = sum((amount for _t, _q, amount in lines), Decimal("0.00"))
    if discount.min_order_amount and total < discount.min_order_amount:
        raise CheckoutError(f"Deze kortingscode geldt vanaf een bestelling van €{discount.min_order_amount}.")

    ticket_ids = set(discount.tickets.values_list("pk", flat=True))
    eligible = sum((amount for t, _q, amount in lines if not ticket_ids or t.pk in ticket_ids), Decimal("0.00"))
    if ticket_ids and not eligible:
        raise CheckoutError("Deze kortingscode is niet geldig voor de gekozen tickets.")

    return discount, discount.calculate_discount(eligible)


def price_breakdown(event, quantities, discount=None, discount_amount=Decimal("0")):
    rows = [{"label": f"{qty}× {t.title}", "amount": amount} for t, qty, amount in _lines(event, quantities)]
    sub = sum((r["amount"] for r in rows), Decimal("0.00"))
    if discount and discount_amount > 0:
        rows.append({"label": f"Korting ({discount.code})", "amount": -discount_amount, "is_discount": True})
    return rows, sub, max(sub - discount_amount, Decimal("0.00"))


# --- finalize -----------------------------------------------------------------

def finalize(request, event, data):
    """Create payment + participants and return (payment, url to send the buyer to)."""
    quantities = get_quantities(data)

    with transaction.atomic():
        # Lock the event row so two buyers can't both take the last seats.
        Event.objects.select_for_update().get(pk=event.pk)
        validate_selection(event, quantities)
        discount, discount_amount = validate_discount(data.get("discount_code"), event, quantities)
        sub = subtotal(event, quantities)
        total = max(sub - discount_amount, Decimal("0.00"))

        payment = Payment.objects.create(
            event=event,
            first_name=data["first_name"],
            last_name=data["last_name"],
            mail=data["email"],
            amount=total,
            subtotal=sub,
            discount_amount=discount_amount,
            discount_code=discount,
        )
        for ticket_id, qty in quantities.items():
            for _ in range(qty):
                Participant.objects.create(first_name=data["first_name"], last_name=data["last_name"],
                                           mail=data["email"], payment=payment, ticket_id=ticket_id)

    success_url = request.build_absolute_uri(reverse("events:checkout_success", kwargs={"slug": event.slug}))

    if total <= 0:
        payment.status = PaymentStatus.PAID
        payment.save()  # sends the tickets
        return payment, success_url

    try:
        mollie_payment = MollieClient().create_mollie_payment(
            amount=total,
            description=f"Saranalaya - {event.title}",
            redirect_url=success_url,
            webhook_url=request.build_absolute_uri(reverse("events:mollie_webhook")),
        )
    except Exception as exc:
        # Release the seats again; otherwise an open payment holds them forever.
        payment.status = PaymentStatus.FAILED
        payment.save()
        raise CheckoutError("De betaling kon niet gestart worden. Probeer het later opnieuw.") from exc
    payment.mollie_id = mollie_payment.id
    payment.save()
    return payment, mollie_payment.checkout_url
