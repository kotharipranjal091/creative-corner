import json, logging, time, uuid
logger=logging.getLogger("creative_corner.requests")
class RequestLoggingMiddleware:
    def __init__(self,get_response):self.get_response=get_response
    def __call__(self,request):
        request.request_id=uuid.uuid4().hex
        started=time.perf_counter()
        response=self.get_response(request)
        logger.info(json.dumps({"request_id":request.request_id,"method":request.method,"path":request.path,
            "status":response.status_code,"duration_ms":round((time.perf_counter()-started)*1000,2)}))
        response["X-Request-ID"]=request.request_id
        return response


class ReservationSweepMiddleware:
    """Releases stock held by unpaid orders at most once a minute per server instance, piggybacking on
    normal traffic. This replaces the every-minute cron that serverless free tiers cannot run."""
    INTERVAL = 60

    def __init__(self, get_response):
        self.get_response = get_response
        self.last_run = 0.0

    def __call__(self, request):
        if time.monotonic() - self.last_run > self.INTERVAL and not request.path.startswith("/static/"):
            self.last_run = time.monotonic()
            try:
                from .services import expire_stale_reservations
                expire_stale_reservations(limit=50)
            except Exception:
                logger.exception("reservation sweep failed")
        return self.get_response(request)
