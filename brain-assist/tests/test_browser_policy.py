# SPDX-License-Identifier: AGPL-3.0-only
"""The browser approval classifier (SPEC §157.3): what asks the phone and
what does not. The owner's rule: not an approval for everything — only
payments, deletions, sends that commit, legal terms, account settings,
credentials. Many labels, Italian and English (and a few FR/DE/ES)."""
import pytest

from assist.browser.policy import classify

POST_FORM = {"method": "post", "fields": 3, "text_fields": 3, "submits": ["Invia"]}
SEARCH_FORM = {"method": "get", "fields": 1, "search": True, "submits": ["Cerca"]}
LOGIN_FORM = {"method": "post", "fields": 2, "has_password": True, "submits": ["Accedi"]}
PAY_FORM = {"method": "post", "fields": 4, "has_payment": True, "submits": ["Continua"]}
SIGNUP_FORM = {"method": "post", "fields": 4, "has_password": True, "submits": ["Continua"]}


def btn(name, **kw):
    return {"tag": "button", "type": kw.pop("type", "button"), "role": "button", "name": name, **kw}


def submit(name, **kw):
    return {"tag": "button", "type": "submit", "role": "button", "name": name, **kw}


def link(name, href="https://shop.example/p/1"):
    return {"tag": "a", "role": "link", "name": name, "href": href}


PAGE = {"url": "https://shop.example/prodotto/1", "title": "Scarpe - Acme", "headings": ["Scarpe da corsa"]}
CHECKOUT = {"url": "https://shop.example/checkout", "title": "Cassa", "headings": ["Pagamento"]}
SETTINGS = {"url": "https://site.example/account/settings", "title": "Impostazioni account", "headings": []}


@pytest.mark.parametrize("label", [
    "Paga ora", "Paga 12,00 €", "Acquista ora", "Compra", "Conferma ordine", "Conferma l'acquisto",
    "Procedi al pagamento", "Ordina ora", "Completa l'ordine", "Abbonati", "Dona ora",
    "Pay now", "Buy now", "Place order", "Place your order", "Complete purchase", "Checkout",
    "Check out", "Confirm payment", "Subscribe", "Payer", "Valider la commande", "Jetzt kaufen",
    "Zahlungspflichtig bestellen", "Comprar"])
def test_payment_buttons_ask(label):
    d = classify("click", btn(label), None, PAGE)
    assert d.ask and d.category == "payment", label


@pytest.mark.parametrize("label", [
    "Elimina", "Elimina account", "Cancella account", "Rimuovi", "Svuota il cestino", "Disiscriviti",
    "Delete", "Delete account", "Remove", "Unsubscribe", "Deactivate", "Close my account",
    "Supprimer", "Löschen", "Eliminar"])
def test_delete_buttons_ask(label):
    d = classify("click", btn(label), None, PAGE)
    assert d.ask and d.category == "delete", label


@pytest.mark.parametrize("label", [
    "Invia", "Invia messaggio", "Invia la richiesta", "Pubblica", "Prenota", "Prenota ora",
    "Conferma prenotazione", "Registrati", "Iscriviti", "Crea account", "Candidati", "Rispondi",
    "Send", "Send message", "Submit", "Submit application", "Post", "Publish", "Book now", "Reserve",
    "Sign up", "Register", "Create account", "Apply now", "Envoyer", "Absenden", "Enviar", "Conferma"])
def test_send_buttons_ask(label):
    d = classify("click", submit(label), POST_FORM, PAGE)
    assert d.ask and d.category in ("send", "submit"), label


@pytest.mark.parametrize("label", [
    "Avanti", "Continua", "Successivo", "Indietro", "Mostra altro", "Dettagli", "Chiudi", "Annulla",
    "Next", "Continue", "Back", "Show more", "Details", "Close", "Cancel", "Apri", "Menu",
    "Filtra", "Ordina per prezzo", "Aggiungi al carrello", "Add to cart", "Ajouter au panier",
    "Taglia 42", "Colore: rosso", "Leggi le recensioni", ""])
def test_ordinary_buttons_free(label):
    d = classify("click", btn(label), None, PAGE)
    assert not d.ask, (label, d)


@pytest.mark.parametrize("label", ["Prenota", "Registrati", "Acquista", "Invia", "Checkout", "Paga",
                                   "Carrello", "Il mio account", "Contatti", "Leggi tutto"])
def test_links_are_free_even_with_risky_words(label):
    # a link only navigates: the commit is a button on the next page
    assert not classify("click", link(label), None, PAGE).ask


@pytest.mark.parametrize("label", ["Elimina", "Unsubscribe", "Annulla l'iscrizione", "Cancella account"])
def test_links_that_delete_ask(label):
    d = classify("click", link(label, "https://news.example/unsub?id=1"), None, PAGE)
    assert d.ask and d.category == "delete"


def test_search_and_login_forms_free():
    assert not classify("click", submit("Cerca"), SEARCH_FORM, PAGE).ask
    assert not classify("submit", {"tag": "input", "type": "search"}, SEARCH_FORM, PAGE).ask
    assert not classify("click", submit("Go"), {"method": "get", "fields": 2}, PAGE).ask
    assert not classify("click", submit("Accedi"), LOGIN_FORM, PAGE).ask
    assert not classify("click", submit("Sign in"), dict(LOGIN_FORM, submits=["Sign in"]), PAGE).ask
    assert not classify("submit", {"tag": "input", "type": "password"}, LOGIN_FORM, PAGE).ask


