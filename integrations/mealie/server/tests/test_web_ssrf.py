# SPDX-License-Identifier: MPL-2.0
"""V3-C2: recipe pages are fetched by chef-agent through the SSRF guard, never by Mealie.

`GET /ricette/anteprima` is a GET (brain-assist runs it with NO phone approval) and used to hand
the URL to Mealie, which re-resolved the name and followed 301/302 inside the Docker network:
a public page redirecting to http://eri-brain-api:8000 passed the one check done on the first URL."""
import json

import httpx
import pytest

PUBLIC = "93.184.216.34"
RECIPE_HTML = """<html><head><script type="application/ld+json">
{"@context":"https://schema.org","@graph":[{"@type":"WebSite","name":"Sito"},
 {"@type":"Recipe","name":"Boeuf bourguignon","image":["http://%(img)s/foto.jpg"],
  "recipeYield":"6","totalTime":"PT3H30M","recipeIngredient":["1,5 kg de paleron","75 cl de vin rouge"],
  "recipeInstructions":[{"@type":"HowToStep","text":"Mariner"},{"@type":"HowToStep","text":"Cuire"}],
  "keywords":"bœuf, mijoté"}]}
</script></head><body>ok</body></html>"""
MEALIE_URL_PATHS = ("/recipes/test-scrape-url", "/recipes/create/url")


class Web:
    """A fake internet behind httpx.MockTransport + a fake DNS (netguard.RESOLVER)."""

    def __init__(self):
        self.hosts = {"good.example": PUBLIC, "img.example": PUBLIC, "evil.example": PUBLIC,
                      "other.example": PUBLIC, "eri-brain-api": "172.30.0.7", "lan.example": "192.168.1.20",
                      "meta.example": "169.254.169.254", "tail.example": "100.64.0.9",
                      "rebind.example": PUBLIC}
        self.pages = {}                 # (host, path) -> (status, headers, body)
        self.requests = []              # (host header, ip actually connected to, path)
        self.resolved = []

    def resolver(self, host, port):
        self.resolved.append(host)
        return [self.hosts[host]] if host in self.hosts else []

    def handler(self, req: httpx.Request) -> httpx.Response:
        host = req.headers.get("host", "").split(":")[0]
        self.requests.append((host, req.url.host, req.url.path))
        status, headers, body = self.pages.get((host, req.url.path), (404, {}, b"nope"))
        return httpx.Response(status, headers=headers, content=body)

    def page(self, host, path, body, ctype="text/html; charset=utf-8", status=200, **headers):
        self.pages[(host, path)] = (status, {"content-type": ctype, **headers},
                                    body.encode() if isinstance(body, str) else body)

    def redirect(self, host, path, location, status=302):
        self.pages[(host, path)] = (status, {"location": location}, b"")


@pytest.fixture
def web(monkeypatch):
    from brain_core import netguard

    from chef_agent import web as webmod
    w = Web()
    monkeypatch.setattr(netguard, "RESOLVER", w.resolver)
    monkeypatch.setattr(webmod, "TRANSPORT", httpx.MockTransport(w.handler))
    return w


def mealie_url_calls(fake):
    return [c for c in fake.calls if c[1] in MEALIE_URL_PATHS]


def test_mealie_never_receives_a_url_to_fetch(client, fake, web):
    """The root of V3-C2: Mealie must get content, not a URL it would resolve and follow itself."""
    web.page("good.example", "/r", RECIPE_HTML % {"img": "img.example"})
    r = client.get("/ricette/anteprima", params={"url": "https://good.example/r"})
    assert r.status_code == 200 and "Boeuf bourguignon" in r.text
    r = client.post("/ricette/importa", json={"url": "https://good.example/r"})
    assert r.status_code == 200 and "Importata" in r.text
    assert mealie_url_calls(fake) == [], mealie_url_calls(fake)


@pytest.mark.parametrize("target", ["http://eri-brain-api:8000/v1/internal", "http://lan.example/admin",
                                    "http://169.254.169.254/latest/meta-data", "http://meta.example/",
                                    "http://100.64.0.9/", "http://127.0.0.1:8000/", "http://[::1]/",
                                    "http://good.example:8080/x", "file:///etc/passwd"])
def test_redirect_to_an_internal_service_is_never_followed(client, fake, web, target):
    web.redirect("evil.example", "/r", target)
    for r in (client.get("/ricette/anteprima", params={"url": "https://evil.example/r"}),
              client.post("/ricette/importa", json={"url": "https://evil.example/r"})):
        assert r.status_code == 422, (target, r.status_code, r.text)
        assert "non ammesso" in r.text
    assert all(h in ("evil.example",) for h, _, _ in web.requests)       # the internal host was never contacted
    assert mealie_url_calls(fake) == []
    assert not [c for c in fake.calls if c[0] == "POST" and c[1] == "/recipes/create/html-or-json"]


def test_a_chain_of_public_hops_is_followed_and_every_hop_is_vetted(client, fake, web):
    web.redirect("evil.example", "/a", "https://other.example/b", 301)
    web.redirect("other.example", "/b", "https://good.example/r")
    web.page("good.example", "/r", RECIPE_HTML % {"img": "img.example"})
    r = client.get("/ricette/anteprima", params={"url": "https://evil.example/a"})
    assert r.status_code == 200 and "Boeuf" in r.text
    assert [h for h, _, _ in web.requests] == ["evil.example", "other.example", "good.example"]
    assert set(web.resolved) >= {"evil.example", "other.example", "good.example"}


