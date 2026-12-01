#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-only
# vdirsyncer entrypoint: CardDAV address book <-> Monica, one pair per person.
# The work is in syncer.py (SPEC §784.2c); this stays the container's entrypoint so
# a compose file that names it keeps working.
exec python3 /syncer.py
