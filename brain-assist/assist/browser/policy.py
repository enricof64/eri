# SPDX-License-Identifier: AGPL-3.0-only
"""Which browser steps need the owner's approval (SPEC §157.3).

The owner's rule: NOT an approval for everything («se no lo faccio io»).
Free: navigating, reading, searching, filling fields, clicking ordinary links
and buttons, downloading. Asked on the phone, only for consequential steps
that are hard to undo:

| category   | e.g.                                                          |
|------------|---------------------------------------------------------------|
| `payment`  | Paga, Acquista, Conferma ordine, Checkout, Buy now, typing into a card field |
| `delete`   | Elimina, Cancella account, Rimuovi, Delete, Unsubscribe       |
| `send`     | Invia, Pubblica, Prenota, Registrati, Candidati, Send, Post, Book, Sign up |
| `submit`   | a POST form that is not a search/filter/login, with no clearer word |
| `legal`    | accepting terms/conditions (never cookie banners)             |
| `settings` | Salva/Aggiorna/Cambia on an account, profile or security page |
| `credentials` | using a saved login (cookies) on a site                     |
| `exfil`    | sending data out after this turn read private data (§157.5)   |

How: `classify(action, element, form, page, intent)` looks at the target
element (role, accessible name, type, field attributes), its form (method,
fields, search/login, payment or password fields), the page (URL, title,
headings) and the model-declared `intent`. A consequential intent declared
by the model always asks; a free intent never makes a risky element free.
When unsure (a POST form with fields and no clearer word) it asks.

Pure functions, no I/O: tested case by case (tests/test_browser_policy.py).
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Dict, Optional
from urllib.parse import urlsplit

FREE = "free"
ASK = "ask"

# The categories a person may allow for the rest of a browser session on one
# site («Consenti su questo sito per questa sessione», §157.3): repeated sends
# and form submits. Payments, deletions, credentials, legal terms and account
# settings are asked every time.
REMEMBERABLE = frozenset({"send", "submit", "exfil"})

# Intents the model may declare (the `intent` parameter of the click/type tools)
INTENTS = ("navigate", "fill", "search", "open", "login", "submit", "send", "purchase", "delete",
           "accept_terms", "change_settings", "other")
INTENT_CATEGORY = {"submit": "submit", "send": "send", "purchase": "payment", "delete": "delete",
                   "accept_terms": "legal", "change_settings": "settings"}


@dataclass(frozen=True)
class Decision:
    level: str            # FREE | ASK
    category: str = ""    # see the table above ("" when free)
    reason: str = ""      # one short English phrase (model, logs); the card has its own words

    @property
    def ask(self) -> bool:
        return self.level == ASK


def _fold(s: Any) -> str:
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
    return " ".join(s.replace("’", "'").split())


def _rx(*words: str) -> re.Pattern:
    return re.compile(r"(?<![a-z])(?:" + "|".join(words) + r")(?![a-z])")


PAYMENT = _rx(
    r"pag(a|are|o|ate)( ora| adesso| subito| con| ora e)?", r"paga e ordina", r"pagamento", r"procedi al pagamento",
    r"acquist(a|are|o)( ora| adesso)?", r"compra( ora| adesso)?", r"conferma (l')?(ordine|acquisto|pagamento)",
    r"invia (l')?ordine", r"ordina(?! per| in base| by)( ora| adesso)?", r"completa (l')?(ordine|acquisto)", r"effettua (l')?ordine",
    r"abbonati", r"sottoscrivi", r"dona( ora)?", r"ricarica",
    r"pay( now| with)?", r"buy( now| it now)?", r"purchase", r"place (your )?order", r"complete (the )?(order|purchase)",
    r"confirm (the )?(order|purchase|payment)", r"check ?out", r"subscribe( now)?", r"donate", r"order now",
    r"payer", r"acheter", r"commander", r"valider (la |ma )?commande", r"jetzt kaufen", r"kaufen",
    r"zahlungspflichtig bestellen", r"bezahlen", r"pagar", r"comprar")
DELETE = _rx(
    r"elimin(a|are)( (definitivamente|account|profilo|tutto))?", r"cancell(a|are)( (account|profilo|definitivamente|tutto))?",
    r"rimuov(i|ere)", r"svuota", r"disiscriviti", r"annulla (l')?iscrizione", r"chiudi (il )?(conto|account)",
    r"disattiva (l')?account", r"delete( (account|forever|permanently))?", r"remove", r"erase", r"wipe",
    r"unsubscribe", r"deactivate", r"close (my |the )?account", r"supprimer", r"effacer", r"loschen",
    r"entfernen", r"eliminar", r"borrar",
    # an icon-only control named from its class («trash icon», snapshot.py iconHint)
    r"trash( can)? icon", r"bin icon", r"cestino", r"waste ?basket")
SEND = _rx(
    r"invi(a|are)( (il )?(messaggio|modulo|richiesta|email|e-mail|mail|candidatura|commento|recensione))?",
    r"manda", r"spedisci", r"pubblica", r"posta", r"condividi", r"rispondi", r"prenota( ora)?",
    r"conferma (la )?prenotazione", r"riserva", r"registrati", r"iscriviti", r"crea (un |il )?(account|profilo)",
    r"candidati", r"firma", r"vota", r"commenta", r"inoltra", r"sottometti", r"conferma",
    r"send( (message|email|request))?", r"submit( (application|request|form|review))?", r"post( (comment|reply))?",
    r"publish", r"share", r"reply", r"book( now)?", r"reserve", r"confirm( (booking|reservation))?",
    r"sign ?up", r"register", r"create (an |my )?account", r"apply( now)?", r"sign", r"vote", r"tweet",
    r"envoyer", r"publier", r"reserver", r"s'inscrire", r"inscription", r"soumettre", r"valider",
    r"senden", r"absenden", r"veroffentlichen", r"buchen", r"registrieren", r"enviar", r"publicar", r"reservar")
SAVE = _rx(r"salva( (modifiche|impostazioni|profilo))?", r"aggiorna", r"cambia", r"modifica", r"applica",
           r"save( changes| settings)?", r"update", r"change", r"apply", r"enregistrer", r"speichern",
           r"guardar")
LEGAL = _rx(r"accett(o|a|are)( (i |le )?(termini|condizioni|contratto))?", r"acconsento", r"accetto e continuo",
            r"(i )?agree", r"i accept", r"accept( (the )?terms)?", r"j'accepte", r"accepter",
            r"zustimmen", r"acepto")
LEGAL_CONTEXT = _rx(r"termini", r"condizioni", r"contratto", r"terms", r"conditions", r"agreement",
                    r"conditions generales", r"cgv", r"cgu", r"agb", r"eula", r"liberatoria", r"regolamento")
SEARCH_FIELD = _rx(r"q", r"query", r"search", r"s", r"k", r"keywords?", r"cerca", r"ricerca", r"term")
COOKIE = _rx(r"cookies?", r"consent(ement)?", r"gdpr", r"tracciamento", r"tracking", r"preferenze privacy")
LOGIN = _rx(r"accedi", r"entra", r"login", r"log in", r"sign in", r"connexion", r"se connecter", r"anmelden",
            r"iniciar sesion", r"continua con")
SEARCH = _rx(r"cerca", r"ricerca", r"search", r"find", r"trova", r"filtra", r"filter", r"go", r"vai",
             r"rechercher", r"suchen", r"buscar", r"applica filtri")
NAV = _rx(r"avanti", r"continua", r"successivo", r"indietro", r"next", r"continue", r"back", r"previous",
          r"chiudi", r"close", r"annulla", r"cancel", r"rifiuta", r"reject", r"mostra", r"show", r"more",
          r"altro", r"apri", r"open", r"dettagli", r"details", r"vai al carrello", r"view cart",
          r"procedi", r"proceed", r"suivant", r"weiter", r"siguiente")
CART = _rx(r"aggiungi al carrello", r"add to (cart|basket|bag)", r"ajouter au panier",
           r"in den warenkorb", r"anadir al carrito", r"metti nel carrello")
SETTINGS_CONTEXT = _rx(r"impostazioni", r"settings", r"account", r"profilo", r"profile", r"sicurezza",
                       r"security", r"privacy", r"password", r"preferenze", r"preferences", r"parametres",
                       r"einstellungen", r"configuracion", r"il mio conto", r"my account")
CHECKOUT_CONTEXT = _rx(r"checkout", r"cassa", r"pagamento", r"payment", r"carrello", r"cart", r"basket",
                       r"riepilogo ordine", r"order summary", r"paiement", r"kasse")
PAYMENT_HOSTS = ("stripe.com", "paypal.com", "adyen.com", "braintreegateway.com", "braintree-api.com",
                 "checkout.com", "klarna.com", "satispay.com", "nexi.it", "xpay.nexigroup.com",
                 "worldpay.com", "mollie.com", "squareup.com", "sumup.com", "scalapay.com",
                 "pay.google.com", "amazonpay", "revolut.com")
PAY_FIELD_RX = re.compile(r"(^|[-_ ])(cc|card|carta|cvv|cvc|csc|iban|expiry|scadenza|cardnumber|ccnumber)"
                          r"([-_ ]|$)", re.I)


def _host(url: str) -> str:
    try:
        return (urlsplit(str(url or "")).hostname or "").lower()
    except ValueError:
        return ""


def _path(url: str) -> str:
    try:
        return _fold(urlsplit(str(url or "")).path.replace("/", " ").replace("-", " ").replace("_", " "))
    except ValueError:
        return ""


def payment_host(host: str) -> bool:
    host = (host or "").lower()
    return any(host == h or host.endswith("." + h) or ("." not in h and h in host)
               for h in PAYMENT_HOSTS)


def payment_field(el: Dict[str, Any]) -> bool:
    if el.get("payment"):
        return True
    ac = str(el.get("autocomplete") or "").lower()
    if ac.startswith("cc-"):
        return True
    return bool(PAY_FIELD_RX.search(str(el.get("field") or ""))) or (
        el.get("frame_host") and payment_host(str(el.get("frame_host"))))


def _page_ctx(page: Dict[str, Any]) -> str:
    heads = " ".join(str(h) for h in (page.get("headings") or [])[:6])
    return _fold(f"{page.get('title') or ''} {heads} {_path(page.get('url') or '')}")


def _is_submit(el: Dict[str, Any], form: Optional[Dict[str, Any]]) -> bool:
    if form is None:
        return False
    tag, ty = el.get("tag"), str(el.get("type") or "")
    return (tag == "button" and ty in ("submit", "")) or (tag == "input" and ty in ("submit", "image"))


def _free_form(form: Dict[str, Any], label: str) -> Optional[str]:
    """Why submitting this form is free (search, filter, login), else None."""
    if form.get("search") or SEARCH.search(label) and not form.get("has_password"):
        return "search"
    if form.get("method", "get") == "get" and not form.get("has_payment") and not form.get("has_file"):
        return "GET form (search or filter)"
    if form.get("has_password") and (LOGIN.search(label) or LOGIN.search(_fold(form.get("heading")))):
        return "login"
    return None


def classify(action: str, element: Optional[Dict[str, Any]] = None, form: Optional[Dict[str, Any]] = None,
             page: Optional[Dict[str, Any]] = None, intent: str = "") -> Decision:
    """The decision for one step. `action`: click | check | type | submit (type
    + Enter) | select | navigate | download | scroll | wait | back | read."""
    el = element or {}
    page = page or {}
    intent = (intent or "").strip().lower()
    if action in ("read", "scroll", "wait", "back", "navigate", "download"):
        return Decision(FREE, reason=f"{action} is free")
    cat = INTENT_CATEGORY.get(intent)
    if cat:
        return Decision(ASK, cat, f"declared intent: {intent}")
    if action == "select":
        return Decision(FREE, reason="choosing an option commits nothing")
    label = _fold(" ".join(str(el.get(k) or "") for k in ("name", "value") if el.get(k)))
    ctx = _page_ctx(page)
    in_banner = bool(el.get("banner")) or bool(COOKIE.search(_fold(el.get("dialog"))))

    if action == "type":
        if el.get("password"):
            return Decision(ASK, "credentials", "password field")
        if payment_field(el):
            return Decision(ASK, "payment", "payment field")
        return Decision(FREE, reason="filling a field commits nothing")

    if action == "submit":
        # Enter in a field: judged as the form's submission
        if form is None:
            # no form: a single-page app decides what Enter does — a search box
            # searches, a message box SENDS (chats, comments). When unsure, ask.
            field = _fold(f"{el.get('field') or ''} {el.get('autocomplete') or ''}")
            if (el.get("role") in ("searchbox", "combobox") or el.get("type") == "search"
                    or SEARCH.search(label) or SEARCH_FIELD.search(field)):
                return Decision(FREE, reason="Enter in a search box")
            return Decision(ASK, "send", "Enter in a box outside a form may send")
        if form.get("has_payment"):
            return Decision(ASK, "payment", "form with payment fields")
        subs = _fold(" ".join(form.get("submits") or []))
        return _judge_label(subs or label, form, ctx, submit=True, in_banner=False)

    # click / check
    if el.get("disabled"):
        return Decision(FREE, reason="disabled element")
    if action == "check" or el.get("role") in ("checkbox", "switch") or el.get("type") == "checkbox":
        if in_banner:
            return Decision(FREE, reason="cookie banner")
        if LEGAL_CONTEXT.search(label) and not el.get("checked"):
            return Decision(ASK, "legal", "accepting terms")
        return Decision(FREE, reason="ticking a box commits nothing")
    if in_banner and (COOKIE.search(label) or LEGAL.search(label) or NAV.search(label)
                      or not label):
        return Decision(FREE, reason="cookie banner")
    if form is not None and form.get("has_payment") and _is_submit(el, form):
        return Decision(ASK, "payment", "submits a form with payment fields")
    if payment_host(str(el.get("frame_host") or "")) and el.get("role") == "button":
        return Decision(ASK, "payment", "button of a payment provider")
    return _judge_label(label, form if _is_submit(el, form) else None, ctx,
                        submit=_is_submit(el, form), in_banner=in_banner, el=el)


def _judge_label(label: str, form: Optional[Dict[str, Any]], ctx: str, *, submit: bool,
                 in_banner: bool, el: Optional[Dict[str, Any]] = None) -> Decision:
    el = el or {}
    if el.get("tag") == "a" and not submit:
        # a link only takes you somewhere: the commit is a button on the next
        # page. Except links that delete or unsubscribe by themselves (GET).
        if DELETE.search(label):
            return Decision(ASK, "delete", f"«{label[:40]}» deletes")
        return Decision(FREE, reason="ordinary link")
    if PAYMENT.search(label):
        return Decision(ASK, "payment", f"«{label[:40]}» pays or orders")
    if DELETE.search(label):
        return Decision(ASK, "delete", f"«{label[:40]}» deletes")
    if LEGAL.search(label) and (LEGAL_CONTEXT.search(label) or LEGAL_CONTEXT.search(ctx)) and not in_banner:
        return Decision(ASK, "legal", "accepting terms")
    if CART.search(label):
        return Decision(FREE, reason="adding to the cart can be undone")
    if LOGIN.search(label) and (form is None or not form.get("has_payment")):
        return Decision(FREE, reason="login")
    if SEND.search(label):
        return Decision(ASK, "send", f"«{label[:40]}» sends or commits")
    if SAVE.search(label) and SETTINGS_CONTEXT.search(ctx):
        return Decision(ASK, "settings", "changes account settings")
    if submit and form is not None:
        why = _free_form(form, label)
        if why:
            return Decision(FREE, reason=why)
        if CHECKOUT_CONTEXT.search(ctx) and not NAV.search(label):
            return Decision(ASK, "payment", "submit on a checkout page")
        if NAV.search(label):
            if form.get("has_password"):
                return Decision(ASK, "send", "creates an account")
            return Decision(FREE, reason="next step of a form")
        # a POST form with fields and no clearer word: when unsure, ask
        return Decision(ASK, "submit", "submits a form")
    return Decision(FREE, reason="ordinary button")


def remembered_key(host: str, category: str) -> str:
    return f"{host}|{category}"
