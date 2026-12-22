# SPDX-License-Identifier: MPL-2.0
"""A generic user-defined quote source: a JSON or CSV endpoint (or a local file) the person describes with a small mapping.

The person writes a JSON file named by ``FINANCE_PRICE_CUSTOM_CONFIG_FILE``::

    {"sources": [{
      "name": "mybroker",                               # [a-z0-9_]{1,20}; the provider id is "custom_mybroker"
      "url": "https://quotes.example.org/{symbol}.csv?from={from}&to={to}",   # only {symbol} {from} {to}; https; literal host
      "format": "csv",                                  # "csv" or "json"
      "date_col": "Date", "close_col": "Close",         # csv: header names or column numbers; "delimiter": ";"
      "date_format": "%Y-%m-%d",                        # strptime; default ISO
      "decimal": ",", "thousands": ".",                 # defaults "." and ""
      "currency": "EUR", "kind": "provider",            # "provider" (an endpoint) or "derived"; files may also be "manual"
      "kinds": ["equity", "etf"],                       # what it may serve (default equity, etf, fund, bond)
      "header": {"name": "X-Api-Key", "key_file": "/run/secrets/finance/mybroker_key"}   # optional
    }]}

JSON sources use ``"rows_path": "data.prices", "date_field": "d", "close_field": "c"`` (a list of objects) or
``"dates_path"`` and ``"closes_path"`` (two parallel arrays). A path is dot-separated keys and list indexes, at most 8 deep.

Rules (the defence in depth the SPEC asks for):

* **nothing is reachable by default**: the host of every URL must be listed in ``FINANCE_PRICE_CUSTOM_ALLOWED_HOSTS``
  (comma separated) by the installer, and is added to the market allow-list only then; a mapping whose host is not listed is
  rejected at load;
* the mapping is validated (:func:`parse_mapping`): unknown keys, bad placeholders, a non-https URL, an IP-literal or a
  host with credentials, a bad date format or currency are refused with a message that never echoes a secret;
* the response is size-capped (1 MiB, streamed), parsed with a nesting guard, at most 20,000 rows, every number must be a
  plain finite positive decimal (no exponent, no ``NaN``), every date a real date; anything else is a malformed answer;
* the same registry breaker, daily cap (default 50 a day) and market cache apply; the source is asked only for the
  instruments the installer assigns to it (``explicit_only``);
* the optional header value comes from a key file, never from the mapping, and is passed as a secret header.

Local files (CSV quote import) are the same mapping read from a file: :func:`parse_quotes` is the pure parser (preview
and commit are the store's job, slice P3) and :func:`read_quote_file` reads a bounded file.
"""
from __future__ import annotations

import csv
import io
import json
import logging
import os
import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import quote as urlquote, urlsplit

from .. import core
from ..registry import (BOND, EQUITY, ETF, FUND, TTL_CLOSE, Capabilities, FailoverPenalty, Listing, NextProvider,
                        PriceBatch, PricePoint, QuoteProvider, Terminal, loads_decimal)

log = logging.getLogger("finance-agent.market.custom")

CONFIG_ENV = "FINANCE_PRICE_CUSTOM_CONFIG_FILE"
HOSTS_ENV = "FINANCE_PRICE_CUSTOM_ALLOWED_HOSTS"
MAX_BYTES = 1_048_576
MAX_ROWS = 20_000
MAX_DEPTH = 8
NAME_RE = re.compile(r"^[a-z0-9_]{1,20}$")
HEADER_RE = re.compile(r"^[A-Za-z0-9-]{1,40}$")
NUM_RE = re.compile(r"^[0-9]{1,15}(\.[0-9]{1,12})?$")
HOST_RE = re.compile(r"^[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?$")
KNOWN_KEYS = {"name", "url", "file", "format", "date_col", "close_col", "delimiter", "has_header", "rows_path",
              "date_field", "close_field", "dates_path", "closes_path", "date_format", "decimal", "thousands",
              "currency", "kind", "kinds", "header", "adjusted"}
ALLOWED_KINDS = {"provider", "derived", "manual"}
SERVE_KINDS = {"equity", "etf", "fund", "bond", "crypto", "fx", "metal", "rate"}


class MappingError(ValueError):
    pass


