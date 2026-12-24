"""nginx lets a burst of calls about email through, and refuses a flood before it is written to the disk (rulings R24
and R35 of the Email tab, 2026-12-23).

All of them come from the few addresses of Cloudflare's Worker and of Brevo, so the limit of `/api/` would refuse a
burst with 503, and Brevo drops a delivery report on any 5xx. The Worker and Brevo both try again after a 429. The check
reads the real config files; `nginx -t`, a burst and a too large body were run by hand.
"""

import pytest

from tests.unit.test_nginx_telegram_login_logging import SITES, _blocks, _directives, _server

pytestmark = pytest.mark.unit


def _own_directives(path):
    [body] = _blocks(_server("aqua-element.conf", "aqua-element.uz"), f"location {path}")
    return _directives(body)


def test_email_calls_are_proxied_like_the_rest_of_the_api_but_with_limits_of_their_own():
    api, email = _own_directives("/api/"), _own_directives("/api/v1/email/")

    assert set(api) - set(email) == {"limit_req zone=api_limit burst=20 nodelay;"}
    assert set(email) - set(api) == {
        "client_max_body_size 30M;",  # above Cloudflare's own 25 MB for an email
        "limit_req zone=email_limit burst=300 nodelay;",
        "limit_req_status 429;",
    }


def test_the_wide_limit_counts_each_address():
    security = _directives((SITES.parent / "security.conf").read_text(encoding="utf-8"))
    assert "limit_req_zone $binary_remote_addr zone=email_limit:10m rate=20r/s;" in security
