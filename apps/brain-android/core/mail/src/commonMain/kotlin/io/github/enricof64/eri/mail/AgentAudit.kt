// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/**
 * What an AI agent did with one received message of its (read-only) mailbox (`GET .../threads/{id}/agent-audit`): a decision RECORD, never the
 * model's reasoning. [decision] and [reasonCode] are stable codes the screens have words for; [reason] is the server's own short English text
 * (the fallback for a code this app does not know); [summary] and [answered] are the agent's own short lines and are empty when the server does
 * not keep them. [replyId] is the message of the same conversation that holds the agent's reply.
 */
@Serializable
data class AgentAudit(
    val handled: Boolean = true,
    val decision: String = "received",
    @SerialName("reason_code") val reasonCode: String = "",
    val reason: String = "",
    val spam: String = "",
    val trust: String = "",
    val category: String = "",
    @SerialName("needs_you") val needsYou: Boolean = false,
    val summary: String = "",
    val answered: String = "",
    @SerialName("reply_id") val replyId: String = "",
) {
    /** The decision code when this app knows it, else `received` (a newer server never shows a raw code). */
    val shownDecision: String get() = if (!handled) "unseen" else decision.takeIf { it in DECISIONS } ?: "received"
    val shownReason: String get() = reasonCode.takeIf { it in REASONS } ?: ""
    val shownTrust: String get() = trust.takeIf { it in TRUSTS } ?: ""
    val shownSpam: String get() = spam.takeIf { it in SPAMS } ?: ""

    companion object {
        val DECISIONS = setOf("replied", "drafted", "ignored", "escalated", "filed", "proposed", "task", "notified", "received", "deferred", "failed", "would", "unseen")
        val TRUSTS = setOf("trusted", "owner", "blocked", "unknown")
        val SPAMS = setOf("clean", "spam", "suspect", "unverified")
        val REASONS = setOf(
            "no_question", "question", "replied", "drafted", "filed", "proposed", "task", "notified", "dry_run", "error", "deferred", "no_action",
            "prompt_injection", "spam", "automated", "sender_unverified", "blocked_sender", "not_allowed", "already_seen", "recently_answered",
            "sender_rate_limit", "rate_limit", "held_for_review", "other",
        )
    }
}

@Serializable
internal data class AgentAuditAnswer(val audit: Map<String, AgentAudit> = emptyMap())

/** The audit of the messages of the open conversation of an agent's mailbox, asked once. A server without the route (404) just shows no panel. */
class AgentAuditCards(private val backend: MailBackend, private val scope: CoroutineScope, private val mailbox: String, private val threadId: String, private val enabled: Boolean) {
    private val _found = MutableStateFlow<Map<String, AgentAudit>>(emptyMap())
    val found: StateFlow<Map<String, AgentAudit>> = _found.asStateFlow()
    private var asked = false

    fun ensure() {
        if (!enabled || asked || threadId.isBlank()) return
        asked = true
        scope.launch { try { _found.update { backend.agentAudit(mailbox, threadId) } } catch (e: MailError) { /* no panel */ } }
    }
}
