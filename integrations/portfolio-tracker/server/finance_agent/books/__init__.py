# SPDX-License-Identifier: MPL-2.0
"""ERI Finance books (docs/dev/eri-finance-settings.md): the person's own settings and workflows over the plan layer (SPEC 943) and the
native portfolio (SPEC 942): accounts, securities and the link between a purchase and the outflow that paid it (slice A), the category tree
and classification (slice B), attribution of joint-account spending (slice C). Everything here is an OVERLAY: no fact is rewritten."""


async def allocated_cents(request, person):
    """{movement id: cents allocated to securities purchases} of the person, for the single filter. Empty while the books are off, and when
    their store is down (never a broken screen)."""
    from . import flags
    if not flags.enabled():
        return {}
    from ..native.store import StoreError
    try:
        from ..plan import runtime
        from . import registry, store_a  # noqa: F401
        st = await runtime.store(request, "books_security", registry.FACTORIES["security"])
        out = {}
        for l in await st.links(person, ("confirmed",)):
            out[l.out_tx] = out.get(l.out_tx, 0) + l.amount_cents
        return out
    except StoreError:
        return {}
