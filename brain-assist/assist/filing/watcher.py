# SPDX-License-Identifier: MPL-2.0
"""The `inbox` source (SPEC §999.3): files that landed in a folder with the role `inbox` of a space the person allowed (a scan over WebDAV,
a download, a phone share-sheet upload, a sync client drop).

`scan` lists each inbox, drops everything that is not a filing item (folders, system files, photos, files still being written), reads the
Files pipeline's own result for what is left (`doc_type`, `correspondent`, text: never re-read, never re-OCRed) and asks `proposer.propose`
for a card. More than `FILING_BURST` new files in one inbox is an IMPORT, not a flow of documents: those go to the `import_backlog` lane,
get no card, and the weekly session offers them as a group.
"""
from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..files_port import FilesError, FilesPort
from . import adapters as ADP, backlog as BL, cards as C, executor as X, model as M, proposer as PR, sources as SRC

log = logging.getLogger("brain-assist.filing")
BURST = int(os.getenv("FILING_BURST", "30") or 30)
PAGES = 10


@dataclass
class ScanResult:
    seen: int = 0
    cards: int = 0
    filed: int = 0                       # filed by the filer itself (auto/silent, live, gate passed): no card
    stayed: int = 0
    skipped: Dict[str, int] = field(default_factory=dict)
    backlog: int = 0
    errors: List[str] = field(default_factory=list)


async def _inbox_entries(port: FilesPort, space: str, inbox: str) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    after = None
    for _ in range(PAGES):
        page = await port.children(space, inbox, after)
        out += list(page.get("items") or [])
        after = page.get("next")
        if not after:
            break
    return out


async def scan(port: FilesPort, ctx: PR.Context, store: C.CardStore, *, ask: Optional[M.Ask] = None, now: Optional[float] = None,
               locale: str = "en", act: bool = True) -> ScanResult:
    t = float(now if now is not None else time.time())
    res = ScanResult()
    ex = X.Executor(port, store.log, ctx.person, now=lambda: t, inbox_of=ctx.inbox.get) if act else None
    bl = BL.Backlog(log=store.log)
    for space, inbox in sorted(ctx.inbox.items()):
        try:
            entries = await _inbox_entries(port, space, inbox)
        except FilesError as e:
            res.errors.append(f"{space}:{e.code}")
            continue
        fresh: List[Dict[str, Any]] = []
        marked = bl.marked(ctx.person, space)
        dirs: List[Dict[str, Any]] = []
        for e in entries:
            res.seen += 1
            if str(e.get("id")) in marked:
                res.skipped["backlog"] = res.skipped.get("backlog", 0) + 1       # sticky: an import's leftovers never turn into cards when the pile gets small
                continue
            why = SRC.skip_reason(str(e.get("name") or ""), mime=str(e.get("mime") or ""), is_dir=bool(e.get("is_dir")), size=int(e.get("size") or 0),
                                  locked=bool(e.get("locked_by")), hidden=bool(e.get("hidden")), doc_known=False)
            if why is None and not SRC.settled(e, t):
                why = "unsettled"
            if why == "folder" and SRC.settled(e, t) and not e.get("hidden") and not e.get("locked_by") and not str(e.get("name") or "").startswith("."):
                dirs.append(e)                                          # a dropped folder is one decision of the weekly session, never a card
            if why:
                res.skipped[why] = res.skipped.get(why, 0) + 1
                continue
            fresh.append(e)
        res.backlog += bl.mark(ctx.person, space, [{"id": d.get("id"), "name": d.get("name"), "is_dir": True} for d in dirs], t)
        if len(fresh) > BURST:
            res.backlog += bl.mark(ctx.person, space, [{"id": f.get("id"), "name": f.get("name"), "is_dir": False} for f in fresh], t)   # an import, not documents arriving
            continue
        for e in fresh:
            try:
                full = await port.item(space, str(e.get("id"))) or {}
            except FilesError as err:
                res.errors.append(f"{space}:{err.code}")
                continue
            item = SRC.item_from_files({**e, **{k: v for k, v in full.items() if k in ("hash", "mime", "size", "nobrain")}}, space, full.get("doc") or {},
                                      nobrain=full.get("nobrain") is True, source="chat_export" if ADP.is_chat_export(store, ctx.person, str(e.get("id") or "")) else "inbox")
            if SRC.skip_reason(item.name, mime=item.mime, doc_type=item.doc_type):            # the pipeline's doc_type may now say «photo»
                res.skipped["photo"] = res.skipped.get("photo", 0) + 1
                continue
            dec, card = await PR.propose(item, ctx, store, ask=ask, locale=locale, now=t, act=ex)
            if card is not None:
                res.cards += 1
            elif dec.acted:
                res.filed += 1
            else:
                res.stayed += 1
    return res
