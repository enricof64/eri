# SPDX-License-Identifier: AGPL-3.0-only
"""CalDAV calendar — past and future appointments. Source name: `calendar`."""

import re
from html import unescape
from typing import Dict, List, Tuple
from urllib.parse import urlsplit

from .. import dav
from .base import Connection, Connector, DocRef, Document, SCOPE_PER_USER, field


def has_calendar(owner: str, cfg: Dict, fallback_owner: str) -> bool:
    """Se `owner` ha un calendario da interrogare, prima ancora delle credenziali.

    Stesso insieme di `caldav_connections()` in mem0-ingest: chi ha salvato una
    connessione `caldav`, più l'utente storico sempre, anche a registro vuoto.
    È il motivo per cui la domanda «ha un calendario?» è separata da «con quali
    credenziali?»: il registro può non avere nessuna riga `caldav` mentre
    `alice` ha una connessione `nextcloud` con URL, utente e password IDENTICI
    alle NEXTCLOUD_* del compose. Dedurre il calendario dalle sole credenziali
    gli attribuirebbe l'agenda che l'ingest indicizza come `family` — tutti i
    chunk `source='calendar'` — e /v1/ask etichetterebbe come proprio, senza
    `[shared]`, quello che il layer documenti mostra come condiviso. Due
    proprietari per lo stesso appuntamento, nessun errore.

    Il gradino Nextcloud di `creds_for` resta quello che era: riempie i campi di
    una connessione `caldav` lasciata vuota, che è ciò che l'aiuto del campo URL
    promette. Non crea un calendario a chi non l'ha collegato.
    """
    return bool(cfg) or (owner or "").strip().lower() == (fallback_owner or "").strip().lower()


def creds_for(owner: str, cfg: Dict, nextcloud_cfg: Dict,
              env: Tuple[str, str, str], fallback_owner: str) -> Tuple[str, str, str]:
    """(url, utente, password) del calendario di `owner`, in tre gradini.

    Sta in brain_core, e non due volte nei servizi, perché i due consumatori
    devono rispondere IDENTICI: mem0-ingest la usa per decidere sotto quale
    utente indicizzare gli eventi, mem0-api per decidere quale agenda leggere
    quando quell'utente fa una domanda a /v1/ask. Se divergono, l'ingest scrive
    il calendario di uno e la risposta mostra quello di un altro — senza
    eccezioni, senza log, con il gate verde. È il caso muto che la PR #8 aveva
    dichiarato e non chiuso.

    1. la connessione `caldav` dell'utente (registro davanti, ambiente dietro);
    2. la sua connessione `nextcloud` — è ciò che promette l'aiuto del campo URL
       qui sotto, «su Nextcloud lascia vuoto per riusare le credenziali
       Nextcloud», letto per-utente ora che anche Nextcloud è per-account;
    3. solo per `fallback_owner` (CALDAV_OWNER), le credenziali d'ambiente.

    Il terzo gradino è ristretto all'utente storico di proposito. Se valesse per
    tutti, un secondo utente che salva una connessione vuota si ritroverebbe
    indicizzato — e mostrato — il calendario dell'account Nextcloud condiviso
    sotto il proprio nome: gli stessi eventi due volte, attribuiti a chi non li
    ha. Meglio uno skip che si legge nei log.
    """
    cfg = cfg or {}
    nc = nextcloud_cfg or {}
    url = (cfg.get("url") or nc.get("url") or "").strip()
    user = (cfg.get("user") or nc.get("user") or "").strip()
    pwd = (cfg.get("password") or nc.get("password") or "").strip()
    if (owner or "").strip().lower() == (fallback_owner or "").strip().lower():
        env_url, env_user, env_pwd = env
        url, user, pwd = url or env_url, user or env_user, pwd or env_pwd
    return url.rstrip("/"), user, pwd


def dav_root(url: str, user: str = "") -> str:
    """Radice DAV da un URL di connessione.

    Un URL che contiene già `/dav/` è un percorso CalDAV esplicito e si usa tale
    e quale; altrimenti si assume la forma Nextcloud, la sola verificata contro
    un server vero. Gemella di `caldav_home` nell'ingest, che dallo stesso URL
    ricava la home delle collezioni: qui serve la radice, perché python-caldav
    arriva ai calendari dal principal.
    """
    u = (url or "").rstrip("/")
    # Scoperta RFC 6764 riuscita (`brain_core.dav.ensure`): il server ha dichiarato
    # dove stanno i calendari, quindi l'URL scritto dalla persona NON è Nextcloud e
    # non si allunga. Funzione pura: legge solo la cache, mai la rete.
    if user and dav.cached("caldav", url, user):
        return u
    # La barra finale si rimette PRIMA del confronto. Cercare `/dav/` in un URL
    # già ripulito è un caso limite che sbaglia in silenzio: la forma più ovvia
    # che un utente incolla, `https://host/dav/`, diventa `https://host/dav` e
    # non contiene più `/dav/` — verrebbe trattata come Nextcloud e allungata a
    # `https://host/dav/remote.php/dav`, un 404. È il difetto che `caldav_home`
    # nell'ingest ha ancora, e per cui esiste il test qui accanto.
    return u if "/dav/" in f"{u}/" else f"{u}/remote.php/dav"


