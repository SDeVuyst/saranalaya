"""QR check-in, ported from Chudartz. QR payload: participant_id:<pk>seed:<seed>."""

import re

from django.urls import reverse

from .models import Participant, PaymentStatus

QR_RE = re.compile(r"participant_id:(\d+)\s*seed:(\w+)")


class AttendanceError(Exception):
    def __init__(self, message, status=400, admin_url=None):
        self.message = message
        self.status = status
        self.admin_url = admin_url
        super().__init__(message)


def parse_qr(raw):
    match = QR_RE.search(raw or "")
    if not match:
        raise AttendanceError("QR-code niet herkend. Probeer opnieuw te scannen.")
    return int(match.group(1)), match.group(2)


def check_in(raw, event_id=None):
    participant_id, seed = parse_qr(raw)
    participant = Participant.objects.select_related("payment", "ticket__event").filter(pk=participant_id).first()
    if participant is None or seed != participant.random_seed:
        raise AttendanceError("Deze QR-code is ongeldig of gewijzigd.", status=404)

    admin_url = reverse("admin:events_participant_change", args=[participant.pk])

    def reject(message):
        raise AttendanceError(message, admin_url=admin_url)

    if participant.payment is not None and participant.payment.status != PaymentStatus.PAID:
        reject("Dit ticket is niet betaald.")
    if event_id and participant.ticket.event_id != int(event_id):
        reject(f"Dit ticket hoort bij een ander evenement: {participant.ticket.event}.")
    if participant.attended:
        reject(f"Dit ticket is al gebruikt ({participant}).")

    message = f"{participant} · {participant.ticket.title}"
    # Extras belong to the whole order: hand them out to the first person of the order who arrives.
    if participant.payment and not participant.payment.participant_set.filter(attended=True).exists():
        extras = ", ".join(str(e) for e in participant.payment.extras.select_related("extra"))
        if extras:
            message += f" · Geef ook mee: {extras}"

    participant.attended = True
    participant.save(update_fields=["attended"])
    return {
        "success": True,
        "message": message,
        "event": str(participant.ticket.event),
        "admin_url": admin_url,
    }