@dataclass(frozen=True)
class SourceMapping:
    name: str
    url: str = ""
    fmt: str = "csv"
    date_col: Any = "Date"
    close_col: Any = "Close"
    delimiter: str = ","
    has_header: bool = True
    rows_path: Tuple[Any, ...] = ()
    date_field: str = "date"
    close_field: str = "close"
    dates_path: Tuple[Any, ...] = ()
    closes_path: Tuple[Any, ...] = ()
    date_format: str = "%Y-%m-%d"
    decimal: str = "."
    thousands: str = ""
    currency: str = ""
    kind: str = "provider"
    kinds: Tuple[str, ...] = ("equity", "etf", "fund", "bond")
    header_name: str = ""
    header_key_file: str = ""
    adjusted: bool = False

    @property
    def host(self) -> str:
        return urlsplit(self.url).hostname or "" if self.url else ""


def _path(v: Any, field: str) -> Tuple[Any, ...]:
    if v in (None, ""):
        return ()
    if not isinstance(v, str):
        raise MappingError(f"{field}: a dot-separated path is expected")
    parts = v.split(".")
    if len(parts) > MAX_DEPTH:
        raise MappingError(f"{field}: path deeper than {MAX_DEPTH}")
    out: List[Any] = []
    for p in parts:
        if not p or len(p) > 40:
            raise MappingError(f"{field}: empty or too long path step")
        out.append(int(p) if p.isdigit() else p)
    return tuple(out)


def parse_mapping(d: Any, allowed_hosts: Sequence[str] = (), *, need_url: bool = True) -> SourceMapping:
    """Validate one source. Raises MappingError. `allowed_hosts` is the installer's explicit list."""
    if not isinstance(d, dict):
        raise MappingError("a source must be an object")
    unknown = set(d) - KNOWN_KEYS
    if unknown:
        raise MappingError("unknown keys: " + ", ".join(sorted(map(str, unknown))[:5]))
    name = str(d.get("name") or "")
    if not NAME_RE.match(name):
        raise MappingError("name must match [a-z0-9_]{1,20}")
    fmt = str(d.get("format") or "csv").lower()
    if fmt not in ("csv", "json"):
        raise MappingError("format must be csv or json")
    ccy = str(d.get("currency") or "").upper()
    if not re.fullmatch(r"[A-Z]{3}", ccy):
        raise MappingError("currency must be a three-letter code")
    kind = str(d.get("kind") or "provider")
    if kind not in ALLOWED_KINDS:
        raise MappingError("kind must be provider, derived or manual")
    kinds = d.get("kinds", ["equity", "etf", "fund", "bond"])
    if not isinstance(kinds, list) or not kinds or not all(isinstance(k, str) and k in SERVE_KINDS for k in kinds):
        raise MappingError("kinds must be a list of known instrument kinds")
    dfmt = str(d.get("date_format") or "%Y-%m-%d")
    try:
        probe = datetime(2024, 3, 5).strftime(dfmt)
        if datetime.strptime(probe, dfmt).date() != date(2024, 3, 5) or len(dfmt) > 30:
            raise ValueError
    except ValueError:
        raise MappingError("date_format is not a usable strptime format") from None
    dec, thou = str(d.get("decimal") or "."), str(d.get("thousands") or "")
    if dec not in (".", ",") or thou not in ("", ".", ",", " ", "'") or thou == dec:
        raise MappingError("decimal must be . or , and thousands a different separator")
    delim = str(d.get("delimiter") or ",")
    if len(delim) != 1 or delim in "\r\n\"":
        raise MappingError("delimiter must be one character")
    url = str(d.get("url") or "")
    if need_url:
        if not url:
            raise MappingError("url is required")
        _check_url(url, allowed_hosts)
    hdr = d.get("header") or {}
    hname = hkey = ""
    if hdr:
        if not isinstance(hdr, dict) or set(hdr) - {"name", "key_file"}:
            raise MappingError("header takes name and key_file only")
        hname, hkey = str(hdr.get("name") or ""), str(hdr.get("key_file") or "")
        if not HEADER_RE.match(hname) or hname.lower() in ("host", "content-length", "user-agent"):
            raise MappingError("header name not allowed")
        if not os.path.isabs(hkey):
            raise MappingError("header key_file must be an absolute path")
    m = SourceMapping(name=name, url=url, fmt=fmt, date_col=d.get("date_col", "Date"), close_col=d.get("close_col", "Close"),
                 delimiter=delim, has_header=bool(d.get("has_header", True)), rows_path=_path(d.get("rows_path"), "rows_path"),
                 date_field=str(d.get("date_field") or "date"), close_field=str(d.get("close_field") or "close"),
                 dates_path=_path(d.get("dates_path"), "dates_path"), closes_path=_path(d.get("closes_path"), "closes_path"),
                 date_format=dfmt, decimal=dec, thousands=thou, currency=ccy, kind=kind, kinds=tuple(kinds),
                 header_name=hname, header_key_file=hkey, adjusted=bool(d.get("adjusted", False)))
    return m