def collections_home(url: str, user: str) -> Tuple[str, str]:
    """(home delle collezioni calendario, origine) da un URL di connessione.

    Gemella di `dav_root`, che dà la radice da passare al client: qui serve
    l'insieme su cui fare PROPFIND Depth:1 per ottenere le collezioni. Stessa
    regola sul `/dav/` esplicito, e stessa barra rimessa PRIMA del confronto.

    L'origine torna insieme alla home perché gli href di una risposta DAV sono
    percorsi assoluti senza schema né host: per farne un URL servono entrambi.
    """
    u = (url or "").rstrip("/")
    found = dav.cached("caldav", url, user)
    if found:      # la scoperta ha trovato il servizio: la home è quella dichiarata dal server
        sp = urlsplit(found.home)
        return found.home, f"{sp.scheme}://{sp.netloc}"
    home = f"{u}/" if "/dav/" in f"{u}/" else f"{u}/remote.php/dav/calendars/{user}/"
    sp = urlsplit(home)
    # Un URL senza schema non ha un'origine: tornare `://` produrrebbe un URL
    # rotto che il chiamante userebbe senza accorgersene. Meglio l'URL così
    # com'è, che almeno fallisce dove si vede.
    return home, (f"{sp.scheme}://{sp.netloc}" if sp.scheme and sp.netloc else u)


# I prefissi di namespace NON sono garantiti: `d:` è quello di Nextcloud, ma
# `D:` e nessun prefisso sono altrettanto validi in XML. Le espressioni li
# accettano tutti. Il `(?![^>]*/>)` su displayname esclude il tag auto-chiuso
# `<d:displayname/>` — senza, la ricerca del tag di chiusura proseguirebbe nel
# resto della risposta e attribuirebbe a una collezione senza nome il nome di un
# altro elemento, sbagliando in silenzio invece di lasciare il campo vuoto.
_RESP_RE = re.compile(r"<(?:\w+:)?response[^>]*>(.*?)</(?:\w+:)?response>", re.S | re.I)
_HREF_RE = re.compile(r"<(?:\w+:)?href[^>]*>([^<]*)</(?:\w+:)?href>", re.I)
_NAME_RE = re.compile(r"<(?:\w+:)?displayname(?![^>]*/>)[^>]*>(.*?)</(?:\w+:)?displayname>",
                      re.S | re.I)
_CTAG_RE = re.compile(r"<(?:\w+:)?getctag[^>]*>([^<]*)</(?:\w+:)?getctag>", re.I)


def parse_collections(xml: str, home: str) -> List[Tuple[str, str, str]]:
    """[(href, nome, ctag)] delle collezioni figlie di `home`, dall'XML di un
    PROPFIND Depth:1.

    Esiste perché è l'UNICO modo verificato di arrivare a tutte le collezioni.
    L'alternativa ovvia — `python-caldav`, `client.principal().calendars()` —
    ricostruisce l'URL di ogni collezione a partire dal DISPLAY NAME, e su un
    nome che contiene caratteri da codificare produce un URL che il server non
    risolve. Esempio (nome inventato, forma reale):

        href reale   .../admin/Feste%2bnazionali%2b%2528Google%2b...%2529/
        python-caldav .../admin/Feste%2Bnazionali%2B%28Google%2B...%29/

    `%2528` è un `%28` a sua volta codificato: il nome della collezione contiene
    davvero la sequenza `%28`, e chi la ricostruisce dal display name la
    decodifica una volta di troppo. Le collezioni con nomi cosi' — tipicamente
    gli import da Google Calendar — rispondono **404**; le altre no. Per href
    passano tutte.

    Il danno non è il 404: è che chi lo raccoglie lo mette in un campo
    `calendar_errors` che nessuno legge, e l'endpoint risponde 200 con gli
    eventi delle sole collezioni sopravvissute. Nella finestra dell'ingest
    (-45/+400 giorni) sono 22 eventi su 186 che spariscono senza che niente
    diventi rosso.

    Non filtra per nome: le collezioni senza `displayname` (inbox, outbox,
    trashbin) tornano con nome vuoto e decide il chiamante. mem0-api le scarta
    perché senza nome non sono né mostrabili né selezionabili; l'ingest le tiene
    perché è ciò che ha sempre fatto e un REPORT su una collezione vuota costa
    quanto un errore in meno da spiegare (misurato: inbox/outbox/trashbin
    rispondono 207 con zero eventi).
    """
    base = (urlsplit(home or "").path or (home or "")).rstrip("/")
    out: List[Tuple[str, str, str]] = []
    for resp in _RESP_RE.findall(xml or ""):
        href = next(iter(_HREF_RE.findall(resp)), "").strip()
        if not href:
            continue
        path = urlsplit(href).path or href
        # L'unico scarto e' la home stessa: un PROPFIND Depth:1 restituisce
        # quella e i suoi figli, quindi «non e' la home» basta a dire «e' una
        # collezione». Verificare in piu' che l'href sia un PREFISSO della home
        # sembra piu' sicuro e non lo e': il server risponde con i percorsi
        # SUOI, che non devono coincidere con quelli che abbiamo indovinato
        # dall'URL di connessione — il nome DAV del principal puo' differire
        # dall'utente con cui ci si autentica, e dietro un proxy il prefisso
        # cambia. Un controllo del genere non solleva niente: si limita a
        # restituire zero collezioni, cioe' un calendario vuoto senza errori.
        if path.rstrip("/") == base:
            continue
        name = unescape(next(iter(_NAME_RE.findall(resp)), "")).strip()
        ctag = unescape(next(iter(_CTAG_RE.findall(resp)), "")).strip()
        out.append((href, name, ctag))
    return out