def test_a_chain_that_ends_inside_is_refused_at_the_last_hop(client, fake, web):
    web.redirect("evil.example", "/a", "https://other.example/b")
    web.redirect("other.example", "/b", "http://eri-brain-api:8000/")
    r = client.get("/ricette/anteprima", params={"url": "https://evil.example/a"})
    assert r.status_code == 422
    assert [h for h, _, _ in web.requests] == ["evil.example", "other.example"]


def test_redirect_loops_are_cut(client, web):
    web.redirect("evil.example", "/a", "https://evil.example/a")
    r = client.get("/ricette/anteprima", params={"url": "https://evil.example/a"})
    assert r.status_code == 422 and "reindirizzamenti" in r.text
    assert len(web.requests) <= 6


def test_the_connection_goes_to_the_vetted_address_not_to_a_second_lookup(client, web, monkeypatch):
    """DNS rebinding: the name is resolved ONCE, the request goes to that address."""
    web.page("good.example", "/r", RECIPE_HTML % {"img": "img.example"})
    answers = iter([[PUBLIC], ["10.0.0.9"], ["10.0.0.9"]])
    from brain_core import netguard
    monkeypatch.setattr(netguard, "RESOLVER", lambda host, port: next(answers))
    r = client.get("/ricette/anteprima", params={"url": "https://good.example/r"})
    assert r.status_code == 200
    assert web.requests == [("good.example", PUBLIC, "/r")]              # Host = the name, socket = the vetted IP


def test_the_error_does_not_say_which_internal_name_exists(client, web):
    web.redirect("evil.example", "/a", "http://eri-brain-api:8000/")
    a = client.get("/ricette/anteprima", params={"url": "https://evil.example/a"}).json()["detail"]
    web.redirect("evil.example", "/a", "http://does-not-exist.internal/")
    b = client.get("/ricette/anteprima", params={"url": "https://evil.example/a"}).json()["detail"]
    assert a == b and "172." not in a and "mem0" not in a


def test_oversize_and_non_html_pages_are_refused(client, web, monkeypatch):
    from chef_agent import web as webmod
    monkeypatch.setattr(webmod, "MAX_PAGE_BYTES", 1000)
    web.page("good.example", "/big", "x" * 5000)
    assert client.get("/ricette/anteprima", params={"url": "https://good.example/big"}).status_code == 422
    web.page("good.example", "/bin", b"\x00\x01", ctype="application/octet-stream")
    assert client.get("/ricette/anteprima", params={"url": "https://good.example/bin"}).status_code == 422


def test_preview_formats_the_page_recipe(client, web):
    web.page("good.example", "/r", RECIPE_HTML % {"img": "img.example"})
    t = client.get("/ricette/anteprima", params={"url": "https://good.example/r"}).text
    assert "# Boeuf bourguignon" in t and "Resa: 6" in t and "Totale 3 h 30 min" in t
    assert "- 1,5 kg de paleron" in t and "1. Mariner" in t and "2. Cuire" in t and "non salvata" in t


def test_a_page_without_a_recipe_says_so(client, web):
    web.page("good.example", "/r", "<html><body>niente</body></html>")
    t = client.get("/ricette/anteprima", params={"url": "https://good.example/r"}).text
    assert "read_url" in t and "crea_ricetta" in t


def test_import_hands_mealie_the_recipe_without_its_image_then_uploads_a_guarded_copy(client, fake, web):
    web.page("good.example", "/r", RECIPE_HTML % {"img": "img.example"})
    web.page("img.example", "/foto.jpg", b"\xff\xd8\xff\xe0jpeg", ctype="image/jpeg")
    r = client.post("/ricette/importa", json={"url": "https://good.example/r", "tag": ["Da provare"]})
    assert r.status_code == 200 and "Importata" in r.text, r.text
    (sent,) = [c[2] for c in fake.calls if c[1] == "/recipes/create/html-or-json"]
    data = json.loads(sent["data"])
    assert data["name"] == "Boeuf bourguignon" and "image" not in data and "url" not in data
    assert "url" not in sent or not sent["url"]
    rec = fake.recipes["boeuf-bourguignon"]
    assert rec["orgURL"] == "https://good.example/r"
    assert rec["_image"] == ("jpg", b"\xff\xd8\xff\xe0jpeg")
    assert [t["slug"] for t in rec["tags"]] == ["da-provare"]


def test_an_internal_image_url_is_skipped_but_the_recipe_is_still_imported(client, fake, web):
    web.page("good.example", "/r", RECIPE_HTML % {"img": "eri-brain-api:8000"})
    r = client.post("/ricette/importa", json={"url": "https://good.example/r"})
    assert r.status_code == 200 and "Importata" in r.text
    assert fake.recipes["boeuf-bourguignon"].get("_image") is None
    assert all(h != "eri-brain-api" for h, _, _ in web.requests)


def test_import_of_a_page_without_a_recipe(client, fake, web):
    web.page("good.example", "/r", "<html>niente</html>")
    r = client.post("/ricette/importa", json={"url": "https://good.example/r"})
    assert r.status_code == 422 and "read_url" in r.text
