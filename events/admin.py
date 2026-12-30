import csv
import json
from datetime import timedelta
from decimal import Decimal
from io import BytesIO

from django import forms
from django.conf import settings
from django.contrib import admin, messages
from django.db.models import Count, Q, Sum
from django.db.models.functions import TruncDate
from django.http import HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import format_html, format_html_join
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_POST
from simple_history.admin import SimpleHistoryAdmin
from unfold.admin import ModelAdmin, StackedInline, TabularInline
from unfold.contrib.filters.admin import RelatedDropdownFilter
from unfold.decorators import action, display
from unfold.widgets import UnfoldAdminColorInputWidget, UnfoldAdminTextareaWidget

from admin_app.sites import saranalaya_admin_site

from . import attendance, themes
from .models import (DiscountCode, DiscountType, Event, EventFAQ, EventPhoto, EventStatus, Extra, OrderExtra, Participant,
                     Payment, PaymentStatus, Question, Ticket)
from .views import preview_token

PAYMENT_LABELS = {
    PaymentStatus.PAID: "success",
    PaymentStatus.OPEN: "warning",
    PaymentStatus.CANCELED: "danger",
    PaymentStatus.EXPIRED: "danger",
    PaymentStatus.FAILED: "danger",
}


def site_url(event, preview=False):
    url = f"{settings.EVENTS_SITE_URL}{event.get_absolute_url()}"
    return f"{url}?preview={preview_token(event)}" if preview else url


# WIDGETS #
class ThemePickerWidget(forms.RadioSelect):
    template_name = "events/admin/theme_picker.html"

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        context["themes"] = [
            {"key": key, "checked": key == (value or themes.DEFAULT_THEME), **t, **t["defaults"],
             "heading_font": themes.FONT_PAIRS[t["defaults"]["font_pair"]][1]}
            for key, t in themes.THEMES.items()
        ]
        context["defaults_json"] = json.dumps({k: t["defaults"] for k, t in themes.THEMES.items()})
        context["fonts_url"] = "https://fonts.googleapis.com/css2?" + "&".join(
            f"family={f[1].replace(' ', '+')}:wght@700" for f in themes.FONT_PAIRS.values()) + "&display=swap"
        return context


class EventAdminForm(forms.ModelForm):
    class Meta:
        model = Event
        fields = "__all__"
        widgets = {
            "theme": ThemePickerWidget,
            "color_primary": UnfoldAdminColorInputWidget,
            "color_accent": UnfoldAdminColorInputWidget,
        }

    def clean(self):
        data = super().clean()
        if data.get("start_date") and data.get("end_date") and data["end_date"] < data["start_date"]:
            self.add_error("end_date", _("The end date must be after the start date."))
        return data


# INLINES #
class TicketInline(StackedInline):
    model = Ticket
    extra = 0
    tab = True
    verbose_name = _("Ticket")
    verbose_name_plural = _("Tickets")
    fields = (("title", "subtitle"), ("price", "icon"), ("max_participants", "max_per_order"), "benefits", "description",
              ("access_start", "access_end"), ("order", "disabled"))
    ordering_field = "order"
    hide_ordering_field = True
    tab_after_sales = True  # position in the event form's tab row, see _tabs.html


class ExtraInline(StackedInline):
    model = Extra
    extra = 0
    tab = True
    tab_after_sales = True
    fields = (("title", "price"), "description", ("stock", "max_per_order"), ("icon", "disabled"), "order")
    ordering_field = "order"
    hide_ordering_field = True


class QuestionInline(StackedInline):
    model = Question
    extra = 0
    tab = True
    tab_after_sales = True
    fields = (("label", "kind"), ("help_text", "required"), "choices", "order")
    ordering_field = "order"
    hide_ordering_field = True

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        if db_field.name == "choices":
            kwargs["widget"] = UnfoldAdminTextareaWidget(attrs={"rows": 4})
        return super().formfield_for_dbfield(db_field, request, **kwargs)


class PhotoInline(TabularInline):
    model = EventPhoto
    extra = 0
    tab = True
    fields = ("image", "caption", "order")
    ordering_field = "order"
    hide_ordering_field = True


