import os

from mollie.api.client import Client


class MollieClient:
    def __init__(self):
        self.client = Client()
        self.client.set_api_key(os.environ.get("MOLLIE_API_KEY"))

    def create_mollie_payment(self, amount, description, redirect_url, webhook_url):
        return self.client.payments.create({
            "amount": {"currency": "EUR", "value": format(amount, ".2f")},
            "description": description,
            "redirectUrl": redirect_url,
            "webhookUrl": webhook_url,
        })
