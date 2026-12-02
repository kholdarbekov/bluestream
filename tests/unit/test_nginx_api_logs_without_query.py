"""Every `/api/` request is logged by nginx without its query (spec 2026-11-23 §4.5, Q9, Task 17).

The API's query strings carry personal data (`?phone=`, `?latitude=`, `?address=`, `?search=`), and the default
`main` format writes the whole request line. So every `location` under `/api/` logs in `redacted_query` (the path
without its query), and so does each such server's `/50x.html`: an API request that fails upstream finishes there,
and the error page's own log line would otherwise repeat the query in `main`. Second check: any route that reads a
personal query argument sits under `/api/`, so the first check covers it.
"""

import ast
import inspect
import re
import textwrap

import pytest

from shared.personal_data import names_personal_data
from tests.unit.test_nginx_telegram_login_logging import SITES, _blocks, _directives

pytestmark = pytest.mark.unit

REDACTED_LOG = "access_log /var/log/nginx/access.log redacted_query;"
# `location /api/ {`, `location = /api/…`, `location ~ ^/api/…`, `location ^~ /api/…`.
API_HEAD = re.compile(r"^\s*location\s+(?:(?:=|~\*?|\^~)\s+)?\^?/api/", re.M)
LOCATION_HEAD = re.compile(r"^\s*(location\s+[^{;]+?)\s*\{", re.M)


def _locations(server):
    """`(head, own directives)` of every location of a server body (comments dropped)."""
    server = re.sub(r"#[^\n]*", "", server)
    return [
        (match.group(1), _directives(body))
        for match in LOCATION_HEAD.finditer(server)
        for body in _blocks(server[match.start() :], match.group(1))[:1]
    ]


def _unredacted_api_locations(server):
    """The heads of an application server's (one that proxies to business_app) `/api/` locations, and of its
    `/50x.html` when it has an `/api/` location, that do not log in `redacted_query`."""
    if "$upstream_business_app" not in server:  # the monitoring hosts (Grafana's /api/live/ …) are not the API
        return []
    locations = _locations(server)
    api = [head for head, _ in locations if API_HEAD.match(f" {head}")]
    if not api:
        return []
    watched = set(api) | {head for head, _ in locations if head == "location = /50x.html"}
    return [head for head, lines in locations if head in watched and REDACTED_LOG not in lines]


def _every_server():
    for site in sorted(SITES.glob("*.conf")):
        for server in _blocks(site.read_text(encoding="utf-8"), "server"):
            yield site.name, server


def test_every_api_location_logs_without_its_query():
    leaks = {
        (name, head) for name, server in _every_server() for head in _unredacted_api_locations(server)
    }

    assert leaks == set()


def test_the_check_sees_the_api_locations_of_the_four_application_hosts():
    """So the first test cannot pass by finding nothing."""
    seen = {
        name
        for name, server in _every_server()
        if "$upstream_business_app" in server and any(API_HEAD.match(f" {head}") for head, _ in _locations(server))
    }

    assert seen == {
        "aqua-element.conf",
        "admin.aqua-element.conf",
        "cabinet.aqua-element.conf",
        "bluestream-click-webhook.conf",
    }


def test_the_check_flags_what_it_should_on_a_synthetic_server():
    server = """
        server_name x; set $upstream_business_app business_app;
        location /api/ { proxy_pass http://a; }
        location ~ ^/api/v1/bot/ { access_log /var/log/nginx/access.log redacted_query; return 404; }
        location = /api/v1/payments/webhook/click { access_log off; }
        location = /50x.html { root /usr/share/nginx/html; internal; }
        location / { proxy_pass http://b; }
    """
    no_api = "server_name y; set $upstream_business_app business_app; location / { proxy_pass http://b; } location = /50x.html { internal; }"

    assert _unredacted_api_locations(server) == [
        "location /api/",
        "location = /api/v1/payments/webhook/click",
        "location = /50x.html",
    ]
    assert _unredacted_api_locations(no_api) == []
    fixed = server.replace("{ proxy_pass http://a; }", "{ proxy_pass http://a; access_log /var/log/nginx/access.log redacted_query; }")
    assert "location /api/" not in _unredacted_api_locations(fixed)


# The site's own pages whose query is not personal data about a customer.
PAGE_EXCEPTIONS = {"/shop": "the site's product search box: its ?search= is a product name"}


def _personal_query_names(view):
    """The names under which `view` reads `request.args.get("<name>")` or `request.args["<name>"]`, personal ones."""
    try:
        tree = ast.parse(textwrap.dedent(inspect.getsource(inspect.unwrap(view))))
    except (OSError, TypeError, SyntaxError):
        return set()
    names = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "get"
            and ast.unparse(node.func.value) == "request.args"
            and node.args
            and isinstance(node.args[0], ast.Constant)
        ):
            names.add(node.args[0].value)
        elif (
            isinstance(node, ast.Subscript)
            and ast.unparse(node.value) == "request.args"
            and isinstance(node.slice, ast.Constant)
        ):
            names.add(node.slice.value)
    return {name for name in names if isinstance(name, str) and names_personal_data(name)}


def test_every_route_reading_a_personal_query_arg_sits_under_api(app):
    outside = {}
    reading = set()
    for rule in app.url_map.iter_rules():
        names = _personal_query_names(app.view_functions[rule.endpoint])
        if not names:
            continue
        reading.add(rule.rule)
        if not rule.rule.startswith("/api/") and rule.rule not in PAGE_EXCEPTIONS:
            outside[rule.rule] = sorted(names)

    assert outside == {}
    assert {"/api/public/check-delivery", "/api/v1/staff/sales/outlets/dedupe"} <= reading


@pytest.mark.parametrize(
    "url, shown",
    [
        ("http://x/api/v1/ping", "http://x/api/v1/ping"),
        ("http://x/api/v1/ping?", "http://x/api/v1/ping?"),
        ("http://x/api/p?phone=%2B998901112233&name=Baraka+market", "http://x/api/p?phone=[REDACTED]&name=Baraka+market"),
        ("http://x/api/p?lat=41.3&lng=69.2&page=2", "http://x/api/p?lat=[REDACTED]&lng=[REDACTED]&page=2"),
        ("/api/p?phone=1&phone=2&lang=ru", "/api/p?phone=[REDACTED]&phone=[REDACTED]&lang=ru"),
        ("/api/p?address=&lang=ru", "/api/p?address=[REDACTED]&lang=ru"),
        ("/api/p?search=", "/api/p?search=[REDACTED]"),
        ("/api/p?search=Aziz&telegram_id=123", "/api/p?search=[REDACTED]&telegram_id=123"),
        ("/api/p?flag&email=a%40b.uz", "/api/p?flag&email=[REDACTED]"),
        ("/api/p?address_id=7&has_address=1", "/api/p?address_id=7&has_address=1"),
        ("/api/p?q=x#frag", "/api/p?q=[REDACTED]#frag"),
    ],
)
def test_hide_personal_query_keeps_everything_else(url, shown):
    from shared.personal_data import hide_personal_query

    assert hide_personal_query(url) == shown