class FAQInline(StackedInline):
    model = EventFAQ
    extra = 0
    tab = True
    verbose_name_plural = _("FAQ")
    fields = ("question", "answer", "order")
    ordering_field = "order"
    hide_ordering_field = True


class OrderExtraInline(TabularInline):
    model = OrderExtra
    extra = 0
    can_delete = False
    fields = readonly_fields = ("extra", "quantity", "unit_price")

    def has_add_permission(self, request, obj=None):
        return False


class PaymentParticipantInline(TabularInline):
    model = Participant
    extra = 0
    can_delete = False
    fields = ("first_name", "last_name", "ticket", "attended")
    readonly_fields = ("ticket",)
    show_change_link = True


# EVENTS #
@admin.register(Event, site=saranalaya_admin_site)
class EventAdmin(SimpleHistoryAdmin, ModelAdmin):
    form = EventAdminForm
    list_display = ("display_header", "display_status", "display_sales", "display_revenue", "display_checkins")
    list_filter = ("status",)
    search_fields = ("title", "subtitle", "location_short")
    prepopulated_fields = {"slug": ("title",)}
    readonly_fields = ("live_preview",)
    inlines = [TicketInline, ExtraInline, QuestionInline, PhotoInline, FAQInline]
    change_form_template = "events/admin/event_change_form.html"
    change_form_before_template = "events/admin/event_summary.html"
    warn_unsaved_form = True

    fieldsets = (
        (_("General"), {"classes": ["tab"], "fields": (
            ("title", "status"), ("subtitle", "slug"), ("start_date", "end_date"),
            "location_short", "location_long", "google_maps_embed_url")}),
        (_("Sales"), {"classes": ["tab"], "fields": (
            "enable_selling", ("sales_start", "sales_end"), "max_participants")}),
        (_("Content"), {"classes": ["tab"], "fields": (
            "description", "email_text", ("image", "hero_video"),
            ("show_about", "show_tickets", "show_location", "show_gallery", "show_faq"))}),
        (_("Design"), {"classes": ["tab"], "fields": (
            "theme", ("color_primary", "color_accent", "color_mode"), ("font_pair", "button_style"),
            ("hero_layout", "hero_style", "hero_overlay"), "live_preview")}),
    )

    class Media:
        js = ("events/admin/event_design.js",)
        css = {"all": ("events/admin/admin.css",)}

    def get_queryset(self, request):
        sold = Q(ticket__participant__payment__status=PaymentStatus.PAID) | Q(ticket__participant__payment__isnull=True,
                                                                             ticket__participant__isnull=False)
        return super().get_queryset(request).annotate(
            sold=Count("ticket__participant", filter=sold, distinct=True),
            checked_in=Count("ticket__participant", filter=Q(ticket__participant__attended=True), distinct=True),
        )

    @display(description=_("Event"), header=True, ordering="start_date")
    def display_header(self, obj):
        return obj.title, timezone.localtime(obj.start_date).strftime("%d/%m/%Y %H:%M") + f" · {obj.location_short}"

    @display(description=_("Status"), label={"published": "success", "draft": "warning", "past": "info"})
    def display_status(self, obj):
        if obj.status == EventStatus.PUBLISHED and obj.end_date < timezone.now():
            return "past", _("Finished")
        return obj.status, obj.get_status_display()

    @display(description=_("Sold"))
    def display_sales(self, obj):
        if not obj.max_participants:
            return format_html('<span class="text-sm">{} {}</span>', obj.sold, _("sold"))
        pct = min(round(100 * obj.sold / obj.max_participants), 100)
        return format_html(
            '<div class="w-40"><div class="flex justify-between text-xs mb-1"><span>{} / {}</span><span>{}%</span></div>'
            '<div class="ev-progress"><div style="width:{}%"></div></div></div>',
            obj.sold, obj.max_participants, pct, pct)

    @display(description=_("Revenue"))
    def display_revenue(self, obj):
        total = Payment.objects.filter(event=obj, status=PaymentStatus.PAID).aggregate(s=Sum("amount"))["s"] or 0
        return f"€ {total:,.2f}"

    @display(description=_("Checked in"))
    def display_checkins(self, obj):
        return f"{obj.checked_in} / {obj.sold}"

    @display(description=_("Live preview"))
    def live_preview(self, obj):
        if not obj or not obj.pk:
            return _("Save the event once to see a live preview here.")
        return format_html(
            '<div class="w-full"><p class="text-sm mb-2 text-base-500">{}</p>'
            '<iframe id="event-live-preview" data-src="{}" src="{}" class="w-full rounded border dark:border-base-700" '
            'style="height:720px;background:#fff"></iframe></div>',
            _("Changes to the design are shown here right away. They are only saved when you press Save."),
            site_url(obj, preview=True), site_url(obj, preview=True))

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        event = form.instance
        if event.is_published and not event.ticket_set.filter(disabled=False).exists():
            messages.warning(request, _("This event is published but has no tickets for sale."))

    # summary above the form
    def render_change_form(self, request, context, *args, obj=None, **kwargs):
        if obj:
            context.update(event_summary(obj))
            context["preview_url"] = site_url(obj, preview=True)
            context["public_url"] = site_url(obj)
            context["stats_url"] = reverse("admin:events_event_stats", args=[obj.pk])
        return super().render_change_form(request, context, *args, obj=obj, **kwargs)

    def get_urls(self):
        view = self.admin_site.admin_view
        return [
            path("<int:object_id>/stats/", view(self.stats_view), name="events_event_stats"),
            path("scanner/", view(self.scanner_view), name="events_event_scanner"),
            path("scanner/check-in/", view(require_POST(self.check_in_view)), name="events_event_check_in"),
        ] + super().get_urls()

    def stats_view(self, request, object_id):
        event = get_object_or_404(Event, pk=object_id)
        summary = event_summary(event)
        paid = Payment.objects.filter(event=event, status=PaymentStatus.PAID)

        per_day = {row["day"]: row["n"] for row in Participant.objects.filter(ticket__event=event, payment__status=PaymentStatus.PAID)
                   .annotate(day=TruncDate("payment__created_at")).values("day").annotate(n=Count("id"))}
        if per_day:
            start, end = min(per_day), max(max(per_day), min(timezone.localdate(), event.start_date.date()))
            days = [start + timedelta(days=i) for i in range((end - start).days + 1)][-60:]
        else:
            days = []
        chart = json.dumps({
            "labels": [d.strftime("%d/%m") for d in days],
            "datasets": [{"label": str(_("Tickets sold")), "data": [per_day.get(d, 0) for d in days],
                          "backgroundColor": "#9333ea"}],
        })

        discounts = (paid.exclude(discount_code=None).values("discount_code__code")
                     .annotate(n=Count("id"), total=Sum("discount_amount")).order_by("-n"))
        recent = list(Payment.objects.filter(event=event).order_by("-pk")[:10])
        for p in recent:
            p.label_type = PAYMENT_LABELS.get(p.status, "info")
        context = {
            **self.admin_site.each_context(request),
            **summary,
            "title": _("Statistics: %(event)s") % {"event": event.title},
            "event": event,
            "opts": self.model._meta,
            "chart": chart,
            "discounts": discounts,
            "recent_payments": recent,
            "participants_url": reverse("admin:events_participant_changelist") + f"?ticket__event__id__exact={event.pk}",
            "change_url": reverse("admin:events_event_change", args=[event.pk]),
        }
        return TemplateResponse(request, "events/admin/event_stats.html", context)

    def scanner_view(self, request):
        context = {
            **self.admin_site.each_context(request),
            "title": _("Ticket scanner"),
            "opts": self.model._meta,
            "events": Event.objects.filter(end_date__gte=timezone.now() - timedelta(days=2)).order_by("start_date"),
        }
        return TemplateResponse(request, "events/admin/scanner.html", context)

    def check_in_view(self, request):
        data = json.loads(request.body or "{}")
        try:
            return JsonResponse(attendance.check_in(data.get("qr", ""), data.get("event_id") or None))
        except attendance.AttendanceError as exc:
            return JsonResponse({"success": False, "message": exc.message, "admin_url": exc.admin_url}, status=exc.status)


