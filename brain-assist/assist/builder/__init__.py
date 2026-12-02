# SPDX-License-Identifier: AGPL-3.0-only
"""The shared builder engine (SPEC §814): a tool-using conversation that proposes TYPED CHANGE SETS, shows each as
an approval card with the exact diff, applies it after the owner presses Approve, can undo the last applied set,
and captures secrets into a vault instead of the chat.

Modules:

* `gate`       who may use a profile and from which surface (flag, owner, web/desktop login, never an app token)
* `vault`      encrypted named secrets of the owner, referred to as `{{secret:name}}`; values never leave it
* `capture`    finds credential-looking strings in a user message and swaps them for a vault reference
* `profiles`   `architect` (Studio, implemented) and `setup` (Brain settings, interface only)
* `changeset`  typed operations, the journal that makes the last applied change set undoable, rate limits
* `routes`     `/v1/builder/*`: status, secrets, changes, undo

`assist/architect.py` and `assist/tools/architect.py` are the architect profile on top of this engine.
"""