def collection_url(href: str, origin: str) -> str:
    """URL assoluto di una collezione dall'href della risposta DAV.

    L'href va usato TALE E QUALE, senza normalizzarlo: la sua codifica percento
    è esattamente ciò che distingue una collezione esistente da un 404 (vedi
    `parse_collections`). Qui si aggiunge solo schema e host quando mancano.
    """
    h = (href or "").strip()
    return h if h.startswith("http://") or h.startswith("https://") else f"{origin}{h}"


class CalDAV(Connector):
    key = "caldav"
    label = "Calendario (CalDAV)"
    icon = "▦"
    category = "eventi"
    scope = SCOPE_PER_USER
    summary = "Appuntamenti passati e futuri, ancorati nel tempo."
    docs = "https://docs.nextcloud.com/server/latest/user_manual/en/groupware/calendar.html"
    unlocks = "Your calendar in chat and on Today: read, add and move events."
    order = 70
    reuses = "nextcloud"

    fields = [
        # `required=False` e non True: l'aiuto qui sotto dice di lasciarlo
        # vuoto, e dal 2026-09-03 il codice lo onora davvero (`caldav_creds`
        # ripiega sulla connessione Nextcloud dello STESSO utente). Con
        # `required=True` una configurazione valida risultava "incompleta" nella
        # UI — un campo obbligatorio che l'aiuto invita a non compilare.
        field("url", "URL CalDAV", "url",
              help="Su Nextcloud lascia vuoto per riusare le credenziali Nextcloud."),
        field("user", "Utente", "text"),
        field("password", "Password", "secret"),
        field("days_back", "Giorni indietro", "int", default="45"),
        field("days_forward", "Giorni avanti", "int", default="400"),
    ]
    # Il valore predefinito e' 400 e non 90 perche' da quando le ricorrenze le
    # espande il server (7a010b1) una ricorrenza annuale entra nel RAG solo se
    # una sua occorrenza cade nella finestra: con 90 giorni un compleanno di
    # marzo sparirebbe da giugno a dicembre. Deve restare allineato a
    # CALDAV_DAYS_FORWARD in mem0-ingest: da quando l'ingest e' per-utente
    # (2026-09-03) questo campo non e' piu' decorativo — il modulo lo legge da
    # `cfg`, quindi un 90 prefissato dalla UI accorcerebbe davvero la finestra.
    # Solo le due finestre hanno una variabile storica: url/utente/password
    # venivano riusati da Nextcloud, non avevano un env proprio.
    env = {"days_back": "CALDAV_DAYS_BACK", "days_forward": "CALDAV_DAYS_FORWARD"}
    source = "calendar"
    consumers = ["mem0-api", "mem0-ingest"]

    # TODO(migrazione): portare qui `ingest_calendar`. `list()` = REPORT
    # calendar-query sulla finestra [oggi-days_back, oggi+days_forward], con
    # l'ETag come version; `fetch()` = parsing del VEVENT.
    async def list(self, conn: Connection) -> list:
        raise NotImplementedError("caldav.list: vedi ingest_calendar in mem0-ingest/ingest.py")

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        raise NotImplementedError("caldav.fetch: vedi ingest_calendar in mem0-ingest/ingest.py")
