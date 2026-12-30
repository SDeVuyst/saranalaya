import secrets
import string
from decimal import Decimal
from email.utils import formataddr

import qrcode
from ckeditor.fields import RichTextField
from django.conf import settings
from django.core.mail import EmailMessage
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Lower
from django.http import HttpResponse
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy
from djmoney.models.fields import MoneyField
from simple_history.models import HistoricalRecords

from . import themes
from .utils import helpers

hex_color = RegexValidator(r"^#[0-9a-fA-F]{6}$", _("Use a hex colour like #e55f09."))


class PaymentStatus:
    PAID = "paid"
    AUTHORIZED = "authorized"
    OPEN = "open"
    CANCELED = "canceled"
    EXPIRED = "expired"
    FAILED = "failed"

    CHOICES = [
        (PAID, pgettext_lazy("payment status", "Paid")),
        (OPEN, pgettext_lazy("payment status", "Open")),
        (CANCELED, pgettext_lazy("payment status", "Canceled")),
        (EXPIRED, pgettext_lazy("payment status", "Expired")),
        (FAILED, pgettext_lazy("payment status", "Failed")),
    ]

    # A participant holds a seat while its payment is paid or still pending; manual guests have no payment.
    SEAT_TAKEN = Q(payment__isnull=True) | Q(payment__status__in=[PAID, OPEN])


def _remaining(limit, used):
    """None = unlimited."""
    return None if limit is None else max(limit - used, 0)


class EventStatus:
    DRAFT = "draft"
    PUBLISHED = "published"
    CHOICES = [(DRAFT, _("Draft")), (PUBLISHED, _("Published"))]


