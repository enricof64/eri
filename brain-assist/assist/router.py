"""Router veloce del turno (SPEC 1.4): regole + parole chiave.

Gli strumenti offerti sono SEMPRE tutti quelli di `CANONICAL` registrati, piu'
tutti quelli annunciati dal telefono, in ordine stabile: il prefisso del prompt
(strumenti + sistema) resta identico fra i turni e resta in cache. La vecchia
selezione per parole chiave (`ROUTER_MODE=dynamic`, gruppi -> strumenti, tetto
di 12) e' stata rimossa il 2026-10-13: in produzione girava solo `full`.

Le regole servono ancora a: gruppi del turno (`groups`), prefetch di strumenti
di sola lettura prevedibili, "intento" brain (domanda personale -> prefetch
delle memorie) e scalata al modello che ragiona (`deep`).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .tools import CANONICAL, REGISTRY
from .tools.packs import preload


def _rx(*words: str) -> re.Pattern:
    return re.compile(r"(?<![a-zà-ù])(?:" + "|".join(words) + r")", re.I)


# Things of the home (devices, sensors). The bare word «casa» routes to the home
# group too, but alone it never prefetches home_state (SPEC §163): «casa» is
# everyday language («mi ritrova a casa qualcosa», «il mutuo della casa»).
_HOME_DEVICE_WORDS = (r"luc[ei]", r"lampad", r"accend", r"spegn", r"acces[aeio]", r"spent[aeio]",
                      r"riscaldament", r"termosifon", r"termostat", r"clima", r"temperatura (?:in|di) casa",
                      r"gradi in", r"prese?\b", r"interruttor", r"tv\b", r"televisor",
                      r"umidit", r"co2", r"netatmo", r"finestr", r"sensor[ei]", r"tapparell",
                      r"allarm[ei](?! alle)", r"antifurt")
# «temperatura» alone is weather; with «casa» (the home group) it is the sensor
HOME_DEVICE = _rx(*_HOME_DEVICE_WORDS, r"temperatur")

RULES: Dict[str, re.Pattern] = {
    "tasks": _rx(r"task", r"cose? da fare", r"to-?do", r"compit", r"attivit[aà] apert",
                 r"aggiungi .*(?:lista|da fare)", r"ricordami di"),
    "calendar": _rx(r"calendari", r"agenda", r"appuntament", r"impegn", r"riunion",
                    r"event[oi]", r"cosa (?:ho|faccio)", r"sono liber", r"meeting",
                    r"compleann"),
    "contacts": _rx(r"chi [eè]", r"contatt", r"numero di", r"telefono di", r"email di",
                    r"indirizzo di", r"compleanno di", r"rubrica"),
    "home": _rx(*_HOME_DEVICE_WORDS, r"casa"),
    "camera": _rx(r"telecamer", r"videocamer", r"\bcan[ei]\b", r"inquadr", r"privacy"),
    "weather": _rx(r"meteo", r"che tempo", r"tempo fa", r"piov", r"pioggia", r"nev[ei]",
                   r"ombrello", r"previsioni", r"temperatura a", r"fa caldo", r"fa freddo"),
    "web": _rx(r"cerca", r"web", r"internet", r"google", r"notizi", r"news", r"ultim[oaei] ",
               r"prezzo", r"quanto costa", r"chi ha vinto", r"risultat", r"orari", r"aperto",
               r"wikipedia", r"che cos'[eè]", r"cos'[eè]"),
    "research": _rx(r"ricerca approfondita", r"deep research", r"analizza (?:a fondo|in profondit)",
                    r"stato (?:della |delle |di una )?ricerc", r"ricerche in corso"),
    "url": re.compile(r"https?://\S+", re.I),
    "remember": _rx(r"ricorda(?:ti)?", r"memorizza", r"salva", r"annota", r"non dimenticare",
                    r"segna(?:ti)?"),
    "journal": _rx(r"diario", r"oggi ho", r"giornata", r"annota nel"),
    # P9: lavoro lungo da delegare in background, posta in sola lettura
    "background": _rx(r"fammi sapere", r"avvisami", r"in background", r"quando hai finito",
                      r"fai (?:una )?ricerca approfondit"),
    "mail": _rx(r"posta", r"casella", r"mail(?! di)", r"e-?mail(?! di)", r"inbox", r"newsletter",
                r"spam"),
    # Condividi con ERI: archiviare un file allegato
    "files": _rx(r"paperless", r"next\s*cloud", r"cartell", r"archivia", r"carica(?:lo|la|li|le)?\b"),
    # SPEC §40: places around the caller (OpenStreetMap)
    "places": _rx(r"qui vicino", r"vicino a me", r"vicino a (?:qui|dove sono)", r"nei dintorni",
                  r"nelle vicinanze", r"in zona", r"(?:pi[uù] )?vicin[oa] ", r"ristorant",
                  r"pizzeri", r"trattori", r"osteri", r"sushi", r"farmaci", r"supermercat",
                  r"alimentari", r"benzinai", r"distributor", r"bancomat", r"\batm\b",
                  r"ospedal", r"pronto soccorso", r"parchegg", r"colonnin", r"ricaric",
                  r"panetteri", r"forno", r"pasticceri", r"gelateri", r"\bbar\b", r"caff[eè]\b",
                  r"dove (?:posso|si pu[oò]) (?:mangiare|comprare|bere|fare)", r"aperto adesso",
                  r"aperta adesso", r"aperti adesso", r"aperte adesso", r"tabacc", r"edicol"),
    "location": _rx(r"dove sono", r"dove sei", r"dov'[eè]", r"dove si trova", r"dove (?:era|eri|ero|stava)",
                     r"posizione", r"dove (?:sta|stai)"),
    # P9 ops: stato del server in sola lettura (solo il proprietario lo vede)
    "ops": _rx(r"server", r"container", r"docker", r"\bgpu", r"vram", r"\bdisch?[io]\b",
               r"backup", r"restic", r"healthcheck", r"\bcheck\b", r"\blog\b", r"\blogs\b",
               r"llama-?swap", r"litellm", r"unraid", r"\bram\b", r"\bcpu", r"carico del",
               r"porte in ascolto", r"crontab", r"\bcron\b", r"compose", r"\bmodelli caricat",
               # azioni con approvazione (azione_server)
               r"riavvia", r"\brestart", r"carica(?:re)? il modello", r"scarica(?:re)? il modello"),
    # I nomi delle persone di casa non stanno qui: vengono dal registro
    # (person_rx() sotto), cosi' il sorgente non porta i nomi di nessuno.
    "brain": _rx(r"\bmi[oae]?\b", r"\bmie[i]?\b", r"\bho\b", r"\bsono\b", r"\bnostr",
                 r"famiglia", r"quando", r"dove", r"chi ", r"ricordi",
                 r"documento", r"contratto", r"fattura", r"passaporto", r"scade", r"mutuo"),
}
DEEP = _rx(r"pensaci bene", r"pensaci", r"pensa bene", r"ragiona", r"rifletti", r"ragionaci",
           r"con calma", r"analizza a fondo")
# Explicit «think» commands, at the very start of a message (in a group an
# @mention may come first). Plain «pensa» is NOT a trigger: too common.
THINK_CMD = re.compile(r"^(\s*(?:@\S+\s+)?)/(?:pensa|rifletti|ragiona|think)(?!\w)[\s:,.]*", re.I)


def think_command(text: str) -> Tuple[str, bool]:
    """``/pensa che tempo fa`` -> (``che tempo fa``, True): the command picks
    the reasoning model and never reaches it. A bare command stays as the
    text (an empty turn would be refused)."""
    m = THINK_CMD.match(text or "")
    if not m:
        return text, False
    rest = (m.group(1) + text[m.end():]).strip()
    return (rest or text), True


@dataclass
class Route:
    server_tools: List[str]
    device_tools: List[str]
    groups: List[str] = field(default_factory=list)
    brain_intent: bool = False
    deep: bool = False
    # Strumenti di SOLA LETTURA da eseguire subito, prima del modello, con il
    # risultato iniettato nel turno: per le domande prevedibili ("quali luci
    # sono accese") si risparmia un intero giro strumento+LLM (~1 s).
    prefetch: List[Tuple[str, Dict[str, Any]]] = field(default_factory=list)
    # SPEC §180.5: tool packs to preload (used only when tool packs are on)
    packs: List[str] = field(default_factory=list)


WRITE_VERBS = _rx(r"accendi", r"spegni", r"alza", r"abbassa", r"imposta", r"regola", r"metti",
                  r"aggiungi", r"crea", r"fissa", r"segna", r"ricordami", r"segnati", r"chiudi",
                  r"completa", r"cancella", r"sposta")
_CITY = re.compile(r"\b(?:a|ad|in|per|su)\s+([A-ZÀ-Ý][\w'À-ÿ-]+(?:\s+[A-ZÀ-Ý][\w'À-ÿ-]+)?)")
_LIGHT = _rx(r"luc[ei]", r"lampad")
# a device to switch (not «casa» alone: «aggiungi alla lista casa» is no device)
_DEVICE = _rx(r"luc[ei]", r"lampad", r"pres[ae]\b", r"interruttor", r"riscaldament", r"termosifon",
              r"termostat", r"clima", r"tv\b", r"televisor", r"tapparell", r"aspirapolver",
              r"robot", r"ventilator", r"stufa", r"condizionator")
_ALL = _rx(r"tutt[ei]")
DAY_PLAN = _rx(r"(?:cosa|che) (?:ho|devo|c'[eè]) (?:ancora )?da fare", r"(?:cosa|che) devo fare",
               r"com'[eè] (?:la mia )?giornata", r"cosa ho oggi", r"programma di oggi",
               r"la mia giornata")
_ON = _rx(r"acces[aeio]", r"accese", r"spent[aeio]", r"spente", r"stato", r"quali", r"c'[eè]")
# SPEC §187: «l'allarme è inserito?» reads the alarm panel straight away (read-only)
_ALARM = _rx(r"allarm[ei](?! alle)", r"antifurt")
_ALARM_Q = _rx(r"inserit", r"disinserit", r"attiv", r"armat", r"scattat", r"stato", r"acces", r"spent")


def _prefetch(t: str, groups: List[str], now: Optional[date] = None) -> List[Tuple[str, Dict[str, Any]]]:
    out: List[Tuple[str, Dict[str, Any]]] = []
    writes = bool(WRITE_VERBS.search(t))
    if not writes and DAY_PLAN.search(t):
        # SPEC §167: «cosa ho da fare?» = the day overview AND the open tasks
        # (the overview lists only the due ones): with either one alone the
        # model always fetched the other, one more round
        return [("agenda_brief", {}), ("task_list", {})]
    if "tasks" in groups and not writes:
        out.append(("task_list", {}))
    if "home" in groups and _ALARM.search(t) and _ALARM_Q.search(t):
        out.append(("home_state", {"domain": "alarm_control_panel"}))
    elif "home" in groups and not writes and _ON.search(t) and HOME_DEVICE.search(t):
        args: Dict[str, Any] = {"only_on": bool(re.search(r"acces|spent", t, re.I))}
        if _LIGHT.search(t):
            args["domain"] = "light"
        out.append(("home_state", args))
    elif "home" in groups and writes and _DEVICE.search(t):
        # SPEC §167: home_control needs an entity_id, so «accendi la luce del
        # soggiorno» cost a whole home_state round first. The matching devices
        # are read now (read-only), and the model can switch them at step 1.
        out.append(("home_state", {"domain": "light"} if _LIGHT.search(t) and _ALL.search(t)
                    else {"query": t.strip()[:200]}))
    if "calendar" in groups and not writes:
        d0 = now or date.today()
        tl = t.lower()
        if "dopodomani" in tl:
            a, b = d0 + timedelta(days=2), d0 + timedelta(days=3)
        elif "domani" in tl:
            a, b = d0 + timedelta(days=1), d0 + timedelta(days=2)
        elif "settimana" in tl:
            a, b = d0, d0 + timedelta(days=7)
        elif "mese" in tl:
            a, b = d0, d0 + timedelta(days=31)
        else:
            a, b = d0, d0 + timedelta(days=2)
        out.append(("calendar_list", {"start": a.isoformat(), "end": b.isoformat()}))
    if "weather" in groups:
        m = _CITY.search(t)
        out.append(("weather", {"location": m.group(1)} if m else {}))
    return out


_PERSON_RX: Dict[str, Any] = {"key": None, "rx": None}


def person_names() -> List[str]:
    """Nomi delle persone di casa: `BRAIN_HOUSEHOLD_NAMES` (CSV) + gli utenti
    umani del registro (user_id e primo nome del display_name), dalla cache di
    brain.registry() — nessun I/O qui."""
    import os
    names = {n.strip().lower() for n in (os.getenv("BRAIN_HOUSEHOLD_NAMES") or "").split(",")
             if n.strip()}
    try:
        from . import brain
        users = brain._REG.get("users") or {}
    except Exception:  # noqa: BLE001
        users = {}
    for uid, u in users.items():
        if (u or {}).get("kind", "human") != "human":
            continue
        names.add(str(uid).strip().lower())
        first = str((u or {}).get("display_name") or "").strip().split(" ")[0].lower()
        if first:
            names.add(first)
    return sorted(n for n in names if len(n) >= 3)


def person_rx() -> Optional[re.Pattern]:
    names = tuple(person_names())
    if _PERSON_RX["key"] != names:
        _PERSON_RX["key"] = names
        _PERSON_RX["rx"] = _rx(*(re.escape(n) for n in names)) if names else None
    return _PERSON_RX["rx"]


def route(text: str, device_tools: Sequence[str] = (),
          today: Optional[date] = None) -> Route:
    t = text or ""
    groups = [g for g, rx in RULES.items() if rx.search(t)]
    if "brain" not in groups:
        prx = person_rx()
        if prx is not None and prx.search(t):
            groups.append("brain")      # "brain" e' l'ultima regola: l'ordine resta
    # SPEC §40: phone tools only server tools use (current_location) never
    # reach the model.
    from .here import SERVER_ONLY_DEVICE_TOOLS, DEVICE_TOOL
    phone_here = DEVICE_TOOL in device_tools
    brain_intent = "brain" in groups or "contacts" in groups
    server = [n for n in CANONICAL if n in REGISTRY]
    # Tutti gli strumenti annunciati dal telefono, nell'ordine dell'app:
    # l'elenco e' stabile per dispositivo, quindi il prefisso del prompt
    # (strumenti + sistema) resta identico fra i turni e resta in cache.
    dev = [n for n in device_tools if n not in SERVER_ONLY_DEVICE_TOOLS]
    pre = _prefetch(t, groups, today)
    if phone_here:
        # «che tempo fa?» without a city: the model calls weather, which asks
        # the phone where the person is; a prefetch would answer for home.
        pre = [(n, a) for n, a in pre if not (n == "weather" and not a)]
    return Route(server_tools=server, device_tools=dev, groups=groups,
                 brain_intent=brain_intent,
                 deep=bool(DEEP.search(t)) or think_command(t)[1],
                 prefetch=pre, packs=preload(t, groups))