def _check_url(url: str, allowed_hosts: Sequence[str]) -> None:
    if len(url) > 500:
        raise MappingError("url too long")
    bad = re.findall(r"\{([^}]*)\}", url)
    if any(b not in ("symbol", "from", "to") for b in bad):
        raise MappingError("only {symbol}, {from} and {to} are allowed in the url")
    probe = url.replace("{symbol}", "X").replace("{from}", "2024-01-01").replace("{to}", "2024-01-31")
    sp = urlsplit(probe)
    if sp.scheme != "https":
        raise MappingError("url must be https")
    if sp.username or sp.password:
        raise MappingError("credentials in the url are not allowed")
    try:
        if sp.port is not None:
            raise MappingError("a port in the url is not allowed")
    except ValueError:
        raise MappingError("invalid port") from None
    host = (sp.hostname or "").lower()
    if not host or "{" in (urlsplit(url).netloc) or not HOST_RE.match(host) or re.fullmatch(r"[0-9.]+", host) or ":" in host:
        raise MappingError("the host must be a literal name (no placeholder, no IP address)")
    if host not in {h.strip().lower() for h in allowed_hosts if h.strip()}:
        raise MappingError("the host is not in the installer's allow-list (" + HOSTS_ENV + ")")


# ── parsing ───────────────────────────────────────────────────────────────────

def _num(raw: Any, m: SourceMapping) -> Optional[Decimal]:
    if isinstance(raw, Decimal):
        d = raw
    elif isinstance(raw, int) and not isinstance(raw, bool):
        d = Decimal(raw)
    elif isinstance(raw, str):
        s = raw.strip()
        if m.thousands:
            s = s.replace(m.thousands, "")
        if m.decimal == ",":
            s = s.replace(",", ".")
        if not NUM_RE.match(s):
            return None
        d = Decimal(s)
    else:
        return None
    try:
        return d if d.is_finite() and 0 < d < Decimal("1e12") else None
    except InvalidOperation:
        return None


def _day(raw: Any, m: SourceMapping) -> Optional[date]:
    if not isinstance(raw, str) or len(raw) > 40:
        return None
    try:
        return datetime.strptime(raw.strip(), m.date_format).date()
    except ValueError:
        return None


def _walk(doc: Any, path: Tuple[Any, ...]) -> Any:
    cur = doc
    for step in path:
        if isinstance(step, int):
            if not isinstance(cur, list) or step >= len(cur):
                raise ValueError("path")
            cur = cur[step]
        else:
            if not isinstance(cur, dict) or step not in cur:
                raise ValueError("path")
            cur = cur[step]
    return cur


def parse_quotes(text: str, m: SourceMapping, listing_key: str, *, kind: Optional[str] = None) -> List[PricePoint]:
    try:
        return _parse_quotes(text, m, listing_key, kind)
    except csv.Error:
        raise ValueError("malformed csv") from None


def _parse_quotes(text: str, m: SourceMapping, listing_key: str, kind: Optional[str]) -> List[PricePoint]:
    """Pure parser for a JSON or CSV answer or file. Raises ValueError on a malformed document (the caller maps it
    to a malformed-answer failure). Rows that do not parse are skipped; a document with rows but none valid is malformed."""
    if len(text.encode("utf-8", "ignore")) > MAX_BYTES:
        raise ValueError("too large")
    pairs: List[Tuple[Any, Any]] = []
    if m.fmt == "json":
        doc = loads_decimal(text)
        if m.dates_path and m.closes_path:
            ds, cs = _walk(doc, m.dates_path), _walk(doc, m.closes_path)
            if not isinstance(ds, list) or not isinstance(cs, list) or len(ds) != len(cs) or len(ds) > MAX_ROWS:
                raise ValueError("arrays")
            pairs = list(zip(ds, cs))
        else:
            rows = _walk(doc, m.rows_path) if m.rows_path else doc
            if not isinstance(rows, list) or len(rows) > MAX_ROWS:
                raise ValueError("rows")
            for r in rows:
                if isinstance(r, dict):
                    pairs.append((r.get(m.date_field), r.get(m.close_field)))
    else:
        rdr = csv.reader(io.StringIO(text), delimiter=m.delimiter)
        header: List[str] = []
        di: Optional[int] = m.date_col if isinstance(m.date_col, int) else None
        ci: Optional[int] = m.close_col if isinstance(m.close_col, int) else None
        for n, row in enumerate(rdr):
            if n > MAX_ROWS:
                raise ValueError("rows")
            if n == 0 and m.has_header:
                header = [h.strip().lstrip("﻿") for h in row]
                if di is None:
                    di = header.index(str(m.date_col)) if str(m.date_col) in header else None
                if ci is None:
                    ci = header.index(str(m.close_col)) if str(m.close_col) in header else None
                if di is None or ci is None:
                    raise ValueError("columns")
                continue
            if di is None or ci is None:
                raise ValueError("columns")
            if len(row) > max(di, ci):
                pairs.append((row[di], row[ci]))
    out: List[PricePoint] = []
    for dr, cr in pairs:
        day, close = _day(dr, m), _num(cr, m)
        if day and close:
            out.append(PricePoint(listing_key, day, close, m.currency, m.adjusted, "custom_" + m.name, kind or m.kind))
    if pairs and not out:
        raise ValueError("no valid row")
    out.sort(key=lambda p: p.day)
    return out


