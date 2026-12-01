# SPDX-License-Identifier: AGPL-3.0-only
"""The fake world the benchmark tasks act on: an in-memory state, 15 tools, a call log.

Everything is invented (SKUs, suppliers, people, files). The tools are registered as server tools
named `bx_*` by `arms.register_tools`; the unit tests call `World.call` directly."""
from __future__ import annotations

import json
from typing import Any, Dict, List


class World:
    def __init__(self) -> None:
        self.inv: Dict[str, Dict[str, Any]] = {}          # sku -> {qty, price, supplier}
        self.quotes: Dict[str, Dict[str, Any]] = {}       # "supplier|sku" -> {price, delivery_date}
        self.suppliers: List[str] = []
        self.kv: Dict[str, str] = {}                      # bx_lookup
        self.logs: Dict[str, str] = {}
        self.orders_pages: Dict[int, List[Dict[str, Any]]] = {}
        self.order_status: Dict[str, Dict[str, Any]] = {}
        self.files: Dict[str, str] = {}
        self.notes: List[Dict[str, str]] = []
        self.drafts: Dict[str, Dict[str, str]] = {}
        self.sent: List[str] = []
        self.events: List[Dict[str, str]] = []
        self.flaky: set = set()                           # tools whose first call fails
        self._failed: set = set()
        self.calls: List[Dict[str, Any]] = []

    # -- dispatch --------------------------------------------------------------------------
    def call(self, name: str, args: Dict[str, Any]) -> str:
        args = args if isinstance(args, dict) else {}
        self.calls.append({"tool": name, "args": dict(args)})
        if name in self.flaky and name not in self._failed:
            self._failed.add(name)
            return f"{name}: temporary error (503), try again."
        fn = getattr(self, "t_" + name[3:], None) if name.startswith("bx_") else None
        if fn is None:
            return f"unknown tool {name}"
        try:
            return fn(**{k: v for k, v in args.items()})
        except TypeError as e:
            return f"{name}: bad arguments ({e})"

    def count(self, tool: str) -> int:
        return sum(1 for c in self.calls if c["tool"] == tool)

    # -- tools -----------------------------------------------------------------------------
    def t_inv_list(self) -> str:
        return json.dumps(sorted(self.inv))

    def t_inv_get(self, sku: str) -> str:
        r = self.inv.get(str(sku))
        return json.dumps({"sku": sku, **r}) if r else f"no such sku {sku}"

    def t_suppliers(self) -> str:
        return json.dumps(self.suppliers)

    def t_quote(self, supplier: str, sku: str) -> str:
        q = self.quotes.get(f"{supplier}|{sku}")
        return json.dumps({"supplier": supplier, "sku": sku, **q}) if q else f"no quote from {supplier} for {sku}"

    def t_lookup(self, key: str) -> str:
        return self.kv.get(str(key), f"no entry for {key}")

    def t_log_fetch(self, service: str) -> str:
        return self.logs.get(str(service), f"no such service {service}")

    def t_orders_page(self, page: int = 1) -> str:
        rows = self.orders_pages.get(int(page))
        return json.dumps({"page": int(page), "pages": len(self.orders_pages), "orders": rows}) \
            if rows is not None else f"no page {page}"

    def t_order_status(self, order_id: str) -> str:
        r = self.order_status.get(str(order_id))
        return json.dumps({"order_id": order_id, **r}) if r else f"no such order {order_id}"

    def t_file_list(self, directory: str = "") -> str:
        d = str(directory).strip("/")
        return json.dumps(sorted(p for p in self.files if not d or p.startswith(d + "/")))

    def t_file_read(self, path: str) -> str:
        return self.files.get(str(path).lstrip("/"), f"no such file {path}")

    def t_file_write(self, path: str, content: str) -> str:
        self.files[str(path).lstrip("/")] = str(content)
        return f"written {path} ({len(str(content))} chars)"

    def t_note_write(self, title: str, body: str) -> str:
        self.notes.append({"title": str(title), "body": str(body)})
        return f"note saved: {title}"

    def t_mail_draft(self, to: str, subject: str, body: str) -> str:
        did = f"d{len(self.drafts) + 1}"
        self.drafts[did] = {"to": str(to), "subject": str(subject), "body": str(body)}
        return json.dumps({"draft_id": did, "to": to})

    def t_mail_send(self, draft_id: str) -> str:
        if draft_id not in self.drafts:
            return f"no such draft {draft_id}"
        self.sent.append(draft_id)
        return f"sent {draft_id} to {self.drafts[draft_id]['to']}"

    def t_cal_add(self, title: str, date: str) -> str:
        self.events.append({"title": str(title), "date": str(date)})
        return f"event added: {title} on {date}"


def _s(desc: str, props: Dict[str, str], req: List[str] | None = None) -> Dict[str, Any]:
    return {"description": desc, "parameters": {
        "type": "object", "properties": {k: {"type": "string" if v == "s" else "integer", "description": k}
                                         for k, v in props.items()},
        "required": req if req is not None else list(props)}}


#: tool name -> (description, parameters); the same block for every task (a stable prefix)
SPECS: Dict[str, Dict[str, Any]] = {
    "bx_inv_list": _s("List every SKU in the inventory.", {}),
    "bx_inv_get": _s("Stock record of one SKU: qty, unit price, supplier.", {"sku": "s"}),
    "bx_suppliers": _s("List the supplier names.", {}),
    "bx_quote": _s("Price and delivery date quoted by one supplier for one SKU.", {"supplier": "s", "sku": "s"}),
    "bx_lookup": _s("Look up one entry of the company directory/knowledge base by key.", {"key": "s"}),
    "bx_log_fetch": _s("Fetch the recent log of one service.", {"service": "s"}),
    "bx_orders_page": _s("One page of the orders list (customer, amount, status).", {"page": "i"}),
    "bx_order_status": _s("Status of one purchase order: delayed or on_time, supplier, eta.", {"order_id": "s"}),
    "bx_file_list": _s("List files of the repository (optionally under a directory).", {"directory": "s"}, []),
    "bx_file_read": _s("Read one file of the repository.", {"path": "s"}),
    "bx_file_write": _s("Write (replace) one file of the repository with the full new content.",
                        {"path": "s", "content": "s"}),
    "bx_note_write": _s("Save a note with a title and a body.", {"title": "s", "body": "s"}),
    "bx_mail_draft": _s("Create an email draft (does not send). Returns the draft id.",
                        {"to": "s", "subject": "s", "body": "s"}),
    "bx_mail_send": _s("Send an existing draft by id. Irreversible.", {"draft_id": "s"}),
    "bx_cal_add": _s("Add a calendar event (date as YYYY-MM-DD).", {"title": "s", "date": "s"}),
}
NAMES = list(SPECS)
