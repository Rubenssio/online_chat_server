"""HTTP security: response headers and the CSRF check.

nginx adds the same headers for static files; the backend sets them too so the API is safe even when
reached without the proxy (tests, a different deployment).

CSRF: auth is a cookie, so a cross-site form could ride on it. Every state-changing API request must
carry `X-CSRF-Protection: 1`. Browsers only let a cross-site page send custom headers after a CORS
preflight, which this API never grants (OWASP "custom request header" defence). `SameSite=Lax` on the
cookie is the second layer.
"""

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

SECURITY_HEADERS: dict[str, str] = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
}

CSRF_HEADER = "X-CSRF-Protection"
_UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if (
            request.method in _UNSAFE_METHODS
            and request.url.path.startswith("/api/")
            and request.headers.get(CSRF_HEADER) != "1"
        ):
            response: Response = JSONResponse({"detail": "csrf_check_failed"}, status_code=403)
        else:
            response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        return response
