from django.conf import settings


class IranFixitCacheHeaderMiddleware:
    """Keep HTML fresh after frequent UI releases and expose the running version.

    Static assets are cache-busted in templates with ?v=<APP_VERSION>. HTML should not
    be aggressively cached because panel navigation and permissions change often.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        try:
            response["X-IranFixit-Version"] = getattr(settings, "APP_VERSION", "")
            content_type = response.get("Content-Type", "")
            if "text/html" in content_type:
                response["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
                response["Pragma"] = "no-cache"
                response["Expires"] = "0"
        except Exception:
            pass
        return response
