import logging

from django import forms
from django.core import signing
from django.core.exceptions import ValidationError
from django.http import Http404, HttpResponse, HttpResponseNotFound
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.utils import timezone, translation
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from . import checkout
from .models import Event, EventStatus, Payment, PaymentStatus, Question
from .payment import MollieClient

logger = logging.getLogger(__name__)
PREVIEW_SALT = "events.preview"
DESIGN_FIELDS = ["theme", "color_primary", "color_accent", "color_mode", "font_pair", "hero_layout", "hero_style", "hero_overlay", "button_style"]


def preview_token(event):
    return signing.dumps(event.pk, salt=PREVIEW_SALT)


def _get_event(request, slug):
    """Published events for everyone; drafts only with a preview token from the admin."""
    event = get_object_or_404(Event, slug=slug)
    if event.status == EventStatus.PUBLISHED:
        return event
    token = request.GET.get("preview") or request.session.get(f"preview_{event.pk}")
    try:
        if signing.loads(token, salt=PREVIEW_SALT, max_age=60 * 60 * 24 * 7) == event.pk:
            request.session[f"preview_{event.pk}"] = token
            return event
    except (signing.BadSignature, TypeError):
        pass
    raise Http404


def _apply_design_preview(request, event):
    """Admin live preview: unsaved design values arrive in the query string (only with a valid token)."""
    try:
        if signing.loads(request.GET.get("preview", ""), salt=PREVIEW_SALT, max_age=60 * 60 * 24 * 7) != event.pk:
            return False
    except signing.BadSignature:
        return False
    for name in DESIGN_FIELDS:
        if name in request.GET:
            field = Event._meta.get_field(name)
            try:
                setattr(event, name, field.clean(field.to_python(request.GET[name]), event))
            except ValidationError:
                pass
    return True


def _page(request, template, event, **context):
    translation.activate("nl")  # the events site is Dutch only (number formatting etc.)
    return TemplateResponse(request, template, {"event": event, "is_preview": event.status != EventStatus.PUBLISHED, **context})


def index(request):
    translation.activate("nl")
    published = Event.objects.filter(status=EventStatus.PUBLISHED)
    upcoming = list(published.filter(end_date__gte=timezone.now()).order_by("start_date"))
    if len(upcoming) == 1:
        return redirect(upcoming[0])
    past = published.filter(end_date__lt=timezone.now()).order_by("-start_date")[:6]
    return TemplateResponse(request, "events/index.html", {"upcoming": upcoming, "past": past})


def eventpage(request, slug):
    event = _get_event(request, slug)
    in_admin_preview = _apply_design_preview(request, event)
    response = _page(request, "events/event.html", event, tickets=list(event.ticket_set.filter(disabled=False)),
                     photos=event.photos.all(), faqs=event.faqs.all())
    # The admin shows this page in an iframe on another domain.
    response.xframe_options_exempt = in_admin_preview
    return response


def eventpage_by_id(request, id):
    # Old links used the numeric id.
    return redirect(get_object_or_404(Event, pk=id), permanent=True)


# --- checkout -----------------------------------------------------------------

class DetailsForm(forms.Form):
    first_name = forms.CharField(label="Voornaam", max_length=50)
    last_name = forms.CharField(label="Achternaam", max_length=50)
    email = forms.EmailField(label="E-mailadres")
    email_confirm = forms.EmailField(label="Bevestig e-mailadres")

    def __init__(self, *args, questions=(), **kwargs):
        super().__init__(*args, **kwargs)
        for q in questions:
            kwargs = {"label": q.label, "help_text": q.help_text, "required": q.required}
            if q.kind == Question.CHOICE:
                field = forms.ChoiceField(choices=[("", "Maak een keuze")] + [(c, c) for c in q.choice_list], **kwargs)
            elif q.kind == Question.CHECKBOX:
                field = forms.BooleanField(**kwargs)
            elif q.kind == Question.TEXTAREA:
                field = forms.CharField(max_length=2000, widget=forms.Textarea, **kwargs)
            else:
                field = forms.CharField(max_length=200, **kwargs)
            field.question = q
            self.fields[f"q_{q.pk}"] = field

    def question_fields(self):
        return [f for f in self if hasattr(f.field, "question")]

    def contact_fields(self):
        return [f for f in self if not hasattr(f.field, "question")]

    def clean(self):
        data = super().clean()
        if data.get("email") and data.get("email_confirm") and data["email"].lower() != data["email_confirm"].lower():
            self.add_error("email_confirm", "De e-mailadressen komen niet overeen.")
        return data


def _checkout_page(request, template, event, step, **context):
    return _page(request, f"events/checkout/{template}", event, steps=checkout.steps_context(step), **context)


