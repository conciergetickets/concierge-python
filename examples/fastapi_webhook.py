"""uvicorn examples.fastapi_webhook:app  (pip install fastapi uvicorn)"""
import os

from fastapi import FastAPI, HTTPException, Request

from concierge import WebhookVerificationError, webhooks

app = FastAPI()
SECRET = os.environ["CONCIERGE_WEBHOOK_SECRET"]


@app.post("/webhooks/concierge")
async def concierge_webhook(request: Request):
    raw = await request.body()  # the RAW body: re-serialised JSON will not match the signature
    try:
        event = webhooks.construct_event(raw, request.headers.get(webhooks.SIGNATURE_HEADER), SECRET)
    except WebhookVerificationError:
        raise HTTPException(status_code=400, detail="invalid signature")
    if event["event"] == "ticket_created":
        print("new ticket", event["data"])
    return {"ok": True}
