# SPDX-License-Identifier: AGPL-3.0-only
"""Fast turn router (SPEC 1.4): rules + keywords.

The tools offered are ALWAYS all those of `CANONICAL` that are registered, plus
all those announced by the phone, in a stable order: the prompt prefix
(tools + system) stays identical between turns and stays cached. The old
keyword selection (`ROUTER_MODE=dynamic`, groups -> tools, cap
of 12) was removed on 2026-10-13: in production only `full` ran.

The rules are still used for: turn groups (`groups`), prefetch of predictable
read-only tools, brain "intent" (personal question -> prefetch
of memories) and escalation to the reasoning model (`deep`).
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
                      r"allarm[ei](?! alle)", r"antifurt",
                      # English / French (N2)
                      r"lights?\b", r"lamps?\b", r"heating", r"heater", r"thermostat", r"blinds?\b", r"shutters?\b",
                      r"humidity", r"sensors?\b", r"lumi[eè]res?", r"lampes?\b", r"chauffage", r"volets?\b",
                      r"humidit[eé]", r"capteurs?\b", r"alarme")
# «temperatura» alone is weather; with «casa» (the home group) it is the sensor
HOME_DEVICE = _rx(*_HOME_DEVICE_WORDS, r"temperatur")

RULES: Dict[str, re.Pattern] = {
    "tasks": _rx(r"task", r"(?:anything|something|what(?:'s| is)?|bills?|tasks?) due\b", r"due (?:today|tomorrow|tonight|this|next|by|on)\b", r"deadlines?\b", r"[eé]ch[eé]ances?\b", r"cose? da fare", r"to-?do", r"compit", r"attivit[aà] apert",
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
    # Share with ERI: archive an attached file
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
    # P9 ops: read-only server status (only the owner sees it)
    "ops": _rx(r"server", r"container", r"docker", r"\bgpu", r"vram", r"\bdisch?[io]\b",
               r"backup", r"restic", r"healthcheck", r"\bcheck\b", r"\blog\b", r"\blogs\b",
               r"llama-?swap", r"litellm", r"unraid", r"\bram\b", r"\bcpu", r"carico del",
               r"porte in ascolto", r"crontab", r"\bcron\b", r"compose", r"\bmodelli caricat",
               # actions with approval (azione_server)
               r"riavvia", r"\brestart", r"carica(?:re)? il modello", r"scarica(?:re)? il modello"),
    # The names of the people in the household are not here: they come from the registry
    # (person_rx() below), so the source carries nobody's names.
    "brain": _rx(r"\bmi[oae]?\b", r"\bmie[i]?\b", r"\bho\b", r"\bsono\b", r"\bnostr",
                 r"famiglia", r"quando", r"dove", r"chi ", r"ricordi",
                 r"documento", r"contratto", r"fattura", r"passaporto", r"scade", r"mutuo"),
}
# N2: the rules above are Italian, but the product is «English by default» and runs in French too. The words of the
# other two languages, per group, appended to the same patterns (same word-start rule, same priority). A miss costs a
# prefetch / a pack preload / a round trip; a false hit costs one extra read-only prefetch, so the lists stay to words
# that are rarely used otherwise.
_I18N = {
    "tasks": (r"to-?do list", r"my tasks?\b", r"open tasks?", r"things to do", r"remind me to", r"t[aâ]ches?\b",
              r"[àa] faire\b", r"rappelle-?moi de", r"liste de courses"),
    "calendar": (r"calendar", r"schedule\b", r"appointments?", r"meetings?", r"am i free", r"what do i have",
                 r"what's on", r"agenda", r"calendrier", r"rendez-?vous", r"r[eé]union", r"[eé]v[eè]nement",  # i18n:allow French trigger words (a regex, not a text a person reads)
                 r"suis-?je libre", r"qu'est-ce que j'ai", r"birthdays?\b", r"anniversaire"),
    "contacts": (r"who is\b", r"who's\b", r"phone number of", r"email of", r"address of", r"contacts?\b",
                 r"address book", r"qui est\b", r"num[eé]ro de", r"t[eé]l[eé]phone de", r"adresse de", r"carnet d'adresses"),
    "home": (r"lights?\b", r"lamps?\b", r"turn (?:on|off)", r"switch (?:on|off)", r"heating", r"heater", r"thermostat",
             r"blinds?\b", r"shutters?\b", r"humidity", r"burglar", r"lumi[eè]res?", r"lampes?\b", r"allum", r"[eé]teins",
             r"chauffage", r"volets?\b", r"humidit[eé]", r"alarme"),
    "camera": (r"security cameras?", r"webcam", r"doorbell", r"sonnette", r"cam[eé]ras? de surveillance"),
    "weather": (r"weather", r"forecast", r"rain", r"snow", r"umbrella", r"how (?:hot|cold)", r"m[eé]t[eé]o", r"quel temps",
                r"pluie", r"neige", r"parapluie", r"pr[eé]visions", r"il fait (?:chaud|froid)"),
    "web": (r"search (?:for|the web)", r"look up", r"google", r"latest", r"price of", r"who won",
            r"opening hours", r"what is a\b", r"recherche", r"cherche", r"derni[eè]res? ",
            r"prix de", r"combien co[uû]te", r"qui a gagn[eé]", r"horaires", r"qu'est-ce que c'est", r"actualit[eé]s"),
    "research": (r"deep research", r"research report", r"in-depth (?:analysis|research)", r"recherche approfondie",
                 r"analyse approfondie"),
    "remember": (r"remember (?:that|this)", r"don't forget", r"note (?:that|down)", r"save (?:this|that)", r"keep in mind",
                 r"souviens-?toi", r"rappelle-?toi", r"n'oublie pas", r"retiens (?:que|ça)", r"note que"),
    "journal": (r"diary", r"journal\b", r"my day\b", r"today i\b", r"journal intime", r"aujourd'hui j'ai"),
    "background": (r"let me know when", r"notify me", r"in the background", r"when you(?:'re| are) done",
                   r"pr[eé]viens-?moi", r"en arri[eè]re-plan", r"quand tu as fini"),
    "mail": (r"inbox", r"unread", r"courriels?\b", r"bo[iî]te (?:mail|de r[eé]ception)", r"messagerie"),
    "files": (r"paperless", r"next\s*cloud", r"folder", r"archive (?:it|this)", r"upload", r"archiv(?:e|er) (?:ce|cela)",
              r"t[eé]l[eé]verse"),
    "places": (r"near me\b", r"nearby\b", r"closest", r"nearest", r"restaurants?\b", r"pharmacy", r"supermarket", r"gas station",
               r"atm\b", r"hospital", r"parking\b", r"open now", r"pr[eè]s de moi", r"[aà] proximit[eé]", r"le plus proche",  # i18n:allow French trigger words (a regex, not a text a person reads)
               r"pharmacie", r"supermarch[eé]", r"station-?service", r"h[oô]pital", r"ouvert maintenant"),
    "location": (r"where am i", r"where are you", r"my location", r"o[uù] suis-?je", r"o[uù] es-?tu", r"ma position"),
    "ops": (r"server", r"containers?\b", r"disk space", r"serveur", r"espace disque"),
    "brain": (r"\bdo i\b", r"\bam i\b", r"\bdid i\b", r"\bhave i\b", r"\bai-je\b", r"\bsuis-je\b", r"\bmy\b", r"\bmine\b", r"\bour\b", r"\bwhen\b", r"\bwhere\b", r"\bwho\b", r"\bremember\b", r"documents?\b",
              r"contracts?\b", r"invoices?\b", r"passport", r"expires?\b", r"mortgage", r"family\b", r"\bmon\b",
              r"\bmes\b", r"\bnotre\b", r"\bquand\b", r"contrat\b", r"facture",
              r"passeport", r"expire", r"hypoth[eè]que", r"famille"),
}


def _ext(rx: re.Pattern, *more: str) -> re.Pattern:
    """`rx` (built by `_rx`: «lookbehind(?:a|b)») with more alternatives of the same shape."""
    return re.compile(rx.pattern[:-1] + "|" + "|".join(more) + ")", rx.flags)


for _g, _words in _I18N.items():
    RULES[_g] = _ext(RULES[_g], *_words)

DEEP = _rx(r"pensaci bene", r"pensaci", r"pensa bene", r"ragiona", r"rifletti", r"ragionaci",
           r"con calma", r"analizza a fondo")
# Explicit «think» commands, at the very start of a message (in a group an
# @mention may come first). Plain «pensa» is NOT a trigger: too common.
THINK_CMD = re.compile(r"^(\s*(?:@\S+\s+)?)/(?:pensa|rifletti|ragiona|think|r[eé]fl[eé]chis|raisonne)(?!\w)[\s:,.]*", re.I)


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
    # READ-ONLY tools to run right away, before the model, with the
    # result injected into the turn: for predictable questions ("which lights
    # are on") a whole tool+LLM round is saved (~1 s).
    prefetch: List[Tuple[str, Dict[str, Any]]] = field(default_factory=list)
    # SPEC §180.5: tool packs to preload (used only when tool packs are on)
    packs: List[str] = field(default_factory=list)


WRITE_VERBS = _rx(r"accendi", r"spegni", r"alza", r"abbassa", r"imposta", r"regola", r"metti",
                  r"aggiungi", r"crea", r"fissa", r"segna", r"ricordami", r"segnati", r"chiudi",
                  r"completa", r"cancella", r"sposta",
                  # English / French (N2)
                  r"turn (?:on|off)", r"switch (?:on|off)", r"add\b", r"create\b", r"remind me", r"delete\b",
                  r"allume", r"[eé]teins", r"ajoute", r"cr[eé]e\b", r"rappelle-?moi", r"supprime")
_CITY = re.compile(r"\b(?:a|ad|in|per|su|at|for|of|to|[àa]|pour|dans|sur)\s+([A-ZÀ-Ý][\w'À-ÿ-]+(?:\s+[A-ZÀ-Ý][\w'À-ÿ-]+)?)")
_LIGHT = _rx(r"luc[ei]", r"lampad")
# a device to switch (not «casa» alone: «aggiungi alla lista casa» is no device)
_DEVICE = _rx(r"luc[ei]", r"lampad", r"pres[ae]\b", r"interruttor", r"riscaldament", r"termosifon",
              r"termostat", r"clima", r"tv\b", r"televisor", r"tapparell", r"aspirapolver",
              r"robot", r"ventilator", r"stufa", r"condizionator",
              # English / French (N2)
              r"lights?\b", r"lamps?\b", r"sockets?\b", r"heating", r"thermostat", r"blinds?\b", r"shutters?\b",
              r"vacuum", r"fan\b", r"lumi[eè]res?", r"lampes?\b", r"prise\b", r"chauffage", r"volets?\b", r"ventilateur")
_ALL = _rx(r"tutt[ei]", r"all\b", r"every", r"tout(?:es?)?\b")
DAY_PLAN = _rx(r"(?:cosa|che) (?:ho|devo|c'[eè]) (?:ancora )?da fare", r"(?:cosa|che) devo fare",
               r"com'[eè] (?:la mia )?giornata", r"cosa ho oggi", r"programma di oggi",
               r"la mia giornata",
               # English / French (N2)
               r"what do i have (?:to do|today|on today)", r"what's on my (?:plate|list|day)", r"what should i do",
               r"my (?:day|agenda)\b", r"what's my day", r"qu'est-ce que j'ai (?:[aà] faire|aujourd'hui)", r"ma journ[eé]e",
               r"que dois-je faire")
_ON = _rx(r"acces[aeio]", r"accese", r"spent[aeio]", r"spente", r"stato", r"quali", r"c'[eè]",
          # English / French (N2)
          r"which", r"status", r"state\b", r"are .{1,30} (?:on|off)", r"is .{1,30} (?:on|off)", r"quell?es?\b", r"[eé]tat",
          r"allum[eé]", r"[eé]teint")
# SPEC §187: «is the alarm armed?» reads the alarm panel straight away (read-only)
_ALARM = _rx(r"allarm[ei](?! alle)", r"antifurt", r"alarm\b", r"burglar", r"alarme")
_ALARM_Q = _rx(r"inserit", r"disinserit", r"attiv", r"armat", r"scattat", r"stato", r"acces", r"spent",
               r"armed", r"disarmed", r"active", r"triggered", r"status", r"arm[eé]e?", r"d[eé]sarm[eé]e?", r"d[eé]clench[eé]e?")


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
        args: Dict[str, Any] = {"only_on": bool(re.search(r"acces|spent|\bare on\b|\bis on\b|\bturned on\b|allum[eé]", t, re.I))}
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
        if re.search(r"dopodomani|day after tomorrow|apr[eè]s-?demain", tl):
            a, b = d0 + timedelta(days=2), d0 + timedelta(days=3)
        elif re.search(r"domani|tomorrow|demain", tl):
            a, b = d0 + timedelta(days=1), d0 + timedelta(days=2)
        elif re.search(r"settimana|\bweek\b|semaine", tl):
            a, b = d0, d0 + timedelta(days=7)
        elif re.search(r"\bmese\b|\bmonth\b|\bmois\b", tl):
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
    """Names of the household's people: `BRAIN_HOUSEHOLD_NAMES` (CSV) + the human
    users of the registry (user_id and first name of display_name), from the cache of
    brain.registry() — no I/O here."""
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
    # All the tools announced by the phone, in the app's order:
    # the list is stable per device, so the prompt prefix
    # (tools + system) stays identical between turns and stays cached.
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
