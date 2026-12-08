"""Django view. Wire it in urls.py: path("webhooks/concierge", concierge_webhook)."""
import os

from django.http import HttpResponseBadRequest, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from concierge import WebhookVerificationError, webhooks

SECRET = os.environ["CONCIERGE_WEBHOOK_SECRET"]


@csrf_exempt
@require_POST
def concierge_webhook(request):
    try:
        event = webhooks.construct_event(request.body, request.headers.get(webhooks.SIGNATURE_HEADER), SECRET)
    except WebhookVerificationError:
        return HttpResponseBadRequest("invalid signature")
    print(event["event"], event["data"])
    return JsonResponse({"ok": True})
