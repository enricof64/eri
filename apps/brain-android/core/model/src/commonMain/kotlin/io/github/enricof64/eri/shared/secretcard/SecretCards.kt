// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.secretcard

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/*
 * Wire models of the secure setup card (brain-assist SPEC §838, `/v1/secret-cards/…`). Pure data: the form state is in
 * `:core:chatui` (`chatui.secretcard`), the HTTP client in `:core:network`. A value the person types is never part of a
 * model that is read back: only [SecretSaveRequest] carries it, once, and its `toString` prints names only.
 */

/** `{id, nonce, kind, connector}` of a message's card (the stored message and `done.secret_card`). */
@Serializable
data class SecretCardWire(
    val id: String,
    val nonce: String = "",
    val kind: String = "",
    val connector: String = "",
) {
    val valid: Boolean get() = ID.matches(id) && NONCE.matches(nonce)

    /** The card kinds this client draws: a connector's setup and the share link's password / result (SPEC §863). */
    val drawable: Boolean get() = kind == KIND_CONNECTOR || kind == KIND_SHARE_PASSWORD || kind == KIND_SHARE_RESULT

    companion object {
        const val KIND_CONNECTOR = "connector_setup"
        const val KIND_SHARE_PASSWORD = "share_password"
        const val KIND_SHARE_RESULT = "share_result"
        private val ID = Regex("^sc_[0-9a-f]{32}$")
        private val NONCE = Regex("^[0-9a-f]{8,64}$")
    }
}

/** One field of the card, as the server lists it. A secret field never carries a value: only [isSet]. */
@Serializable
data class SecretFieldDto(
    val key: String,
    val label: String = "",
    val type: String = "text",
    val required: Boolean = false,
    val secret: Boolean = false,
    val value: String = "",
    @SerialName("is_set") val isSet: Boolean = false,
    val placeholder: String = "",
    val help: String = "",
)

/** The closed outcome: an enum string and one integer, never text from a remote server. */
@Serializable
data class SecretOutcomeDto(val status: String = "", val count: Int? = null)

/** The finished share link, handed out ONCE by the server (SPEC §863); shown to the person, never to the model. */
@Serializable
data class SecretRevealDto(
    val link: String = "",
    val password: String = "",
    val files: List<String> = emptyList(),
    val days: Int = 0,
)

/** `GET /v1/secret-cards/{id}`, and what save / cancel return. Never a nonce, never a value. */
@Serializable
data class SecretCardDto(
    val id: String,
    val kind: String = "",
    val connector: String = "",
    val label: String = "",
    val docs: String = "",
    val unlocks: String = "",
    val scope: String = "person",
    val state: String = "open",
    val tries: Int = 0,
    @SerialName("max_tries") val maxTries: Int = 3,
    val fields: List<SecretFieldDto> = emptyList(),
    val outcome: SecretOutcomeDto? = null,
    val reveal: SecretRevealDto? = null,
    @SerialName("expires_in_s") val expiresInS: Int = 0,
)

@Serializable
data class SecretCardEnvelope(val card: SecretCardDto)

/** The body of Save: the nonce and the filled fields. [toString] never prints a value. */
@Serializable
class SecretSaveRequest(val nonce: String, val values: Map<String, String>) {
    override fun toString(): String = "SecretSaveRequest(fields=${values.keys.sorted()})"
}

@Serializable
class SecretCancelRequest(val nonce: String)

/** The card routes. The real one is `SecretCardsHttp` (`:core:network`); tests use a fake. */
interface SecretCardApi {
    suspend fun get(id: String): SecretCardDto
    suspend fun save(id: String, request: SecretSaveRequest): SecretCardDto
    suspend fun cancel(id: String, nonce: String): SecretCardDto
}
