# SPDX-License-Identifier: MPL-2.0
"""Ready-made FastAPI dependencies built on top of the actor resolver.

An endpoint stops parsing headers and just declares what it needs:

    @app.get("/v1/users/{user_id}/services")
    def list_services(user_id: str, act: Actor = Depends(self_or_admin())):
        ...

Il resolver è globale per processo e va installato all'avvio con configure():
è l'unico stato del modulo, e sta qui e non in actor.py perché actor.py deve
restare puro e riusabile fuori da FastAPI.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Callable, Dict, Optional

from fastapi import Depends, HTTPException, Request

from .actor import (
    Actor,
    ActorResolver,
    AuthConfig,
    McpTokenVerifier,
    RegistryReader,
)

_resolver: Optional[ActorResolver] = None


def configure(registry_reader: RegistryReader,
              config: AuthConfig = None,
              mcp_verifier: McpTokenVerifier = None,
              imp_verifier=None) -> ActorResolver:
    """Install the process-wide resolver. Call once at application startup."""
    global _resolver
    _resolver = ActorResolver(registry_reader, config=config,
                              mcp_verifier=mcp_verifier, imp_verifier=imp_verifier)
    return _resolver


#: Called for every request made inside a «configura come» session:
#: hook(actor, method, path, code_or_None). eri-brain-api writes the audit rows.
_imp_hook = None


def set_impersonation_hook(fn) -> None:
    global _imp_hook
    _imp_hook = fn


def set_resolver(resolver: Optional[ActorResolver]) -> None:
    """Inject a ready-made resolver (used by tests and by embedding services)."""
    global _resolver
    _resolver = resolver


def get_resolver() -> ActorResolver:
    if _resolver is None:
        # Fail-closed: un modulo di autorizzazione non configurato non deve
        # degradare ad "autorizza tutto". 500 è corretto — è un errore di
        # deployment, non della richiesta.
        raise HTTPException(500, "brain_core.auth is not configured "
                                 "(call deps.configure() at startup)")
    return _resolver


# ── Attore della richiesta corrente (ContextVar) ─────────────────────────────
# Le dipendenze qui sotto coprono gli endpoint che le dichiarano. Molte rotte
# storiche però ricevono `user_id` nel corpo o lo passano a helper condivisi
# (norm_user in eri-brain-api e eri-rag-api) senza dichiarare nessuna
# dipendenza: lì l'unica autorizzazione era lo scope del bearer, e dietro la
# dashboard il bearer è il token di servizio ('all') per chiunque.
#
# install_actor_context() mette gli header della richiesta in una ContextVar;
# current_actor() li risolve una sola volta (pigramente: una rotta pubblica
# non paga la verifica) e li tiene per il resto della richiesta. Fuori da una
# richiesta non c'è attore: current_actor() solleva 403 — fail-closed, mai
# "tutto permesso".

_request_ctx: ContextVar[Optional[Dict[str, Any]]] = ContextVar(
    "brain_auth_request", default=None)


def install_actor_context(app) -> None:
    """Attach the middleware that makes current_actor() work in this app."""

    @app.middleware("http")
    async def _brain_actor_context(request, call_next):
        tok = _request_ctx.set({"headers": request.headers, "actor": None,
                                "method": request.method, "path": request.url.path,
                                "peer": getattr(request.client, "host", "") or ""})
        try:
            # A «configura come» session is judged BEFORE routing: its hard
            # limits must hold even on a route that never asks who is calling.
            if request.headers.get("x-brain-impersonation"):
                try:
                    current_actor()
                except HTTPException as e:
                    from starlette.responses import JSONResponse
                    hdrs = dict(e.headers or {})
                    resp = JSONResponse({"detail": e.detail}, status_code=e.status_code, headers=hdrs)
                    if hdrs.get("X-Error-Code") == "impersonation.expired":
                        # a dead session must not lock the administrator out of his own dashboard
                        resp.headers.append("set-cookie", "eri_imp=; Max-Age=0; Path=/; HttpOnly; Secure; SameSite=Strict")
                    return resp
            return await call_next(request)
        finally:
            _request_ctx.reset(tok)


@contextmanager
def acting_as(actor: Actor):
    """Run code as `actor` outside of an HTTP request (tests, jobs that act
    on behalf of a known caller). Explicit by design: nothing ever becomes
    an actor by default."""
    tok = _request_ctx.set({"headers": {}, "actor": actor})
    try:
        yield actor
    finally:
        _request_ctx.reset(tok)


def current_actor() -> Actor:
    """The Actor of the request being served; 403 outside of a request."""
    ctx = _request_ctx.get()
    if ctx is None:
        raise HTTPException(403, "no authenticated request context")
    if ctx["actor"] is None:
        act = get_resolver().resolve_headers(ctx["headers"], ctx.get("path") or "", peer=ctx.get("peer") or "")
        _check_capabilities(act, ctx.get("method") or "GET", ctx.get("path") or "")
        _check_impersonation(act, ctx.get("method") or "GET", ctx.get("path") or "")
        ctx["actor"] = act
    return ctx["actor"]


def _check_impersonation(act: Actor, method: str, path: str) -> None:
    """The hard limits of a «configura come» session (impersonation.py)."""
    if not getattr(act, "impersonator", ""):
        return
    from .impersonation import check, refusal
    code = check(method, path, act.user_id)
    if _imp_hook is not None:
        try:
            _imp_hook(act, method, path, code)
        except Exception:
            pass
    if code:
        raise HTTPException(403, refusal(code), headers={"X-Error-Code": code})


def _check_capabilities(act: Actor, method: str, path: str) -> None:
    """SPEC §65: a token narrowed to some capabilities reaches only the routes
    that need one of them (fail-closed on unmapped routes)."""
    caps = getattr(act, "capabilities", None)
    if caps is None or not path:
        return
    from .capabilities import allows
    if not allows(caps, method, path):
        raise HTTPException(403, "this token is not allowed to do that",
                            headers={"X-Error-Code": "token.capability"})


# ── Dipendenze ───────────────────────────────────────────────────────────────

def require_actor(request: Request) -> Actor:
    """Dependency: the authenticated Actor, or 403.

        act: Actor = Depends(require_actor)
    """
    if _request_ctx.get() is not None:
        return current_actor()       # same resolution, verified once per request
    act = get_resolver().resolve(request)
    _check_capabilities(act, request.method, request.url.path)
    _check_impersonation(act, request.method, request.url.path)
    return act


def require_admin(act: Actor = Depends(require_actor)) -> Actor:
    """Dependency: the Actor, provided it has administrator privileges.

        act: Actor = Depends(require_admin)
    """
    return act.ensure_admin()


def _param(request: Request, name: str) -> str:
    """Read a user_id from the path first, then the query string.

    Le rotte del Second Brain lo passano quasi sempre come path param
    (/v1/users/{user_id}/…); alcune GET di ricerca lo passano in query.
    """
    value = request.path_params.get(name)
    if value is None:
        value = request.query_params.get(name)
    return (value or "").strip().lower()


def self_or_admin(param_name: str = "user_id", *,
                  literal: str = "") -> Callable[..., Actor]:
    """Dependency factory: the actor must BE `user_id`, or be an administrator.

    `param_name` è il nome del parametro di rotta (o di query) da cui leggere
    l'utente; con `literal="<user_id>"` si fissa invece un utente costante.
    Regola pensata per la configurazione personale: collegamenti, servizi,
    token MCP.

        act: Actor = Depends(self_or_admin())            # path /{user_id}
        act: Actor = Depends(self_or_admin("owner_id"))  # path /{owner_id}
    """
    def _dep(request: Request, act: Actor = Depends(require_actor)) -> Actor:
        uid = literal or _param(request, param_name)
        if not uid:
            raise HTTPException(422, f"missing parameter '{param_name}'")
        act.ensure_self_or_admin(uid)
        return act
    return _dep


def require_scope(param_name: str = "user_id", *,
                  literal: str = "") -> Callable[..., Actor]:
    """Dependency factory: `user_id` must fall inside the actor's data scope.

    Regola pensata per i *dati* (memorie, documenti, journal): a differenza di
    self_or_admin, uno scope condiviso ('family') o un token MCP multi-scope
    passano, perché quei dati sono legittimamente di più persone.

        act: Actor = Depends(require_scope())
    """
    def _dep(request: Request, act: Actor = Depends(require_actor)) -> Actor:
        uid = literal or _param(request, param_name)
        if not uid:
            raise HTTPException(422, f"missing parameter '{param_name}'")
        act.ensure_scope(uid)
        return act
    return _dep