def checkout_tickets(request, slug):
    event = _get_event(request, slug)
    if not event.sales_open:
        return redirect(event)

    data = checkout.get_data(request, event)
    tickets = list(checkout.available_tickets(event))
    extras = list(checkout.available_extras(event))
    error = None

    def posted(prefix, items):
        result = {}
        for item in items:
            try:
                qty = int(request.POST.get(f"{prefix}_{item.pk}") or 0)
            except ValueError:
                qty = 0
            if qty > 0:
                result[item.pk] = qty
        return result

    if request.method == "POST":
        quantities, chosen_extras = posted("ticket", tickets), posted("extra", extras)
        try:
            checkout.validate_selection(event, quantities, chosen_extras)
            data["quantities"] = {str(k): v for k, v in quantities.items()}
            data["extras"] = {str(k): v for k, v in chosen_extras.items()}
            checkout.set_data(request, event, data)
            return redirect("events:checkout_details", slug=slug)
        except checkout.CheckoutError as exc:
            error = str(exc)

    selected = {int(k): v for k, v in data.get("quantities", {}).items()}
    if not selected and request.GET.get("ticket", "").isdigit():
        selected = {int(request.GET["ticket"]): 1}  # "Kies dit ticket" on the event page
    rows = [{"ticket": t, "qty": selected.get(t.pk, 0), "max": t.max_orderable} for t in tickets]
    selected_extras = checkout.get_extras(data)
    extra_rows = [{"ticket": e, "qty": selected_extras.get(e.pk, 0), "max": e.max_orderable} for e in extras]
    return _checkout_page(request, "tickets.html", event, 1, rows=rows, extra_rows=extra_rows, error=error)


def checkout_details(request, slug):
    event = _get_event(request, slug)
    data = checkout.get_data(request, event)
    if not checkout.get_quantities(data):
        return redirect("events:checkout_tickets", slug=slug)

    questions = list(event.questions.all())
    if request.method == "POST":
        form = DetailsForm(request.POST, questions=questions)
        if form.is_valid():
            data.update({k: form.cleaned_data[k] for k in ("first_name", "last_name", "email")})
            data["answers"] = {str(q.pk): form.cleaned_data[f"q_{q.pk}"] for q in questions}
            checkout.set_data(request, event, data)
            return redirect("events:checkout_overview", slug=slug)
    else:
        initial = {k: data.get(k, "") for k in ("first_name", "last_name", "email")}
        answers = {f"q_{k}": v for k, v in data.get("answers", {}).items()}
        form = DetailsForm(initial={**initial, "email_confirm": initial["email"], **answers}, questions=questions)
    return _checkout_page(request, "details.html", event, 2, form=form)


def checkout_overview(request, slug):
    event = _get_event(request, slug)
    data = checkout.get_data(request, event)
    quantities, extras = checkout.get_quantities(data), checkout.get_extras(data)
    if not quantities:
        return redirect("events:checkout_tickets", slug=slug)
    if not data.get("email"):
        return redirect("events:checkout_details", slug=slug)
    if any(q.required and not data.get("answers", {}).get(str(q.pk)) for q in event.questions.all()):
        return redirect("events:checkout_details", slug=slug)  # a required question was added meanwhile

    error = None
    if request.method == "POST":
        code = request.POST.get("discount_code", "").strip()
        try:
            checkout.validate_discount(code, event, quantities, extras)
            data["discount_code"] = code
            checkout.set_data(request, event, data)
            if "apply_discount" in request.POST:
                return redirect("events:checkout_overview", slug=slug)
            payment, url = checkout.finalize(request, event, data)
            request.session[checkout.pending_key(event)] = payment.pk
            checkout.clear_data(request, event)
            return redirect(url)
        except checkout.CheckoutError as exc:
            error = str(exc)
            data.pop("discount_code", None)
            checkout.set_data(request, event, data)

    try:
        discount, discount_amount = checkout.validate_discount(data.get("discount_code"), event, quantities, extras)
    except checkout.CheckoutError:
        discount, discount_amount = None, 0
        data.pop("discount_code", None)
        checkout.set_data(request, event, data)
    rows, subtotal, total = checkout.price_breakdown(event, quantities, discount, discount_amount, extras)
    answers = [a for a in checkout.answer_list(event, data.get("answers")) if a[1]]
    return _checkout_page(request, "overview.html", event, 3, rows=rows, subtotal=subtotal, total=total,
                          discount=discount, data=data, error=error, answers=answers)


def checkout_success(request, slug):
    event = _get_event(request, slug)
    payment = Payment.objects.filter(pk=request.session.get(checkout.pending_key(event))).first()

    if payment and payment.mollie_id and payment.status == PaymentStatus.OPEN:
        # The webhook may be slower than the buyer's browser.
        try:
            status = MollieClient().client.payments.get(payment.mollie_id).status.lower()
            if status in dict(PaymentStatus.CHOICES):
                payment.status = status
                payment.save()
        except Exception:
            logger.exception("Could not refresh Mollie payment %s", payment.mollie_id)

    status = payment.status if payment else PaymentStatus.PAID
    return _page(request, "events/checkout/success.html", event, payment=payment, status=status)


def legacy_payment_success(request, payment_id):
    payment = get_object_or_404(Payment, pk=payment_id)
    if payment.event:
        request.session[checkout.pending_key(payment.event)] = payment.pk
        return redirect("events:checkout_success", slug=payment.event.slug)
    return redirect("events:index")


@csrf_exempt
@require_POST
def mollie_webhook(request):
    mollie_id = request.POST.get("id")
    if not mollie_id:
        return HttpResponse(status=400)
    payment = Payment.objects.filter(mollie_id=mollie_id).first()
    if payment is None:
        return HttpResponseNotFound()
    try:
        status = MollieClient().client.payments.get(mollie_id).status.lower()
    except Exception:
        logger.exception("Webhook could not fetch Mollie payment %s", mollie_id)
        return HttpResponse(status=500)
    if status in dict(PaymentStatus.CHOICES) and status != payment.status:
        payment.status = status
        payment.save()
    return HttpResponse(status=200)


def beleid(request):
    return TemplateResponse(request, "beleid.html")


def redirect_to_care(request):
    return redirect("https://care-india.be/admin/")
