# SPDX-License-Identifier: AGPL-3.0-only
import json

import pytest
from second_brain.identity import Scope, load_mapping, resolve

# id sintetici: nessun dato reale nel repository. In produzione un DM e un
# gruppo arrivano come JID di piattaforma; qui la forma non conta, `resolve`
# tratta questi identificativi come stringhe opache.
DM = "dm-proprietario"
GRUPPO = "gruppo-famiglia-jid-sintetico"

MAPPING = {
    DM: {"read_users": ["alice", "family"], "write_user": "alice"},
    GRUPPO: {"read_users": ["family"], "write_user": None},
}


def test_dm_del_proprietario_legge_e_scrive():
    s = resolve(DM, "primary", MAPPING)
    assert s.read_users == ("alice", "family")
    assert s.write_user == "alice"
    assert s.soul_read is True
    assert s.soul_write is True


def test_gruppo_legge_family_ma_non_scrive():
    s = resolve(GRUPPO, "primary", MAPPING)
    assert s.read_users == ("family",)
    assert s.write_user is None
    assert s.soul_read is True
    assert s.soul_write is False


def test_mittente_sconosciuto_solo_soul_nessuna_scrittura():
    s = resolve("mittente-mai-visto", "primary", MAPPING)
    assert s.read_users == ()
    assert s.write_user is None
    assert s.soul_read is True
    assert s.soul_write is False


def test_identita_assente_e_fail_closed():
    s = resolve(None, "primary", MAPPING)
    assert s.read_users == ()
    assert s.write_user is None
    assert s.soul_write is False


@pytest.mark.parametrize("ctx", ["cron", "subagent", "flush", None, ""])
def test_contesto_non_primary_non_scrive_mai(ctx):
    s = resolve(DM, ctx, MAPPING)
    assert s.write_user is None
    assert s.soul_write is False
    # la lettura resta consentita: un cron puo' voler sapere, non scrivere
    assert s.read_users == ("alice", "family")


def test_mapping_vuoto_di_default_nega_tutto():
    """Senza configurazione il plugin non conosce nessuno: fail-closed."""
    assert load_mapping(None) == {}
    s = resolve(DM, "primary", load_mapping(None))
    assert s.read_users == ()
    assert s.write_user is None


def test_load_mapping_legge_il_json_della_configurazione():
    raw = json.dumps({DM: {"read_users": ["alice"], "write_user": "alice"}})
    m = load_mapping(raw)
    assert resolve(DM, "primary", m).write_user == "alice"


def test_load_mapping_su_json_invalido_nega_tutto():
    assert load_mapping("{non-json") == {}


# -- ripiego per piattaforma (dashboard: nessun id di mittente) --------------

MAPPING_DASH = dict(MAPPING)
MAPPING_DASH["platform:api_server"] = {
    "read_users": ["alice", "family"], "write_user": None,
}


def test_dashboard_legge_ma_non_scrive():
    s = resolve(None, "primary", MAPPING_DASH, platform="api_server")
    assert s.read_users == ("alice", "family")
    assert s.write_user is None
    assert s.soul_write is False


def test_id_esatto_ha_precedenza_sul_ripiego_di_piattaforma():
    s = resolve(DM, "primary", MAPPING_DASH, platform="api_server")
    assert s.write_user == "alice"


def test_piattaforma_non_in_mappa_resta_fail_closed():
    s = resolve(None, "primary", MAPPING_DASH, platform="telegram")
    assert s.read_users == ()
    assert s.write_user is None


def test_ripiego_non_si_applica_senza_configurazione():
    """Il riconoscimento per piattaforma e' esplicito, non dedotto."""
    s = resolve(None, "primary", MAPPING, platform="api_server")
    assert s.read_users == ()
    assert s.write_user is None


# -- gruppi: il chat_id ha la precedenza sul mittente ------------------------
# Nei gruppi WhatsApp `user_id` resta il LID del proprietario, quindi senza questo
# passo un gruppo condiviso erediterebbe il suo scope pieno di scrittura.

GRUPPO_JID = "gruppo-condiviso-jid-sintetico"
MAPPING_GRUPPO = dict(MAPPING)
MAPPING_GRUPPO[GRUPPO_JID] = {"read_users": ["family"], "write_user": None}


def test_nel_gruppo_vince_il_chat_id_non_il_mittente():
    s = resolve(DM, "primary", MAPPING_GRUPPO, chat_id=GRUPPO_JID)
    assert s.read_users == ("family",)
    assert s.write_user is None      # il proprietario NON scrive dal gruppo
    assert s.soul_write is False


def test_nel_dm_il_chat_id_coincide_col_mittente_ed_e_innocuo():
    s = resolve(DM, "primary", MAPPING_GRUPPO, chat_id=DM)
    assert s.read_users == ("alice", "family")
    assert s.write_user == "alice"


def test_gruppo_non_in_mappa_ripiega_sul_mittente():
    s = resolve(DM, "primary", MAPPING_GRUPPO, chat_id="gruppo-sconosciuto-jid-sintetico")
    assert s.write_user == "alice"


# -- posizione: concessione esplicita, mai dedotta ---------------------------

def test_location_user_assente_di_default():
    assert resolve(DM, "primary", MAPPING).location_user is None


def test_location_user_concesso_e_leggibile():
    m = {DM: {"read_users": ["alice"], "write_user": "alice",
              "location_user": "alice"}}
    assert resolve(DM, "primary", m).location_user == "alice"


def test_location_user_fuori_dai_read_users_e_ignorato():
    m = {GRUPPO: {"read_users": ["family"], "write_user": None,
                  "location_user": "alice"}}
    assert resolve(GRUPPO, "primary", m).location_user is None