def read_quote_file(path: str, m: SourceMapping, listing_key: str, *, kind: str = "manual") -> List[PricePoint]:
    """A local CSV/JSON file with the same mapping (the quote import). Bounded read; kind `manual` or `derived`."""
    if kind not in ("manual", "derived"):
        raise MappingError("an imported file produces manual or derived rows")
    with open(path, "rb") as fh:
        raw = fh.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("too large")
    return parse_quotes(raw.decode("utf-8", "replace"), m, listing_key, kind=kind)


# ── provider ──────────────────────────────────────────────────────────────────

class CustomQuoteProvider(QuoteProvider):
    explicit_only = True
    default_priority = 70

    def __init__(self, m: SourceMapping):
        self.m = m
        self.id = "custom_" + m.name
        self.label = f"Custom source {m.name}"
        self.hosts = (m.host,) if m.host else ()
        self.http_name = "custom"
        self.capabilities = Capabilities(frozenset(m.kinds), latest=True, historical=True, needs_key=False)

    def configured(self) -> bool:
        return True

    def _secret(self) -> Dict[str, str]:
        if not self.m.header_name:
            return {}
        try:
            with open(self.m.header_key_file, encoding="utf-8") as fh:
                v = fh.read().strip()
        except OSError:
            v = ""
        if not v:
            raise core.NotConfigured(self.label, "the header key file")
        return {self.m.header_name: v}

    def secret_values(self) -> Tuple[str, ...]:
        try:
            return tuple(self._secret().values())
        except core.NotConfigured:
            return ()

    async def quote_range(self, listing: Listing, start: date, end: date) -> PriceBatch:
        if not core.SYMBOL_RE.match(listing.symbol or ""):
            raise Terminal("invalid symbol")
        url = (self.m.url.replace("{symbol}", urlquote(listing.symbol, safe=""))
               .replace("{from}", start.isoformat()).replace("{to}", end.isoformat()))
        text, prov = await core.http().fetch("custom", url, ttl=TTL_CLOSE, secret_headers=self._secret(), max_bytes=MAX_BYTES)
        try:
            pts = parse_quotes(text, self.m, listing.key)
        except (ValueError, TypeError, KeyError, csv.Error):
            core.http().forget("custom", url)
            raise FailoverPenalty("custom source: malformed answer") from None
        return PriceBatch([p for p in pts if start <= p.day <= end], stale=prov.stale)

    async def quote_latest(self, listing: Listing) -> PriceBatch:
        from datetime import timedelta
        today = date.today()
        b = await self.quote_range(listing, today - timedelta(days=14), today)
        return PriceBatch(b[-1:], stale=b.stale)


def load_custom_providers(path: Optional[str] = None) -> List[QuoteProvider]:
    path = path or (os.environ.get(CONFIG_ENV) or "").strip()
    if not path:
        return []
    allowed = [h for h in (os.environ.get(HOSTS_ENV) or "").split(",") if h.strip()]
    try:
        with open(path, encoding="utf-8") as fh:
            raw = fh.read(MAX_BYTES)
        doc = json.loads(raw)
        sources = doc["sources"]
        if not isinstance(sources, list):
            raise TypeError
    except (OSError, ValueError, KeyError, TypeError):
        log.warning("cannot read %s", CONFIG_ENV)
        return []
    out: List[QuoteProvider] = []
    for s in sources[:20]:
        try:
            out.append(CustomQuoteProvider(parse_mapping(s, allowed)))
        except MappingError as e:
            log.warning("custom source rejected: %s", e)
    return out
