# SPDX-License-Identifier: MPL-2.0
"""From an item to a card, and from a tap to a move (SPEC §999.4, §999.5).

`load_context` reads what a decision needs, with the filer's OWN narrowed Files session: the spaces the person allowed, each one's
validated policy (`.eri-filing.json`; a missing or invalid one means the space is not filed into: fail closed), who else is in it (as far
as the session can tell), the move log's habits, and a few file names per folder (the shape of the names already there).

`propose` = layer 1 (code) → layer 2 (the local model, only if layer 1 is not decisive) → the same decision recomputed with the model's
pick → a card, or nothing (`stay`). Nothing here moves anything: moving is `answer`, with the person's tap, or the executor's own gates
for `auto`/`silent` (which stay closed until the evaluation gate passes).
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Tuple

from ..files_port import FilesError, FilesPort
from . import cards as C, decide as D, executor as X, model as M, policy as P, sources as SRC, store as S
from .log import FilingLog

log = logging.getLogger("brain-assist.filing")
SAMPLE_CALLS = 25            # at most this many folder listings to learn the shape of file names
SAMPLE_NAMES = 12


@dataclass
class Context:
    person: str
    settings: Dict[str, Any]
    spaces: List[D.SpaceCtx] = field(default_factory=list)
    inbox: Dict[str, str] = field(default_factory=dict)           # space -> uid of its `inbox` folder
    roots: Dict[str, str] = field(default_factory=dict)           # space -> uid of its root folder (for the weekly audit's walk)
    habits: List[D.Habit] = field(default_factory=list)
    samples: Dict[str, List[str]] = field(default_factory=dict)   # folder uid -> a few file names
    used: FrozenSet[str] = frozenset()
    shadow: FrozenSet[str] = frozenset()                          # spaces still in their first two weeks (or whose gate has not passed)
    skipped: List[str] = field(default_factory=list)              # spaces allowed by the person but not filed into, and the reason code

    def folder(self, space: str, uid: str) -> Optional[D.Folder]:
        for sp in self.spaces:
            if sp.name == space:
                return next((f for f in D.folders_of(sp) if f.uid and f.uid.lower() == uid.lower() and f.role not in ("archive", "per_key_template")), None)
        return None


def shared_with(person: str, space: Mapping[str, Any], policy: Mapping[str, Any]) -> Tuple[str, ...]:
    """The OTHER people who see this space, as far as the filer's session can tell (the member list itself is the owner's to read). Any sign
    of other people counts: the space belongs to another scope, folders of it are shared out, or its policy lists more than one filer. This
    errs on the side of warning: a space wrongly called shared costs one tap, a space wrongly called private costs a leak."""
    out = {str(f) for f in (policy.get("filers") or []) if str(f) != person}
    scope = str(space.get("scope") or "")
    if scope and scope != person:
        out.add(scope)
    if space.get("shared_roots"):
        out.add("others")
    return tuple(sorted(out))


async def load_context(port: FilesPort, person: str, log_: Optional[FilingLog] = None, *, now: Optional[float] = None,
                       with_samples: bool = True) -> Context:
    t = float(now if now is not None else time.time())
    st = S.settings_of(person)
    ctx = Context(person, st)
    lg = log_ or FilingLog()
    ctx.habits = [D.Habit(h["domain"], h["doc_type"], h["folder_uid"], h["count"], h["corrected_days_ago"]) for h in lg.habits(person, t)]
    ctx.used = lg.used_folders(person)
    for sp in await port.spaces():
        name = str(sp.get("name"))
        if sp.get("role") == "folder" or not (st["spaces"].get(name) or {}).get("allow") or not sp.get("writable", sp.get("role") in ("owner", "write")):
            continue
        try:
            got = await port.get(name, None, P.FILE_NAME)
        except FilesError as e:
            ctx.skipped.append(f"{name}:{e.code}")
            continue
        if got is None:
            ctx.skipped.append(f"{name}:no_policy")
            continue
        try:
            pol = P.parse(got[0])
        except P.PolicyError:
            ctx.skipped.append(f"{name}:invalid_policy")
            continue
        ctx.spaces.append(D.SpaceCtx(name, pol, shared_with(person, sp, pol), own=str(sp.get("scope") or person) == person))
        if sp.get("root"):
            ctx.roots[name] = str(sp["root"])
        inbox = P.role_uid(pol, "inbox")
        if inbox:
            ctx.inbox[name] = inbox
        if not S.gate_passed(person, name):
            ctx.shadow = ctx.shadow | {name}
    if with_samples:
        await _samples(port, ctx)
    return ctx


async def _samples(port: FilesPort, ctx: Context) -> None:
    calls = 0
    for sp in ctx.spaces:
        for f in D.folders_of(sp):
            if not f.uid or f.role in ("archive", "inbox") or calls >= SAMPLE_CALLS:
                continue
            calls += 1
            try:
                page = await port.children(sp.name, f.uid, None)
            except FilesError:
                return
            names = [str(i.get("name")) for i in (page.get("items") or []) if not i.get("is_dir")][:SAMPLE_NAMES]
            if names:
                ctx.samples[f.uid] = names


def auto_eligible(d: D.Decision, thr: Mapping[str, float]) -> bool:
    """Would the deterministic layers alone have filed this without asking (the shadow measure of SPEC §999.11)? The model never counts."""
    if d.folder is None or not d.folder.uid:
        return False
    second = d.suggestions[1].score if len(d.suggestions) > 1 else 0.0
    return d.confidence >= thr["auto"] and d.confidence - second >= D.MARGIN and d.deterministic >= 0.5 and "rule_conflict" not in d.must_ask


async def decide_item(item: D.Item, ctx: Context, *, only_space: Optional[str] = None, locale: str = "en",
                      ask: Optional[M.Ask] = None, use_model: bool = True) -> D.Decision:
    """Layer 1, then layer 2 only when layer 1 is not decisive, then the decision once more with what the model contributed."""
    kw: Dict[str, Any] = dict(locale=locale, habits=ctx.habits, samples=ctx.samples, shadow_spaces=ctx.shadow, used_folders=ctx.used, only_space=only_space)
    first = D.decide(item, ctx.person, ctx.spaces, ctx.settings, **kw)
    if not first.suggestions or first.kind == "file" or not use_model:
        return first
    pk = await M.pick(item, first, _candidates(item, ctx, only_space, kw), ask)
    if pk is None or (pk.ident is None and not pk.sensitive):
        return first
    return D.decide(item, ctx.person, ctx.spaces, ctx.settings, **kw, prefer=(pk.ident, pk.score) if pk.ident else None, raise_sensitive=pk.sensitive)


def _candidates(item: D.Item, ctx: Context, only_space: Optional[str], kw: Mapping[str, Any]) -> List[D.Scored]:
    """The numbered list the model sees: the layer-1 candidates, the same ones `decide` ranks (never a blocked folder)."""
    out: List[D.Scored] = []
    sens = D.sensitivity(item)
    for sp in ctx.spaces:
        if only_space and sp.name != only_space:
            continue
        if not D._allowed(sp, ctx.person) or not ctx.settings.get("spaces", {}).get(sp.name, {}).get("allow") or D.shared_warn(sp, sens):
            continue
        scored, _ = D.score(item, sp, D.folders_of(sp), habits=ctx.habits, neighbours=None, samples=ctx.samples)
        out += scored
    out.sort(key=lambda s: (-s.score, s.folder.ident))
    return out[:D.CANDIDATES]


async def propose(item: D.Item, ctx: Context, store: C.CardStore, *, only_space: Optional[str] = None, locale: str = "en",
                  ask: Optional[M.Ask] = None, now: Optional[float] = None, act: Optional[X.Executor] = None) -> Tuple[D.Decision, Optional[Dict[str, Any]]]:
    """The decision and, when the filer is not leaving the item alone, its card. An item the filer must not look at (a photo, a system
    file…) is `stay` with no card.

    `act`: an executor, passed only by the background watcher. When the decision is `file` (a space on auto/silent, live, gate passed, a
    deterministic signal agreeing, nothing that needs a tap) the filer files it itself and there is no card (`dec.acted` is the log id); if the
    executor refuses for any reason (not live, a rate limit, the loop guard…) the item becomes a card like any other. The custodian and the
    routes never pass one: a chat never files on its own."""
    why = SRC.skip_reason(item.name, mime=item.mime, doc_type=item.doc_type)
    if why:
        return D.Decision("stay", None, 0.0, [], why, [], "ask", [why], []), None
    dec = await decide_item(item, ctx, only_space=only_space, locale=locale, ask=ask)
    if dec.kind == "stay":
        return dec, None
    if dec.kind == "file" and act is not None:
        res = await _act(act, dec, item)
        if res.ok:
            dec.acted = res.log_id or "done"
            return dec, None
        if res.code == "duplicate":
            return D.replace_kind(dec, "stay"), None                   # identical and already there: nothing to ask
    auto = dec.folder if auto_eligible(dec, ctx.settings["thresholds"]) else None
    card = store.create(ctx.person, item, dec, max_per_day=int(ctx.settings["digest"]["max_cards_per_day"]), auto=auto, now=now)
    return dec, card


async def _act(ex: X.Executor, dec: D.Decision, item: D.Item) -> X.Result:
    if item.source == "mail_attachment":
        fetch = SRC.FETCHERS.get("mail_attachment")
        if fetch is None:
            return X.Result(False, "source_unavailable")
        try:
            name, data = await fetch(ex.person, item.uid)
        except SRC.FetchError as e:
            return X.Result(False, "fetch_" + e.code)
        return await ex.save_bytes(dec, item, data, name, approved=False, source_ref=item.uid)
    return await ex.file_item(dec, item, approved=False)


# ── the person's answer ─────────────────────────────────────────────────────

@dataclass
class Answer:
    ok: bool
    code: str
    log_id: Optional[str] = None
    detail: Optional[str] = None


def _item_of(card: Dict[str, Any]) -> D.Item:
    p = card["payload"]
    return D.Item(source=card["source"], name=p["name"], space_from=card["space_from"], uid=card["item_uid"] if card["source"] != "mail_attachment" else card["source_ref"],
                  doc_type=card["doc_type"], content_hash=card["content_hash"], mime=p.get("mime", ""))


async def answer(card: Dict[str, Any], action: str, ctx: Context, ex: X.Executor, store: C.CardStore, *, space: Optional[str] = None,
                 folder: Optional[str] = None, always: bool = False, anyway: bool = False, now: Optional[float] = None) -> Answer:
    """`approve` (the proposed folder), `other` (a folder the person picked: it must be a folder of the policy of a space they allowed), `keep`
    (leave the file where it is) or `later`. Only `approve` and `other` move anything, with the person's tap as the authority.

    A sensitive document into a space somebody else sees (`decide.shared_warn`: a legal one ALWAYS, whatever the policy says) needs the person's
    explicit `anyway`, whichever way the folder was reached: the card's own warning, or «another place» with a search box. Without it nothing is moved
    and the refusal carries the warning."""
    person = card["person"]
    if card["state"] not in ("open", "later"):
        return Answer(False, "not_open")
    if action == "later":
        store.set_state(person, card["id"], "later", now=now)
        return Answer(True, "later")
    if action == "keep":
        store.set_state(person, card["id"], "kept", now=now)
        return Answer(True, "kept")
    proposed = card["payload"]["folder"]
    if action == "approve":
        space, folder = proposed["space"], proposed["uid"]
    elif action != "other" or not space or not folder:
        return Answer(False, "bad_action")
    target = ctx.folder(space, folder)
    if target is None:
        return Answer(False, "folder_gone", detail="that folder is not in a space you allowed, or it is not there any more")
    sp = next(s for s in ctx.spaces if s.name == space)
    if D.shared_warn(sp, card["sensitive"]) and not anyway:
        who = ", ".join(sp.shared_with)
        return Answer(False, "sensitive_shared", detail=f"{who} sees everything in that space and this looks like a {'/'.join(card['sensitive'])} document: say «anyway» to move it there")
    item = _item_of(card)
    dec = D.Decision("ask", target, float(card["confidence"]), list(card["evidence"]), "", [], "ask", [], card["sensitive"])
    if card["source"] == "mail_attachment":
        fetch = SRC.FETCHERS.get("mail_attachment")
        if fetch is None:
            return Answer(False, "source_unavailable")
        try:
            name, data = await fetch(person, card["source_ref"])
        except SRC.FetchError as e:
            return Answer(False, "fetch_" + e.code)
        res = await ex.save_bytes(dec, item, data, name, approved=True, source_ref=card["source_ref"])
    else:
        res = await ex.file_item(dec, item, approved=True, source_ref=card["id"])
    if not res.ok and res.code != "duplicate":
        store.set_state(person, card["id"], "failed", now=now)
        return Answer(False, res.code, res.log_id, res.detail)
    store.set_state(person, card["id"], "approved", chosen_space=space, chosen_folder=folder, log_id=res.log_id, now=now)
    lg = store.log
    if card["domain"] or card["doc_type"]:
        lg.learn(person, card["domain"], card["doc_type"], folder, now)
    if folder != proposed["uid"]:
        lg.correct(person, card["domain"], card["doc_type"], proposed["uid"], now)      # the habit that pointed at the wrong folder counts for nothing
        store.note_correction(person, card, space, folder, always=always, now=now)
    elif always:
        store.note_correction(person, card, space, folder, always=True, now=now)
    return Answer(True, "duplicate_kept" if res.code == "duplicate" else "done", res.log_id)