class Event(models.Model):
    MODE_CHOICES = [("light", _("Light")), ("dark", _("Dark"))]
    HERO_CHOICES = [("video", _("Video")), ("image", _("Image")), ("gradient", _("Colour gradient"))]
    LAYOUT_CHOICES = [("cover", _("Full background")), ("split", _("Photo on the right")),
                      ("split-left", _("Photo on the left")), ("framed", _("Photo below the title"))]
    BUTTON_CHOICES = [("square", _("Square")), ("rounded", _("Rounded")), ("pill", _("Pill"))]

    class Meta:
        get_latest_by = "pk"
        ordering = ("-start_date",)
        verbose_name = _("Event")
        verbose_name_plural = _("Events")

    def __str__(self) -> str:
        return self.title

    # General
    title = models.CharField(max_length=100, verbose_name=_("Title"))
    subtitle = models.CharField(max_length=100, blank=True, verbose_name=_("Subtitle"))
    slug = models.SlugField(unique=True, verbose_name=_("URL name"), help_text=_("Used in the web address: vanakaam.be/events/<url-name>/"))
    status = models.CharField(max_length=10, choices=EventStatus.CHOICES, default=EventStatus.DRAFT, verbose_name=_("Status"))
    start_date = models.DateTimeField(verbose_name=_("Start Date"))
    end_date = models.DateTimeField(verbose_name=_("End Date"))
    location_short = models.CharField(max_length=50, verbose_name=_("Location (short)"))
    location_long = RichTextField(blank=True, verbose_name=_("Location (long)"))
    google_maps_embed_url = models.URLField(blank=True, verbose_name=_("Google Maps embed URL"), max_length=512)

    # Sales
    enable_selling = models.BooleanField(verbose_name=_("Enable Selling"), default=True)
    sales_start = models.DateTimeField(blank=True, null=True, verbose_name=_("Sales start"), help_text=_("Empty = immediately."))
    sales_end = models.DateTimeField(blank=True, null=True, verbose_name=_("Sales end"), help_text=_("Empty = until the event starts."))
    max_participants = models.PositiveIntegerField(null=True, blank=True, verbose_name=_("Max Participants"),
                                                   help_text=_("Empty = unlimited."))

    # Content
    description = RichTextField(verbose_name=_("Description"))
    email_text = RichTextField(verbose_name=_("Email Text"))
    image = models.ImageField(verbose_name=_("Image"), upload_to="events")
    hero_video = models.FileField(blank=True, upload_to="events/video", verbose_name=_("Hero video"), help_text=_("MP4. Empty = default video."))
    show_about = models.BooleanField(default=True, verbose_name=_("Show 'About' section"))
    show_tickets = models.BooleanField(default=True, verbose_name=_("Show tickets section"))
    show_location = models.BooleanField(default=True, verbose_name=_("Show location section"))
    show_gallery = models.BooleanField(default=True, verbose_name=_("Show gallery (if it has photos)"))
    show_faq = models.BooleanField(default=True, verbose_name=_("Show FAQ (if it has questions)"))

    # Design
    theme = models.CharField(max_length=20, choices=themes.THEME_CHOICES, default=themes.DEFAULT_THEME, verbose_name=_("Theme"))
    color_primary = models.CharField(max_length=7, default="#e55f09", validators=[hex_color], verbose_name=_("Primary colour"))
    color_accent = models.CharField(max_length=7, default="#f0a000", validators=[hex_color], verbose_name=_("Accent colour"))
    color_mode = models.CharField(max_length=5, choices=MODE_CHOICES, default="dark", verbose_name=_("Light / dark"))
    font_pair = models.CharField(max_length=20, choices=themes.FONT_CHOICES, default="outfit", verbose_name=_("Fonts"))
    hero_layout = models.CharField(max_length=12, choices=LAYOUT_CHOICES, default="cover", verbose_name=_("Header layout"))
    hero_style = models.CharField(max_length=10, choices=HERO_CHOICES, default="video", verbose_name=_("Header media"),
                                  help_text=_("With a colour gradient and a photo layout, the date is shown in place of the photo."))
    hero_overlay = models.PositiveSmallIntegerField(default=55, validators=[MaxValueValidator(90)], verbose_name=_("Header darkening (%)"),
                                                    help_text=_("Only for the full background layout."))
    button_style = models.CharField(max_length=10, choices=BUTTON_CHOICES, default="pill", verbose_name=_("Button shape"))

    history = HistoricalRecords(verbose_name=_("History"))

    def get_absolute_url(self):
        return reverse("events:eventpage", kwargs={"slug": self.slug}, urlconf="events.urls")

    @property
    def is_published(self):
        return self.status == EventStatus.PUBLISHED

    @property
    def is_in_future(self):
        return timezone.now() < self.start_date

    @property
    def is_same_day(self):
        tz = timezone.get_current_timezone()
        return self.start_date.astimezone(tz).date() == self.end_date.astimezone(tz).date()

    @property
    def participants_count(self):
        return Participant.objects.filter(PaymentStatus.SEAT_TAKEN, ticket__event=self).count()

    @property
    def remaining_tickets(self):
        return _remaining(self.max_participants, self.participants_count)

    @property
    def is_sold_out(self):
        tickets = [t for t in self.ticket_set.all() if not t.disabled]
        return self.remaining_tickets == 0 or not tickets or all(t.is_sold_out for t in tickets)

    @property
    def sales_open(self):
        now = timezone.now()
        return (
            self.is_published
            and self.enable_selling
            and now < (self.sales_end or self.start_date)
            and (self.sales_start is None or now >= self.sales_start)
            and not self.is_sold_out
        )

    @property
    def on_primary(self):
        """Readable text colour on top of the primary colour."""
        r, g, b = (int(self.color_primary[i:i + 2], 16) for i in (1, 3, 5))
        return "#111111" if (0.299 * r + 0.587 * g + 0.114 * b) > 150 else "#ffffff"

    @property
    def fonts(self):
        _label, heading, body = themes.FONT_PAIRS.get(self.font_pair, themes.FONT_PAIRS["outfit"])
        return {"heading": heading, "body": body, "url": themes.google_fonts_url(self.font_pair)}


class EventPhoto(models.Model):
    class Meta:
        ordering = ("order", "pk")
        verbose_name = _("Photo")
        verbose_name_plural = _("Gallery")

    def __str__(self):
        return self.caption or self.image.name.rsplit("/", 1)[-1]

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="photos")
    image = models.ImageField(upload_to="events/gallery", verbose_name=_("Image"))
    caption = models.CharField(max_length=200, blank=True, verbose_name=_("Caption"))
    order = models.PositiveSmallIntegerField(default=0, verbose_name=_("Order"))