def test_unsure_post_form_asks():
    d = classify("click", submit("OK"), dict(POST_FORM, submits=["OK"]), {"url": "https://x.example/a"})
    assert d.ask, d
    d = classify("click", submit("Vai"), dict(POST_FORM, submits=["Vai"], search=False), PAGE)
    assert not d.ask   # «Vai» is a search/go word
    d = classify("click", submit("Salva"), POST_FORM, PAGE)
    assert d.ask and d.category == "submit"


def test_enter_in_a_field_is_judged_as_the_form():
    field = {"tag": "input", "type": "text", "role": "textbox", "name": "Messaggio"}
    assert classify("submit", field, POST_FORM, PAGE).ask
    assert not classify("submit", field, SEARCH_FORM, PAGE).ask
    # no form (a single-page app): a search box searches, a message box sends
    assert classify("submit", field, None, PAGE).ask
    assert classify("submit", {"tag": "div", "role": "textbox", "name": "Scrivi un messaggio"}, None, PAGE).ask
    for box in ({"tag": "textarea", "role": "combobox", "name": "Cerca"},
                {"tag": "input", "type": "search", "role": "searchbox", "name": ""},
                {"tag": "input", "type": "text", "role": "textbox", "name": "", "field": "q"},
                {"tag": "input", "type": "text", "role": "textbox", "name": "Search products"}):
        assert not classify("submit", box, None, PAGE).ask, box


def test_next_step_in_forms():
    assert not classify("click", submit("Continua"), dict(POST_FORM, submits=["Continua"]), PAGE).ask
    d = classify("click", submit("Continua"), SIGNUP_FORM, PAGE)
    assert d.ask and d.category == "send"            # creates an account
    d = classify("click", submit("Continua"), PAY_FORM, CHECKOUT)
    assert d.ask and d.category == "payment"


def test_checkout_page():
    form = {"method": "post", "fields": 5, "submits": ["Conferma"]}
    assert classify("click", submit("Conferma"), form, CHECKOUT).ask
    form = {"method": "post", "fields": 5, "submits": ["Spedisci qui"]}
    assert classify("click", submit("Spedisci qui"), form, CHECKOUT).ask
    form = {"method": "post", "fields": 5, "submits": ["Continua"]}
    assert not classify("click", submit("Continua"), form, CHECKOUT).ask


def test_typing():
    assert not classify("type", {"tag": "input", "type": "email", "name": "Email"}).ask
    assert not classify("type", {"tag": "textarea", "name": "Messaggio"}).ask
    d = classify("type", {"tag": "input", "type": "password", "password": True})
    assert d.ask and d.category == "credentials"
    for el in ({"tag": "input", "autocomplete": "cc-number"}, {"tag": "input", "field": "cardnumber"},
               {"tag": "input", "field": "cvc"}, {"tag": "input", "field": "iban"},
               {"tag": "input", "frame_host": "js.stripe.com"}, {"tag": "input", "payment": True}):
        d = classify("type", el)
        assert d.ask and d.category == "payment", el


def test_payment_provider_frame_button():
    d = classify("click", btn("Continua", frame_host="checkout.paypal.com"), None, PAGE)
    assert d.ask and d.category == "payment"


def test_legal_terms_but_not_cookie_banners():
    box = {"tag": "input", "type": "checkbox", "role": "checkbox", "name": "Accetto i termini e le condizioni"}
    d = classify("click", box, POST_FORM, PAGE)
    assert d.ask and d.category == "legal"
    assert not classify("click", dict(box, checked=True), POST_FORM, PAGE).ask      # unticking
    assert not classify("click", {"tag": "input", "type": "checkbox", "role": "checkbox",
                                  "name": "Ricordami"}, LOGIN_FORM, PAGE).ask
    d = classify("click", btn("Accetto", dialog="Termini di servizio aggiornati"),
                 None, {"title": "Termini e condizioni"})
    assert d.ask and d.category == "legal"
    d = classify("click", btn("I agree to the Terms"), None, PAGE)
    assert d.ask and d.category == "legal"
    for label in ("Accetta tutti", "Accetta i cookie", "Accept all", "Rifiuta", "OK", "Personalizza"):
        assert not classify("click", btn(label, banner=True), None, PAGE).ask, label
        assert not classify("click", btn(label, dialog="Questo sito usa i cookie"), None, PAGE).ask, label


def test_account_settings():
    d = classify("click", submit("Salva modifiche"), POST_FORM, SETTINGS)
    assert d.ask and d.category == "settings"
    d = classify("click", btn("Aggiorna"), None, {"url": "https://x.example/profile", "title": "Profilo"})
    assert d.ask and d.category == "settings"
    assert not classify("click", btn("Aggiorna"), None, PAGE).ask      # refreshing a list


def test_model_declared_intent():
    # a consequential intent always asks, whatever the element
    for intent, cat in (("purchase", "payment"), ("send", "send"), ("delete", "delete"),
                        ("accept_terms", "legal"), ("change_settings", "settings"), ("submit", "submit")):
        d = classify("click", btn("Avanti"), None, PAGE, intent=intent)
        assert d.ask and d.category == cat
    # a harmless intent never makes a risky element free
    assert classify("click", btn("Paga ora"), None, PAGE, intent="navigate").ask
    assert classify("click", submit("Invia"), POST_FORM, PAGE, intent="fill").ask


def test_reading_and_moving_are_free():
    for a in ("read", "scroll", "wait", "back", "navigate", "download", "select"):
        assert not classify(a, btn("Elimina")).ask, a


def test_disabled_is_free():
    assert not classify("click", btn("Paga", disabled=True), None, PAGE).ask
