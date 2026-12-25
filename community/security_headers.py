"""Extra browser protections sent with every page.

Content-Security-Policy: the browser only runs scripts from this site and Bootstrap's CDN (checked by
its integrity fingerprint), so a script someone sneaks into a post can't run.
Permissions-Policy: turns off phone/computer features the site never uses (microphone, payments, USB...).
"""
CDN = "https://cdn.jsdelivr.net"
MAP_TILES = "https://server.arcgisonline.com"
FLIGHTS = "https://globe.adsbexchange.com"

CONTENT_SECURITY_POLICY = "; ".join([
    "default-src 'self'",
    f"script-src 'self' {CDN}",
    f"style-src 'self' {CDN} 'unsafe-inline'",   # inline styles can't run code; Leaflet and Django admin use them
    f"font-src 'self' {CDN} data:",
    f"img-src 'self' data: blob: {MAP_TILES} https://picsum.photos https://fastly.picsum.photos",
    "connect-src 'self'",
    f"frame-src 'self' {FLIGHTS}",
    "frame-ancestors 'self'",
    "worker-src 'self'",
    "manifest-src 'self'",
    "media-src 'self' blob:",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
])

PERMISSIONS_POLICY = ", ".join([
    "geolocation=(self)",                       # "Center on my location" and the island map
    "publickey-credentials-get=(self)",         # Face ID / fingerprint sign-in
    "publickey-credentials-create=(self)",
    "camera=()", "microphone=()", "payment=()", "usb=()", "serial=()", "bluetooth=()",
    "hid=()", "midi=()", "magnetometer=()", "gyroscope=()", "accelerometer=()",
    "display-capture=()",
])


class SecurityHeadersMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response.headers.setdefault("Content-Security-Policy", CONTENT_SECURITY_POLICY)
        response.headers.setdefault("Permissions-Policy", PERMISSIONS_POLICY)
        return response