class EventFAQ(models.Model):
    class Meta:
        ordering = ("order", "pk")
        verbose_name = _("Question")
        verbose_name_plural = _("FAQ")

    def __str__(self):
        return self.question

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="faqs")
    question = models.CharField(max_length=200, verbose_name=_("Question"))
    answer = models.TextField(verbose_name=_("Answer"))
    order = models.PositiveSmallIntegerField(default=0, verbose_name=_("Order"))


class Ticket(models.Model):
    class Meta:
        ordering = ("order", "pk")
        verbose_name = _("Ticket")
        verbose_name_plural = _("Tickets")

    def __str__(self) -> str:
        # The event is in the name so dropdowns in the admin are clear.
        return f"{self.title} ({self.event})"

    title = models.CharField(max_length=100, verbose_name=_("Title"))
    subtitle = models.CharField(max_length=100, blank=True, verbose_name=_("Subtitle"))
    icon = models.CharField(max_length=40, blank=True, default="ticket-perforated", verbose_name=_("Icon"),
                            help_text=_("Bootstrap icon name, see icons.getbootstrap.com (e.g. ticket-perforated, star, people)."))
    description = models.TextField(blank=True, verbose_name=_("Description"))
    benefits = models.TextField(blank=True, verbose_name=_("Included"), help_text=_("One per line. Start a line with '-' for something that is not included."))
    price = MoneyField(verbose_name=_("Price"), default_currency="EUR", max_digits=10, decimal_places=2, help_text=_("0 = free ticket."))
    max_participants = models.PositiveIntegerField(null=True, blank=True, verbose_name=_("Max Participants"),
                                                   help_text=_("Empty = unlimited."))
    max_per_order = models.PositiveSmallIntegerField(default=10, validators=[MinValueValidator(1)], verbose_name=_("Max per order"))
    access_start = models.DateTimeField(blank=True, null=True, verbose_name=_("Access from"), help_text=_("Printed on the ticket. Empty = event start."))
    access_end = models.DateTimeField(blank=True, null=True, verbose_name=_("Access until"), help_text=_("Printed on the ticket. Empty = event end."))
    disabled = models.BooleanField(default=False, verbose_name=_("Hidden / not for sale"))
    order = models.PositiveSmallIntegerField(default=0, verbose_name=_("Order"))
    event = models.ForeignKey(Event, verbose_name=_("Event"), on_delete=models.RESTRICT)

    history = HistoricalRecords(verbose_name=_("History"))

    @property
    def is_free(self):
        return self.price.amount == 0

    @property
    def participants_count(self):
        return Participant.objects.filter(PaymentStatus.SEAT_TAKEN, ticket=self).count()

    @property
    def remaining_tickets(self):
        return _remaining(self.max_participants, self.participants_count)

    @property
    def is_sold_out(self):
        return self.remaining_tickets == 0

    @property
    def max_orderable(self):
        return min(n for n in (self.remaining_tickets, self.max_per_order, self.event.remaining_tickets) if n is not None)

    @property
    def benefit_lines(self):
        """[(text, included)] parsed from the benefits field."""
        lines = [line.strip() for line in self.benefits.splitlines() if line.strip()]
        return [(line.lstrip("- ").strip(), not line.startswith("-")) for line in lines]

    @property
    def access_period(self):
        return self.access_start or self.event.start_date, self.access_end or self.event.end_date