def event_summary(event):
    participants = Participant.objects.filter(ticket__event=event)
    sold = participants.filter(Q(payment__status=PaymentStatus.PAID) | Q(payment__isnull=True)).count()
    pending = participants.filter(payment__status=PaymentStatus.OPEN).count()
    checked_in = participants.filter(attended=True).count()
    revenue = Payment.objects.filter(event=event, status=PaymentStatus.PAID).aggregate(s=Sum("amount"))["s"] or Decimal("0")
    tickets = []
    for t in event.ticket_set.all():
        t_sold = participants.filter(Q(payment__status=PaymentStatus.PAID) | Q(payment__isnull=True), ticket=t).count()
        tickets.append({"ticket": t, "sold": t_sold, "pct": min(round(100 * t_sold / t.max_participants), 100) if t.max_participants else 0})
    extras = [{"extra": e, "sold": e.orderextra_set.filter(payment__status=PaymentStatus.PAID).aggregate(n=Sum("quantity"))["n"] or 0}
              for e in event.extras.all()]
    remaining = event.remaining_tickets
    return {
        "extra_stats": extras,
        "summary": {
            "sold": sold, "pending": pending, "checked_in": checked_in, "revenue": revenue,
            "max": event.max_participants, "remaining": _("Unlimited") if remaining is None else remaining,
            "pct": min(round(100 * sold / event.max_participants), 100) if event.max_participants else 0,
            "sales_open": event.sales_open,
        },
        "ticket_stats": tickets,
    }


