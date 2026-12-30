from django.db import migrations, models


def forwards(apps, schema_editor):
    from django.utils.text import slugify

    Event = apps.get_model("events", "Event")
    Payment = apps.get_model("events", "Payment")
    Participant = apps.get_model("events", "Participant")

    taken = set()
    for event in Event.objects.order_by("pk"):
        base = slugify(event.title)[:40] or f"event-{event.pk}"
        slug, n = base, 2
        while slug in taken:
            slug, n = f"{base}-{n}", n + 1
        taken.add(slug)
        event.slug = slug
        event.status = "published"  # existing events were all public
        event.save(update_fields=["slug", "status"])

    for payment in Payment.objects.filter(event__isnull=True):
        participant = Participant.objects.filter(payment=payment).select_related("ticket").first()
        if participant:
            payment.event_id = participant.ticket.event_id
            payment.save(update_fields=["event"])



class Migration(migrations.Migration):
    # Separate from 0018 so data updates and schema changes run in different transactions on Postgres.
    dependencies = [("events", "0018_events_rework")]

    operations = [
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
