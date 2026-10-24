"""Log degli strumenti: UNA riga per ogni chiamata (server e telefono).

    TOOL turn=<id> user=<uid> tool=ask_brain source=mem0+rag args="query=chi è Bob" results=7 ms=412 ok=true

Serve a vedere al volo, quando ERI risponde male, quale fonte ha interrogato
e quanti risultati ha avuto (zero risultati = il modello ha inventato o ha
detto "non lo so" a ragione). Logger `brain_assist.tools`, livello INFO.

Gli argomenti sono riassunti, mai copiati: niente segreti, niente immagini,
niente corpi di messaggi (di un SMS si logga solo destinatario e lunghezza).
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, Optional
from urllib.parse import urlsplit

log = logging.getLogger("brain_assist.tools")

ARGS_MAX = 120
# Chiavi il cui valore non si logga MAI (nemmeno la lunghezza ha senso).
_SECRET = re.compile(r"token|secret|pass|pwd|key|auth|cookie|credential|otp|pin\b", re.I)
# Chiavi binarie/immagini: si logga solo che c'erano.
_BLOB = re.compile(r"image|photo|picture|screenshot|audio|data_url|base64|b64|bytes|file", re.I)
# Corpi di testo personali: solo la lunghezza.
_BODY = re.compile(r"^(text|message|body|content|fact|note|description|html|reply)$", re.I)
# Chi riceve un messaggio: si logga per capire a chi e' andato.
_RECIPIENT = ("contact", "to", "name", "number", "recipient", "phone")
_MSG_TOOLS = {"send_sms", "reply_notification", "send_message", "send_whatsapp", "send_email"}


def _val(k: str, v: Any) -> Optional[str]:
    if _SECRET.search(k):
        return None
    if _BLOB.search(k):
        return "<omesso>"
    if isinstance(v, (dict, list)):
        return f"<{type(v).__name__}:{len(v)}>"
    sv = str(v)
    if _BODY.match(k):
        return f"<{len(sv)} car.>"
    if k.lower() in ("url", "uri", "link") or sv.startswith(("http://", "https://")):
        u = urlsplit(sv)               # la query string puo' contenere token
        sv = f"{u.scheme}://{u.netloc}{u.path}" if u.netloc else sv
    if sv.startswith("data:") or (len(sv) > 200 and " " not in sv):
        return "<blob>"
    return sv.replace("\n", " ")


def summarize_args(tool: str, args: Optional[Dict[str, Any]]) -> str:
    a = args if isinstance(args, dict) else {}
    parts = []
    if tool in _MSG_TOOLS:
        to = next((a[k] for k in _RECIPIENT if a.get(k)), "?")
        body = a.get("text") or a.get("message") or a.get("body") or ""
        parts = [f"to={to}", f"len={len(str(body))}"]
    else:
        for k, v in a.items():
            if v is None or v == "":
                continue
            sv = _val(str(k), v)
            if sv is not None:
                parts.append(f"{k}={sv}")
    s = " ".join(parts)
    if len(s) > ARGS_MAX:
        s = s[:ARGS_MAX - 1] + "…"
    return s.replace('"', "'")


def count_results(result: Any) -> Optional[int]:
    """Numero di elementi in un risultato di strumento del telefono."""
    if isinstance(result, list):
        return len(result)
    if isinstance(result, dict):
        for k in ("count", "total"):
            if isinstance(result.get(k), int):
                return result[k]
        for k in ("results", "items", "contacts", "events", "messages", "notifications",
                  "apps", "files", "photos", "entries"):
            if isinstance(result.get(k), list):
                return len(result[k])
    return None


def _short_err(err: Any) -> str:
    s = re.sub(r"\s+", "_", str(err or "errore").strip())
    return s[:60]


def emit(turn: str, user: str, tool: str, source: str, args: Optional[Dict[str, Any]],
         results: Optional[int], ms: Any, ok: bool, err: Any = None) -> Dict[str, Any]:
    """Scrive la riga di log e restituisce la voce per `timings.tools`."""
    line = (f'TOOL turn={turn or "-"} user={user or "-"} tool={tool} source={source or "?"} '
            f'args="{summarize_args(tool, args)}" '
            f'results={"null" if results is None else results} ms={ms} '
            f'ok={"true" if ok else "false"}')
    if not ok:
        line += f" err={_short_err(err)}"
    log.info(line)
    entry: Dict[str, Any] = {"tool": tool, "name": tool, "source": source or None,
                             "results": results, "ms": ms, "ok": ok}
    if not ok:
        entry["err"] = _short_err(err)
    return entry