class Extra(models.Model):
    """Something extra to buy with a ticket (drink tokens, a t-shirt, ...). Not an entrance ticket: no QR code."""

    class Meta:
        ordering = ("order", "pk")
        verbose_name = _("Extra")
        verbose_name_plural = _("Extras")

    def __str__(self):
        return self.title

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="extras", verbose_name=_("Event"))
    title = models.CharField(max_length=100, verbose_name=_("Title"))
    description = models.CharField(max_length=200, blank=True, verbose_name=_("Description"))
    icon = models.CharField(max_length=40, blank=True, default="cup-straw", verbose_name=_("Icon"),
                            help_text=_("Bootstrap icon name, see icons.getbootstrap.com (e.g. cup-straw, gift, tag)."))
    price = MoneyField(verbose_name=_("Price"), default_currency="EUR", max_digits=10, decimal_places=2)
    stock = models.PositiveIntegerField(null=True, blank=True, verbose_name=_("Stock"), help_text=_("Empty = unlimited."))
    max_per_order = models.PositiveSmallIntegerField(default=20, validators=[MinValueValidator(1)], verbose_name=_("Max per order"))
    disabled = models.BooleanField(default=False, verbose_name=_("Hidden / not for sale"))
    order = models.PositiveSmallIntegerField(default=0, verbose_name=_("Order"))

    history = HistoricalRecords(verbose_name=_("History"))

    @property
    def sold_count(self):
        taken = self.orderextra_set.filter(payment__status__in=[PaymentStatus.PAID, PaymentStatus.OPEN])
        return taken.aggregate(n=models.Sum("quantity"))["n"] or 0

    @property
    def max_orderable(self):
        remaining = _remaining(self.stock, self.sold_count)
        return self.max_per_order if remaining is None else min(remaining, self.max_per_order)


class Question(models.Model):
    """An extra question in the checkout. Answered once per order."""

    TEXT, TEXTAREA, CHOICE, CHECKBOX = "text", "textarea", "choice", "checkbox"
    KIND_CHOICES = [(TEXT, _("Short answer")), (TEXTAREA, _("Long answer")), (CHOICE, _("Choice list")),
                    (CHECKBOX, _("Checkbox (yes/no)"))]

    class Meta:
        ordering = ("order", "pk")
        verbose_name = _("Checkout question")
        verbose_name_plural = _("Checkout questions")

    def __str__(self):
        return self.label

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="questions", verbose_name=_("Event"))
    label = models.CharField(max_length=200, verbose_name=_("Question"))
    help_text = models.CharField(max_length=200, blank=True, verbose_name=_("Explanation"))
    kind = models.CharField(max_length=10, choices=KIND_CHOICES, default=TEXT, verbose_name=_("Answer type"))
    choices = models.TextField(blank=True, verbose_name=_("Options"), help_text=_("One per line. Only for a choice list."))
    required = models.BooleanField(default=False, verbose_name=_("Required"))
    order = models.PositiveSmallIntegerField(default=0, verbose_name=_("Order"))

    @property
    def choice_list(self):
        return [line.strip() for line in self.choices.splitlines() if line.strip()]

    def clean(self):
        from django.core.exceptions import ValidationError
        if self.kind == self.CHOICE and len(self.choice_list) < 2:
            raise ValidationError({"choices": _("Give at least two options for a choice list.")})


class DiscountType:
    PERCENT = "percent"
    FIXED = "fixed"
    CHOICES = [(PERCENT, _("Percentage")), (FIXED, _("Fixed amount"))]


