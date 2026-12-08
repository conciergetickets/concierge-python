"""flask --app examples.flask_webhook run  (pip install flask)"""
import os

from flask import Flask, abort, request

from concierge import WebhookVerificationError, webhooks

app = Flask(__name__)
SECRET = os.environ["CONCIERGE_WEBHOOK_SECRET"]


@app.post("/webhooks/concierge")
def concierge_webhook():
    try:
        event = webhooks.construct_event(request.get_data(), request.headers.get(webhooks.SIGNATURE_HEADER), SECRET)
    except WebhookVerificationError:
        abort(400)
    print(event["event"], event["data"])
    return {"ok": True}
