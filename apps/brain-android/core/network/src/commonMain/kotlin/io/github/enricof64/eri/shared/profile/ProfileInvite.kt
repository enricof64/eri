// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.profile

import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.nav.BrainUri
import io.github.enricof64.eri.shared.net.ServerUrlPolicy
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull

/**
 * Un "invito" a creare un profilo: server + token + nome, letto da un QR, da un
 * deep link o da ciò che l'utente incolla (SPEC §4.A-bis).
 *
 * Formati accettati, in quest'ordine:
 * 1. JSON `{"v":2,"server":"https://brain.example.org","pair":"sbpair_…","name":"…"}`:
 *    quello che genera oggi la dashboard (Impostazioni → «Collega l'app»). `pair`
 *    è un codice monouso che scade in 5 minuti: l'app lo scambia con il token
 *    (`POST /v1/app/pair`), il token non sta mai nel QR;
 * 2. JSON `{"server":…,"token":"sbmcp_…","name":…}`: il formato VECCHIO, con il
 *    token dentro (valido un anno, riusabile). Accettato ancora durante la
 *    transizione, con [ProfileInvite.legacyQr] = true perché l'interfaccia
 *    dica di rigenerarlo;
 * 3. URI `brain://add-profile?server=…&pair=…` (o `&token=…`) `&name=…`;
 * 4. un token nudo `sbmcp_…` (server di default, [ProfileDefaults.serverUrl]).
 *
 * `http://` è accettato solo verso indirizzi di LAN o Tailscale ([ServerUrlPolicy]).
 */
data class ProfileInvite(
    val server: String,
    /** Il token, oppure "" quando l'invito porta un [pairingCode] da scambiare. */
    val token: String,
    val name: String?,
    /** Codice monouso `sbpair_…` da scambiare con il token (formato nuovo). */
    val pairingCode: String? = null,
    /** Un QR o link col token dentro (JSON o `brain://`): funziona, ma è il formato deprecato. */
    val legacyQr: Boolean = false,
    /** The token was handed over by ERI Brain on this phone (ProfileShare), not obtained by this app: it is never revoked on sign-out. */
    val shared: Boolean = false,
) {
    /** Per i log e la UI: mai il token intero, mai il codice. */
    override fun toString(): String =
        "ProfileInvite(server=$server, token=${token.take(10)}…, pair=${pairingCode?.take(9)}…, name=$name)"

    /**
     * The server host (with port when present) as the person must see it before confirming
     * an invite that came from a link: never the path, never credentials in the URL.
     */
    fun serverHost(): String =
        server.substringAfter("://").substringBefore('/').substringBefore('?').substringAfterLast('@')
}

sealed interface InviteParse {
    data class Ok(val invite: ProfileInvite) : InviteParse
    data class Invalid(val reason: String) : InviteParse
}

object ProfileInvites {
    const val TOKEN_PREFIX = "sbmcp_"
    const val PAIRING_PREFIX = "sbpair_"
    private val TOKEN_RE = Regex("^sbmcp_[A-Za-z0-9_\\-]{8,256}$")
    private val PAIRING_RE = Regex("^sbpair_[A-Za-z0-9_\\-]{16,128}$")

    fun parse(raw: String?): InviteParse {
        val s = raw?.trim().orEmpty()
        if (s.isEmpty()) return InviteParse.Invalid("Empty QR code")
        return when {
            s.startsWith("{") -> fromJson(s).markLegacy()
            s.startsWith("brain://", ignoreCase = true) -> fromUri(s).markLegacy()
            s.startsWith(TOKEN_PREFIX) -> build(ProfileDefaults.serverUrl, s, null)
            else -> InviteParse.Invalid("Questo QR non è un invito di ERI Brain")
        }
    }

    private fun InviteParse.markLegacy(): InviteParse =
        if (this is InviteParse.Ok && invite.pairingCode == null) InviteParse.Ok(invite.copy(legacyQr = true)) else this

    /** L'URI `brain://add-profile?…` corrispondente (per condividere o per i test). */
    fun toUri(invite: ProfileInvite): String = buildString {
        append("brain://add-profile?server=").append(BrainUri.percentEncode(invite.server))
        if (invite.pairingCode != null) append("&pair=").append(BrainUri.percentEncode(invite.pairingCode))
        else append("&token=").append(BrainUri.percentEncode(invite.token))
        invite.name?.let { append("&name=").append(BrainUri.percentEncode(it)) }
    }

    private fun fromJson(s: String): InviteParse {
        val obj = runCatching { BrainJson.parseToJsonElement(s) as? JsonObject }.getOrNull()
            ?: return InviteParse.Invalid("Il QR contiene un JSON non valido")
        fun str(k: String) = (obj[k] as? JsonPrimitive)?.takeIf { it.isString }?.contentOrNull
        return build(str("server") ?: ProfileDefaults.serverUrl, str("token"), str("name"), str("pair"))
    }

    private fun fromUri(s: String): InviteParse {
        val u = BrainUri.parse(s) ?: return InviteParse.Invalid("Link non valido")
        if (u.host != "add-profile") return InviteParse.Invalid("Il link non è un invito a un profilo")
        return build(u.query["server"] ?: ProfileDefaults.serverUrl, u.query["token"], u.query["name"], u.query["pair"])
    }

    private fun build(server: String, token: String?, name: String?, pair: String? = null): InviteParse {
        val code = pair?.trim().orEmpty()
        val t = token?.trim().orEmpty()
        if (code.isNotEmpty()) {
            if (!PAIRING_RE.matches(code)) return InviteParse.Invalid("Codice di collegamento non valido")
        } else {
            if (t.isEmpty()) return InviteParse.Invalid("Nel QR manca il token")
            if (!TOKEN_RE.matches(t)) return InviteParse.Invalid("The token must start with sbmcp_")
        }
        val srv = server.trim().trimEnd('/')
        if (srv.isEmpty()) return InviteParse.Invalid("Nel QR manca l'indirizzo del server")
        val lower = srv.lowercase()
        if (!(lower.startsWith("https://") || lower.startsWith("http://")) || srv.length < 10 || ' ' in srv) {
            return InviteParse.Invalid("Invalid server address: $srv")
        }
        ServerUrlPolicy.problem(srv)?.let { return InviteParse.Invalid(it) }
        val label = name?.trim()?.take(60)?.ifBlank { null }
        return InviteParse.Ok(
            if (code.isNotEmpty()) ProfileInvite(srv, "", label, pairingCode = code) else ProfileInvite(srv, t, label),
        )
    }
}