class DiscountCode(models.Model):
    class Meta:
        verbose_name = _("Discount code")
        verbose_name_plural = _("Discount codes")
        constraints = [models.UniqueConstraint(Lower("code"), name="events_discountcode_code_ci_uniq")]

    def __str__(self):
        return self.code

    code = models.CharField(_("Code"), max_length=50, help_text=_("Not case sensitive."))
    discount_type = models.CharField(_("Discount type"), max_length=10, choices=DiscountType.CHOICES, default=DiscountType.PERCENT)
    amount = models.DecimalField(_("Value"), max_digits=10, decimal_places=2, validators=[MinValueValidator(0)],
                                 help_text=_("Percentage (0-100) or a fixed amount in euro."))
    valid_from = models.DateTimeField(_("Valid from"), null=True, blank=True)
    valid_until = models.DateTimeField(_("Valid until"), null=True, blank=True)
    max_uses = models.PositiveIntegerField(_("Max uses"), null=True, blank=True, help_text=_("Empty = unlimited."))
    times_used = models.PositiveIntegerField(_("Times used"), default=0, editable=False)
    active = models.BooleanField(_("Active"), default=True)
    min_order_amount = models.DecimalField(_("Minimum order amount"), max_digits=10, decimal_places=2, null=True, blank=True)
    events = models.ManyToManyField(Event, verbose_name=_("Events"), blank=True, help_text=_("Empty = all events."))
    tickets = models.ManyToManyField(Ticket, verbose_name=_("Tickets"), blank=True,
                                     help_text=_("Empty = all tickets. Otherwise the discount only applies to these tickets."))

    history = HistoricalRecords(verbose_name=_("History"))

    def clean(self):
        from django.core.exceptions import ValidationError
        if self.discount_type == DiscountType.PERCENT and self.amount is not None and self.amount > 100:
            raise ValidationError({"amount": _("A percentage can be at most 100.")})

    def is_valid_now(self):
        now = timezone.now()
        return (
            self.active
            and (self.valid_from is None or now >= self.valid_from)
            and (self.valid_until is None or now <= self.valid_until)
            and (self.max_uses is None or self.times_used < self.max_uses)
        )

    def calculate_discount(self, eligible_amount):
        eligible_amount = Decimal(eligible_amount)
        if self.discount_type == DiscountType.PERCENT:
            discount = (eligible_amount * self.amount / Decimal("100")).quantize(Decimal("0.01"))
        else:
            discount = self.amount
        return max(min(discount, eligible_amount), Decimal("0"))


class Payment(models.Model):
    class Meta:
        verbose_name = _("Payment")
        verbose_name_plural = _("Payments")
        ordering = ("-pk",)

    def __str__(self):
        return f"#{self.pk} {self.first_name or ''} {self.last_name or ''}".strip()

    mollie_id = models.CharField(max_length=64, verbose_name=_("Mollie id"), blank=True, null=True)
    event = models.ForeignKey(Event, on_delete=models.RESTRICT, null=True, blank=True, verbose_name=_("Event"))
    first_name = models.CharField(max_length=50, verbose_name=_("First Name"), blank=True, null=True)
    last_name = models.CharField(max_length=50, verbose_name=_("Last Name"), blank=True, null=True)
    mail = models.EmailField(verbose_name=_("Email"), max_length=254, blank=True, null=True)
    status = models.CharField(max_length=10, choices=PaymentStatus.CHOICES, default=PaymentStatus.OPEN)
    amount = MoneyField(verbose_name=_("Price"), default_currency="EUR", max_digits=10, decimal_places=2, blank=True, null=True)
    subtotal = models.DecimalField(_("Subtotal"), max_digits=10, decimal_places=2, null=True, blank=True)
    discount_amount = models.DecimalField(_("Discount"), max_digits=10, decimal_places=2, default=0)
    discount_code = models.ForeignKey(DiscountCode, on_delete=models.SET_NULL, null=True, blank=True,
                                      related_name="payments", verbose_name=_("Discount code"))
    created_at = models.DateTimeField(default=timezone.now, verbose_name=_("Created"))
    # [[question, answer], ...] copied at checkout, so editing a question later doesn't change old answers.
    answers = models.JSONField(default=list, blank=True, verbose_name=_("Answers"))

    history = HistoricalRecords(verbose_name=_("History"))

    def save(self, *args, **kwargs):
        # Only act on the transition to paid, so admin edits and repeated webhooks don't resend mails.
        previous = Payment.objects.filter(pk=self.pk).values_list("status", flat=True).first() if self.pk else None
        became_paid = self.status == PaymentStatus.PAID and previous != PaymentStatus.PAID
        super().save(*args, **kwargs)

        if became_paid:
            if self.discount_code_id:
                DiscountCode.objects.filter(pk=self.discount_code_id).update(times_used=F("times_used") + 1)
            if self.participant_set.exists():
                self.send_mail()

    def generate_ticket(self, for_email=False):
        from .ticket_renderer import render_participants_pdf

        buffer = render_participants_pdf(self.participant_set.select_related("ticket__event").order_by("pk"))
        if for_email:
            return buffer
        response = HttpResponse(buffer, content_type="application/pdf")
        response["Content-Disposition"] = f'inline; filename="tickets-{self.pk}.pdf"'
        return response

    def send_mail(self):
        participants = list(self.participant_set.select_related("ticket__event").order_by("pk"))
        participant = participants[0]
        event = participant.ticket.event

        lines = {}
        for p in participants:
            lines[p.ticket] = lines.get(p.ticket, 0) + 1

        with translation.override("nl"):
            email_body = render_to_string("confirmation-email.html", {
                "event": event,
                "participant": participant,
                "payment": self,
                "lines": lines.items(),
                "extras": self.extras.select_related("extra"),
                "event_url": f"{settings.EVENTS_SITE_URL}{event.get_absolute_url()}",
            })

        email = EmailMessage(
            f"Saranalaya | Je tickets voor {event.title}",
            email_body,
            formataddr(("Evenementen | Saranalaya", settings.EMAIL_HOST_USER)),
            [participant.mail],
            bcc=[settings.EMAIL_HOST_USER],
        )
        email.content_subtype = "html"
        email.attach(f"tickets-{self.pk}.pdf", self.generate_ticket(for_email=True).getvalue(), "application/pdf")

        helpers.attach_image(email, "logo")
        helpers.attach_image(email, "facebook")
        helpers.attach_image(email, "mail")

        email.send()


