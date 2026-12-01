# SPDX-License-Identifier: AGPL-3.0-only
"""ERI Chef acts as the person talking (SPEC §30.6): no service-wide Mealie
token, a per-request client with the caller's own token, refused without one."""
import pytest

from conftest import HH
from test_app import CALC_OPS, NO_MEALIE_OPS, READ_OPS, WRITE_OPS

PATHS = {"cerca_ricette": ("get", "/ricette"), "strumenti_cucina": ("get", "/strumenti"),
         "lista_spesa": ("get", "/spesa"), "menu": ("get", "/menu"),
         "converti_unita": ("get", "/cucina/converti?quantita=1&da=kg&a=g"),
         "aggiungi_alla_spesa": ("post", "/spesa/aggiungi"), "svuota_spesa": ("post", "/spesa/svuota")}


def _ops(client):
    doc = client.get("/openapi.json").json()
    return {op["operationId"]: (method, path) for path, item in doc["paths"].items()
            for method, op in item.items()}


@pytest.mark.parametrize("missing", [{"X-Brain-User": ""}, {"X-Brain-User": "", "X-Connector-Token": ""},
                                     {"X-Brain-User": "Not A User!"}])
def test_every_operation_refuses_a_call_without_a_person(client, fake, missing):
    ops = _ops(client)
    assert set(ops) == READ_OPS | WRITE_OPS | CALC_OPS
    for name, (method, path) in ops.items():
        if "{" in path:
            continue
        r = client.request(method.upper(), path, headers=missing, json={} if method == "post" else None)
        assert r.status_code == 401, (name, r.status_code, r.text)
    assert fake.calls == []                                  # Mealie never reached


def test_mealie_operations_refuse_a_person_without_token(client, fake):
    ops = _ops(client)
    for name, (method, path) in ops.items():
        if "{" in path:
            continue
        r = client.request(method.upper(), path, headers={"X-Connector-Token": ""},
                           json={} if method == "post" else None)
        if name in NO_MEALIE_OPS:
            assert r.status_code != 401, (name, r.text)      # 200, or 422 for the empty arguments
        else:
            assert r.status_code == 401, (name, r.status_code, r.text)
            assert "Moduli collegati" in r.json()["detail"]
    assert fake.calls == []


def test_knowledge_works_without_mealie(client, fake):
    no_mealie = {"X-Brain-User": "ospite", "X-Connector-Token": ""}
    r = client.get("/cucina/converti?quantita=1&da=kg&a=g", headers=no_mealie)
    assert r.status_code == 200 and "1000" in r.text
    assert client.get("/cucina/cottura/tabella", headers=no_mealie).status_code == 200
    r = client.get("/cucina/scala", headers=no_mealie,
                   params={"a": 4, "da": 2, "ingredienti": "200 g farina; 2 uova"})
    assert r.status_code == 200 and "400 g" in r.text
    # a cookbook recipe does need Mealie: a clear message, Mealie never called
    r = client.get("/cucina/scala", headers=no_mealie, params={"a": 4, "ricetta": "carbonara"})
    assert r.status_code == 401 and "Moduli collegati" in r.json()["detail"]
    # the calculator skips the kitchen-tools check without Mealie...
    r = client.post("/cucina/cottura", headers=no_mealie, json={"alimento": "T-bone", "peso_g": 1000})
    assert r.status_code == 200, r.text
    assert fake.calls == []
    # ...and reads the caller's tools when Mealie is there
    assert client.post("/cucina/cottura", json={"alimento": "T-bone", "peso_g": 1000}).status_code == 200
    assert any(path == "/organizers/tools" for _, path, _ in fake.calls)


def test_document_marks_the_operations_that_need_no_connector(client):
    doc = client.get("/openapi.json").json()
    marked = {op["operationId"] for item in doc["paths"].values() for op in item.values()
              if op.get("x-second-brain") == {"connector": "optional"}}
    assert marked == NO_MEALIE_OPS


def test_health_and_document_need_no_person(client):
    bare = {"X-Brain-User": "", "X-Connector-Token": ""}
    assert client.get("/health", headers=bare).status_code == 200
    r = client.get("/openapi.json", headers=bare)
    assert r.status_code == 200
    text = r.text.lower()
    # the identity headers are never parameters the model could fill
    assert "x-brain-user" not in text and "x-connector" not in text


def test_env_token_is_not_a_fallback(client, fake, monkeypatch):
    monkeypatch.setenv("MEALIE_TOKEN", "tok")
    r = client.get("/strumenti", headers={"X-Connector-Token": ""})
    assert r.status_code == 401 and fake.calls == []


def test_one_client_per_request_with_the_callers_token(client, fake, made):
    assert client.get("/strumenti").status_code == 200
    assert client.get("/strumenti", headers={"X-Brain-User": "bob",
                                             "X-Connector-Token": "tok-bob"}).status_code == 200
    assert [(b, p) for b, p, _ in made] == [("http://mealie.test", "https://mealie.example")] * 2
    assert [m._client.headers["authorization"] for _, _, m in made] == ["Bearer tok", "Bearer tok-bob"]
    assert all(m._client.is_closed for _, _, m in made)


def test_shopping_lists_are_the_callers_household(client, fake):
    bob = {"X-Brain-User": "bob", "X-Connector-Token": "tok-bob"}
    assert client.post("/spesa/aggiungi", json={"voci": ["latte"]}).status_code == 200
    assert client.post("/spesa/aggiungi", json={"voci": ["uova"]}, headers=bob).status_code == 200
    mine = client.get("/spesa").text
    hers = client.get("/spesa", headers=bob).text
    assert "latte" in mine and "uova" not in mine
    assert "uova" in hers and "latte" not in hers
    assert {x["hh"] for x in fake.lists} == {HH, "bob"}


def test_connector_url_must_be_allowed(client, fake, made, monkeypatch):
    r = client.get("/strumenti", headers={"X-Connector-Url": "http://169.254.169.254"})
    assert r.status_code == 400 and "MEALIE_ALLOWED_URLS" in r.text and made == []
    monkeypatch.setenv("MEALIE_ALLOWED_URLS", "http://mealie-bob:9000/, ftp://nope")
    r = client.get("/strumenti", headers={"X-Connector-Url": "http://mealie-bob:9000"})
    assert r.status_code == 200
    assert made[-1][:2] == ("http://mealie-bob:9000", "http://mealie-bob:9000")
    # the default instance, spelled with a trailing slash, is the default instance
    client.get("/strumenti", headers={"X-Connector-Url": "http://mealie.test/"})
    assert made[-1][:2] == ("http://mealie.test", "https://mealie.example")


def test_api_key_still_required_first(client, fake, monkeypatch):
    monkeypatch.setenv("CHEF_API_KEY", "s3cret")
    assert client.get("/strumenti").status_code == 401
    r = client.get("/strumenti", headers={"Authorization": "Bearer s3cret"})
    assert r.status_code == 200