# PARTICIPANTS #
@admin.register(Participant, site=saranalaya_admin_site)
class ParticipantAdmin(SimpleHistoryAdmin, ModelAdmin):
    list_display = ["display_header", "display_event", "display_ticket", "payment_status", "attendance"]
    list_select_related = ("ticket__event", "payment")
    ordering = ("-id",)
    search_fields = ("first_name", "last_name", "mail", "payment__mollie_id")
    list_filter = (
        ("ticket__event", RelatedDropdownFilter),
        ("ticket", RelatedDropdownFilter),
        "payment__status",
        "attended",
    )
    list_filter_submit = True
    actions = ["export_csv", "mark_attended", "mark_not_attended"]
    actions_detail = ["generate_ticket", "generate_tickets", "generate_qr_code", "send_confirmation_email"]
    readonly_fields = ("random_seed", "display_event_link", "display_answers")
    fieldsets = (
        (None, {"fields": ("display_event_link", "ticket", ("first_name", "last_name"), "mail", "attended", "description")}),
        (_("Order and payment"), {"fields": ("payment", "display_answers", "random_seed")}),
    )

    def changelist_view(self, request, extra_context=None):
        # Filtered on one event: say so in the page title.
        event = Event.objects.filter(pk=request.GET.get("ticket__event__id__exact") or None).first()
        if event:
            extra_context = {**(extra_context or {}), "title": _("Participants: %(event)s") % {"event": event.title}}
        return super().changelist_view(request, extra_context)

    @display(description=_("Participant"), header=True, ordering="last_name")
    def display_header(self, obj):
        return f"{obj.first_name} {obj.last_name}", obj.mail

    @display(description=_("Event"), ordering="ticket__event__start_date")
    def display_event(self, obj):
        event = obj.ticket.event
        return format_html('<div class="font-semibold text-font-important-light dark:text-font-important-dark">{}</div>'
                           '<div class="text-xs text-base-500">{}</div>',
                           event.title, timezone.localtime(event.start_date).strftime("%d/%m/%Y"))

    @display(description=_("Ticket"), ordering="ticket__title")
    def display_ticket(self, obj):
        return obj.ticket.title

    @display(description=_("Event"))
    def display_event_link(self, obj):
        if not obj or not obj.pk:
            return "—"
        event = obj.ticket.event
        return format_html('<a class="font-semibold text-primary-600" href="{}">{}</a> · {}',
                           reverse("admin:events_event_change", args=[event.pk]), event.title,
                           timezone.localtime(event.start_date).strftime("%d/%m/%Y %H:%M"))

    @display(description=_("Answers"))
    def display_answers(self, obj):
        return answers_html(obj.payment.answers if obj and obj.payment else [])

    @display(description=_("Payment Status"), label=PAYMENT_LABELS | {"manual": "info"})
    def payment_status(self, obj):
        if obj.payment is None:
            return "manual", _("Manual")
        return obj.payment.status, obj.payment.get_status_display()

    @display(description=_("Attended"), label={True: "success", False: "danger"})
    def attendance(self, obj):
        return obj.attended, _("Yes") if obj.attended else _("No")

    @action(description=_("Export to CSV"), icon="download")
    def export_csv(self, request, queryset):
        response = HttpResponse(content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = 'attachment; filename="deelnemers.csv"'
        response.write("﻿")  # Excel needs the BOM for UTF-8
        writer = csv.writer(response, delimiter=";")
        participants = list(queryset.select_related("ticket__event", "payment").prefetch_related("payment__extras__extra"))
        questions = list(dict.fromkeys(q for p in participants if p.payment for q, _a in p.payment.answers))
        writer.writerow(["Voornaam", "Achternaam", "E-mail", "Evenement", "Ticket", "Betaling", "Aanwezig", "Extra's (bestelling)", *questions])
        for p in participants:
            answers = dict(p.payment.answers) if p.payment else {}
            extras = ", ".join(str(e) for e in p.payment.extras.all()) if p.payment else ""
            writer.writerow([p.first_name, p.last_name, p.mail, p.ticket.event, p.ticket.title,
                             p.payment.get_status_display() if p.payment else "Manueel", "ja" if p.attended else "nee",
                             extras, *(answers.get(q, "") for q in questions)])
        return response

    @action(description=_("Mark as attended"), icon="how_to_reg")
    def mark_attended(self, request, queryset):
        messages.success(request, _("%(n)s participants marked as attended.") % {"n": queryset.update(attended=True)})

    @action(description=_("Mark as not attended"), icon="person_remove")
    def mark_not_attended(self, request, queryset):
        messages.success(request, _("%(n)s participants marked as not attended.") % {"n": queryset.update(attended=False)})

    @action(description=_("Generate QR-code"), icon="qr_code")
    def generate_qr_code(self, request, object_id: int):
        participant = get_object_or_404(Participant, pk=object_id)
        buffer = BytesIO()
        participant.generate_qr_code().save(buffer, format="PNG")
        response = HttpResponse(buffer.getvalue(), content_type="image/png")
        response["Content-Disposition"] = f"attachment; filename=ticket_{object_id}_qr.png"
        return response

    @action(description=_("Generate All Tickets"), icon="picture_as_pdf")
    def generate_tickets(self, request, object_id: int):
        participant = get_object_or_404(Participant, pk=object_id)
        if participant.payment is None:
            return participant.generate_ticket()
        return participant.payment.generate_ticket()

    @action(description=_("Generate Ticket"), icon="confirmation_number")
    def generate_ticket(self, request, object_id: int):
        return get_object_or_404(Participant, pk=object_id).generate_ticket()

    @action(description=_("Send Confirmation Email"), icon="forward_to_inbox")
    def send_confirmation_email(self, request, object_id: int):
        participant = get_object_or_404(Participant, pk=object_id)
        if participant.payment is None:
            messages.error(request, _("This participant has no payment; download the ticket instead."))
        else:
            participant.payment.send_mail()
            messages.success(request, _("Confirmation email sent to %(mail)s.") % {"mail": participant.mail})
        return HttpResponseRedirect(reverse("admin:events_participant_change", args=[participant.pk]))


# PAYMENTS #
@admin.register(Payment, site=saranalaya_admin_site)
class PaymentAdmin(SimpleHistoryAdmin, ModelAdmin):
    list_display = ("display_header", "event", "amount", "display_discount", "payment_status", "created_at")
    list_select_related = ("event", "discount_code")
    list_filter = ("status", ("event", RelatedDropdownFilter))
    list_filter_submit = True
    search_fields = ("first_name", "last_name", "mail", "mollie_id")
    readonly_fields = ("mollie_id", "subtotal", "discount_amount", "discount_code", "created_at", "display_answers")
    exclude = ("answers",)
    inlines = [PaymentParticipantInline, OrderExtraInline]
    actions = ["resend_emails"]
    actions_detail = ["generate_ticket", "resend_email"]

    @display(description=_("Buyer"), header=True)
    def display_header(self, obj):
        return f"#{obj.pk} {obj.first_name or ''} {obj.last_name or ''}", obj.mail or ""

    @display(description=_("Discount"))
    def display_discount(self, obj):
        return f"− € {obj.discount_amount} ({obj.discount_code})" if obj.discount_code_id else "—"

    @display(description=_("Answers"))
    def display_answers(self, obj):
        return answers_html(obj.answers if obj else [])

    @display(description=_("Status"), label=PAYMENT_LABELS)
    def payment_status(self, obj):
        return obj.status, obj.get_status_display()

    @action(description=_("Generate Ticket"), icon="picture_as_pdf")
    def generate_ticket(self, request, object_id: int):
        return get_object_or_404(Payment, pk=object_id).generate_ticket()

    @action(description=_("Resend tickets"), icon="forward_to_inbox")
    def resend_email(self, request, object_id: int):
        payment = get_object_or_404(Payment, pk=object_id)
        if payment.status != PaymentStatus.PAID:
            messages.error(request, _("Only paid orders can receive tickets."))
        else:
            payment.send_mail()
            messages.success(request, _("Tickets sent to %(mail)s.") % {"mail": payment.mail})
        return HttpResponseRedirect(reverse("admin:events_payment_change", args=[payment.pk]))

    @action(description=_("Resend tickets"), icon="forward_to_inbox")
    def resend_emails(self, request, queryset):
        sent = 0
        for payment in queryset.filter(status=PaymentStatus.PAID):
            payment.send_mail()
            sent += 1
        messages.success(request, _("Tickets resent for %(n)s paid orders.") % {"n": sent})


# DISCOUNT CODES #
@admin.register(DiscountCode, site=saranalaya_admin_site)
class DiscountCodeAdmin(SimpleHistoryAdmin, ModelAdmin):
    list_display = ("code", "display_value", "display_usage", "valid_until", "display_active")
    list_filter = ("active", "discount_type")
    search_fields = ("code",)
    filter_horizontal = ("events", "tickets")
    readonly_fields = ("times_used",)

    class Media:
        css = {"all": ("events/admin/admin.css",)}
    fieldsets = (
        (None, {"fields": ("code", ("discount_type", "amount"), "active")}),
        (_("Limits"), {"fields": (("valid_from", "valid_until"), ("max_uses", "times_used"), "min_order_amount")}),
        (_("Applies to"), {"fields": ("events", "tickets")}),
    )

    @display(description=_("Discount"))
    def display_value(self, obj):
        return f"{obj.amount:g}%" if obj.discount_type == DiscountType.PERCENT else f"€ {obj.amount}"

    @display(description=_("Used"))
    def display_usage(self, obj):
        return f"{obj.times_used} / {obj.max_uses}" if obj.max_uses is not None else obj.times_used

    @display(description=_("Status"), label={True: "success", False: "danger"})
    def display_active(self, obj):
        valid = obj.is_valid_now()
        return valid, _("Valid") if valid else _("Not valid")


def answers_html(answers):
    if not answers:
        return "—"
    return format_html_join("", '<div class="mb-1"><span class="text-base-500">{}</span><br>{}</div>', answers)


def upcoming_events_summary():
    """Upcoming events with sales numbers, for the admin dashboard."""
    events = Event.objects.filter(end_date__gte=timezone.now()).order_by("start_date")[:4]
    rows = []
    for e in events:
        summary = event_summary(e)["summary"]
        rows.append({"event": e, "url": reverse("admin:events_event_change", args=[e.pk]),
                     "label": f"{summary['sold']} / {summary['max']}" if summary["max"] else str(summary["sold"]), **summary})
    return rows