class OrderExtra(models.Model):
    class Meta:
        verbose_name = _("Extra")
        verbose_name_plural = _("Extras")

    def __str__(self):
        return f"{self.quantity}× {self.extra.title}"

    payment = models.ForeignKey(Payment, on_delete=models.CASCADE, related_name="extras", verbose_name=_("Payment"))
    extra = models.ForeignKey(Extra, on_delete=models.RESTRICT, verbose_name=_("Extra"))
    quantity = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)], verbose_name=_("Quantity"))
    unit_price = models.DecimalField(max_digits=10, decimal_places=2, verbose_name=_("Unit price"))


class Participant(models.Model):
    class Meta:
        get_latest_by = "pk"
        verbose_name = _("Participant")
        verbose_name_plural = _("Participants")

    def __str__(self) -> str:
        return f"{self.first_name} {self.last_name}"

    first_name = models.CharField(max_length=50, verbose_name=_("First Name"))
    last_name = models.CharField(max_length=50, verbose_name=_("Last Name"))
    mail = models.EmailField(verbose_name=_("Email"), max_length=254)
    payment = models.ForeignKey(Payment, on_delete=models.RESTRICT, verbose_name=_("Payment"), blank=True, null=True)
    attended = models.BooleanField(verbose_name=_("Attended"), default=False)
    description = models.TextField(blank=True, null=True, verbose_name=_("Description"))
    ticket = models.ForeignKey(Ticket, verbose_name=_("Ticket"), on_delete=models.RESTRICT)

    # seed for the QR codes
    random_seed = models.CharField(max_length=10, verbose_name="Random Seed", editable=False)

    history = HistoricalRecords(verbose_name=_("History"))

    def save(self, *args, **kwargs):
        if not self.random_seed:
            alphabet = string.ascii_letters + string.digits
            self.random_seed = "".join(secrets.choice(alphabet) for _ in range(10))
        super().save(*args, **kwargs)

    @property
    def qr_payload(self):
        # Format kept identical to older tickets so they still scan.
        return f"participant_id:{self.pk}seed:{self.random_seed}"

    def generate_qr_code(self):
        qr = qrcode.QRCode(version=1, error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=10, border=2)
        qr.add_data(self.qr_payload)
        qr.make(fit=True)
        return qr.make_image(fill_color="black", back_color="white")

    def generate_ticket(self, return_as_http=True):
        from .ticket_renderer import render_participants_pdf

        buffer = render_participants_pdf([self])
        if not return_as_http:
            return buffer
        response = HttpResponse(buffer, content_type="application/pdf")
        response["Content-Disposition"] = f'inline; filename="ticket-{self.pk}.pdf"'
        return response
