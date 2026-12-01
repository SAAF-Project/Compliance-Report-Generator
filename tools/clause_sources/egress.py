"""The single route for outbound HTTP from the clause-source scripts (issue #49).

Every download in ``tools/clause_sources/`` goes through :func:`open_url`, which
only allows HTTPS to the official hosts in :data:`ALLOWED_HOSTS`. Redirects are
checked the same way, so a source cannot send a script outside that host list.
Only a 303 on the Publications Office host may normalize its same-host HTTP
Location to HTTPS; no HTTP request is sent.

This module narrows what the scripts can reach. It has not been approved as an
API connector under SAAF's ``regulatory/guardrails/allowed-commands.md``.
"""

from __future__ import annotations

import urllib.request
from urllib.parse import urlsplit, urlunsplit

ALLOWED_HOSTS = frozenset({
    "publications.europa.eu",
    "www.legislation.gov.uk",
    "downloads.leginfo.legislature.ca.gov",
    "www.ecfr.gov",
    "www.govinfo.gov",
    "csrc.nist.gov",
    "nvlpubs.nist.gov",
    "raw.githubusercontent.com",
})


class EgressRefused(RuntimeError):
    """A URL or redirect target is outside the allowlist. Retrying cannot help."""


def check_url(url: str) -> None:
    """Raise :class:`EgressRefused` unless ``url`` is HTTPS to an allowlisted host."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise EgressRefused("refused malformed URL or invalid port") from None
    if parts.scheme != "https":
        raise EgressRefused("refused non-https URL")
    if "@" in parts.netloc or port not in (None, 443):
        raise EgressRefused("refused URL with credentials or a non-standard port")
    if parts.hostname not in ALLOWED_HOSTS:
        raise EgressRefused("refused host outside the allowlist")


class _AllowlistRedirectHandler(urllib.request.HTTPRedirectHandler):
    def http_error_302(self, req, fp, code, msg, headers):
        # urllib rejects some Location values before redirect_request, echoing
        # the raw value. Refuse those here with an intentionally URL-free error.
        location = headers.get("location", headers.get("uri"))
        if location is not None:
            try:
                parts = urlsplit(location)
            except ValueError:
                raise EgressRefused("refused malformed redirect URL") from None
            if parts.scheme not in ("", "http", "https"):
                raise EgressRefused("refused non-https redirect URL")
        return super().http_error_302(req, fp, code, msg, headers)

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(req.full_url)
        source = urlsplit(req.full_url)
        try:
            parts = urlsplit(newurl)
            port = parts.port
        except ValueError:
            raise EgressRefused("refused malformed redirect URL or invalid port") from None
        # Compatibility with the documented Publications Office 303 response:
        # only its own HTTPS origin may upgrade its own default-port HTTP URL.
        # Other hosts, redirect statuses, credentials and ports stay refused.
        if (code == 303 and parts.scheme == "http"
                and source.hostname == parts.hostname == "publications.europa.eu"
                and "@" not in parts.netloc and port in (None, 80)):
            newurl = urlunsplit(parts._replace(scheme="https", netloc="publications.europa.eu"))
        check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_AllowlistRedirectHandler)


def open_url(url: str, *, headers: dict[str, str], timeout: int, method: str = "GET"):
    """Open ``url`` after the allowlist check and return the response object."""
    check_url(url)
    request = urllib.request.Request(url, headers=headers, method=method)
    return _OPENER.open(request, timeout=timeout)
