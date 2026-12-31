// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import io.github.enricof64.eri.ui.theme.Radii
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.mail.AgentAudit
import io.github.enricof64.eri.mail.MailText
import io.github.enricof64.eri.mailui.resources.*
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.StringResource
import org.jetbrains.compose.resources.stringResource

/**
 * «What the agent did» under a message of an agent's mailbox: a few short chips (decision, sender trust, spam verdict), the one-line reason, what
 * the mail was about and what the agent answered. Codes are drawn as words; text the server sent is cleaned. Read only: nothing to tap.
 */
@Composable
internal fun AgentAuditCard(a: AgentAudit, hidden: Boolean = false) {
    val colors = BrainTheme.colors
    val reason = AuditText.reason(a.shownReason)
    Column(
        Modifier.fillMaxWidth().padding(horizontal = Space.margin, vertical = Space.xs).clip(RoundedCornerShape(Radii.iconTile)).background(colors.s2).padding(Space.md),
        verticalArrangement = Arrangement.spacedBy(Space.xs),
    ) {
        Text(stringResource(Res.string.audit_title) + if (a.needsYou) " · " + stringResource(Res.string.audit_needs_you) else "", style = BrainType.label, color = colors.t1)
        FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.xs), verticalArrangement = Arrangement.spacedBy(Space.xs)) {
            Chip(stringResource(AuditText.decision(a.shownDecision)))
            AuditText.trust(a.shownTrust)?.let { Chip(stringResource(it)) }
            AuditText.spam(a.shownSpam)?.let { Chip(stringResource(it)) }
        }
        if (a.handled) {
            val why = reason?.let { stringResource(it) } ?: MailText.clean(a.reason)
            if (why.isNotBlank()) Line(stringResource(Res.string.audit_why), why)
            if (a.summary.isNotBlank() && !hidden) Line(stringResource(Res.string.audit_about), MailText.clean(a.summary))
            if (a.answered.isNotBlank() && !hidden) Line(stringResource(Res.string.audit_answered), MailText.clean(a.answered))
            if (a.replyId.isNotBlank()) Text(stringResource(Res.string.audit_reply_below), style = BrainType.meta, color = colors.t3)
        }
    }
}

@Composable
private fun Chip(text: String) {
    val colors = BrainTheme.colors
    Text(text, style = BrainType.meta, color = colors.t1, modifier = Modifier.clip(RoundedCornerShape(Radii.pill)).background(colors.s1).padding(horizontal = Space.sm, vertical = 4.dp))
}

@Composable
private fun Line(label: String, text: String) {
    val colors = BrainTheme.colors
    Text("$label: $text", style = BrainType.meta, color = colors.t2)
}

/** The words of the codes: a closed set (the data class already maps an unknown code to nothing). */
internal object AuditText {
    fun decision(code: String): StringResource = when (code) {
        "replied" -> Res.string.audit_decision_replied; "drafted" -> Res.string.audit_decision_drafted; "ignored" -> Res.string.audit_decision_ignored
        "escalated" -> Res.string.audit_decision_escalated; "filed" -> Res.string.audit_decision_filed; "proposed" -> Res.string.audit_decision_proposed
        "task" -> Res.string.audit_decision_task; "notified" -> Res.string.audit_decision_notified; "deferred" -> Res.string.audit_decision_deferred
        "failed" -> Res.string.audit_decision_failed; "would" -> Res.string.audit_decision_would; "unseen" -> Res.string.audit_decision_unseen
        else -> Res.string.audit_decision_received
    }

    fun trust(code: String): StringResource? = when (code) {
        "trusted" -> Res.string.audit_trust_trusted; "owner" -> Res.string.audit_trust_owner; "blocked" -> Res.string.audit_trust_blocked; "unknown" -> Res.string.audit_trust_unknown
        else -> null
    }

    fun spam(code: String): StringResource? = when (code) {
        "clean" -> Res.string.audit_spam_clean; "spam" -> Res.string.audit_spam_spam; "suspect" -> Res.string.audit_spam_suspect; "unverified" -> Res.string.audit_spam_unverified
        else -> null
    }

    fun reason(code: String): StringResource? = when (code) {
        "no_question" -> Res.string.audit_reason_no_question; "question" -> Res.string.audit_reason_question; "replied" -> Res.string.audit_reason_replied
        "drafted" -> Res.string.audit_reason_drafted; "filed" -> Res.string.audit_reason_filed; "proposed" -> Res.string.audit_reason_proposed
        "task" -> Res.string.audit_reason_task; "notified" -> Res.string.audit_reason_notified; "dry_run" -> Res.string.audit_reason_dry_run
        "error" -> Res.string.audit_reason_error; "deferred" -> Res.string.audit_reason_deferred; "no_action" -> Res.string.audit_reason_no_action
        "prompt_injection" -> Res.string.audit_reason_prompt_injection; "spam" -> Res.string.audit_reason_spam; "automated" -> Res.string.audit_reason_automated
        "sender_unverified" -> Res.string.audit_reason_sender_unverified; "blocked_sender" -> Res.string.audit_reason_blocked_sender
        "not_allowed" -> Res.string.audit_reason_not_allowed; "already_seen" -> Res.string.audit_reason_already_seen
        "recently_answered" -> Res.string.audit_reason_recently_answered; "sender_rate_limit" -> Res.string.audit_reason_sender_rate_limit
        "rate_limit" -> Res.string.audit_reason_rate_limit; "held_for_review" -> Res.string.audit_reason_held_for_review; "other" -> Res.string.audit_reason_other
        else -> null
    }
}
