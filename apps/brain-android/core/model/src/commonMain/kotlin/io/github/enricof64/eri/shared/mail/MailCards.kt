// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.mail

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/*
 * Wire models of the email composer card (SPEC §263, `/v1/mail/cards/…`). Pure data: the state machine
 * and the Compose view live in `:core:chatui` (`chatui.mailcard`), the HTTP client in `:core:network`.
 */

/** `{id, nonce}` of a message's card (the stored message and `done.mail_card`). */
@Serializable
data class MailCardRef(val id: String, val nonce: String = "") {
    val valid: Boolean get() = ID.matches(id) && NONCE.matches(nonce)

    companion object {
        private val ID = Regex("^mc_[0-9a-f]{32}$")
        private val NONCE = Regex("^[0-9a-f]{8,64}$")
    }
}

@Serializable
data class MailFromOption(val name: String, val email: String = "", val default: Boolean = false)

@Serializable
data class MailWarning(val address: String, val new: Boolean = false, val external: Boolean = false)

@Serializable
data class MailCardLimits(val recipients: Int = 20, val subject: Int = 200, val body: Int = 8000)

/** The server's view of a card (`GET /v1/mail/cards/{id}`, and what send/undo return). */
@Serializable
data class MailCardView(
    val id: String,
    val state: String = "draft",
    val account: String = "",
    val to: List<String> = emptyList(),
    val cc: List<String> = emptyList(),
    val subject: String = "",
    val body: String = "",
    val reply: Boolean = false,
    val attempt: Int = 0,
    val result: String = "",
    @SerialName("window_s") val windowS: Double = 10.0,
    @SerialName("undo_left_s") val undoLeftS: Double = 0.0,
    @SerialName("undo_refused") val undoRefused: String = "",
    val limits: MailCardLimits = MailCardLimits(),
    @SerialName("from_options") val fromOptions: List<MailFromOption> = emptyList(),
    val warnings: List<MailWarning> = emptyList(),
)

@Serializable
data class MailCardEnvelope(val card: MailCardView)

@Serializable
data class MailFields(val to: List<String>, val cc: List<String>, val subject: String, val body: String)

@Serializable
data class MailSendBody(val nonce: String, val mode: String, val account: String, val fields: MailFields)

@Serializable
data class MailUndoBody(val nonce: String)

@Serializable
data class MailRewriteBody(val instruction: String, val fields: MailFields)

@Serializable
data class MailRewriteResult(val subject: String = "", val body: String = "")

@Serializable
data class MailCheckBody(val to: List<String>, val cc: List<String>, val account: String)

@Serializable
data class MailCheckResult(val warnings: List<MailWarning> = emptyList())

/** The five calls of the card. The real one is `MailCardsHttp` (`:core:network`); tests use a fake. */
interface MailCardApi {
    suspend fun get(id: String): MailCardView
    suspend fun send(id: String, body: MailSendBody): MailCardView
    suspend fun undo(id: String, body: MailUndoBody): MailCardView
    suspend fun rewrite(id: String, body: MailRewriteBody): MailRewriteResult
    /** Recipient warnings (new / outside the mailbox's domain) for what the person has typed so far. */
    suspend fun check(id: String, body: MailCheckBody): List<MailWarning>
}

