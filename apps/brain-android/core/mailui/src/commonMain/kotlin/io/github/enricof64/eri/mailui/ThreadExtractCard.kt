// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import io.github.enricof64.eri.ui.theme.Radii
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.mail.ExtractController
import io.github.enricof64.eri.mail.ExtractProposal
import io.github.enricof64.eri.mail.ExtractUi
import io.github.enricof64.eri.mail.FinanceOrderSender
import io.github.enricof64.eri.mail.FinanceOrderUi
import io.github.enricof64.eri.mailui.resources.*
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/**
 * «Extract with ERI»: dates, tasks and promises the server found in the conversation, each with ONE button. Stored proposals show at once
 * (no model); the button asks one. Nothing is created until the person taps a proposal's button, and a tap on «Not now» sets it aside.
 */
@Composable
internal fun ExtractCard(ex: ExtractController, finance: FinanceOrderSender? = null, messageId: String? = null) {
    val colors = BrainTheme.colors
    LaunchedEffect(ex) { ex.peek() }
    val s by ex.state.collectAsState()
    Column(Modifier.fillMaxWidth().padding(horizontal = Space.margin, vertical = Space.xs).clip(RoundedCornerShape(Radii.field)).background(colors.s2).padding(Space.md)) {
        when (val st = s) {
            ExtractUi.Idle -> TextButton(onClick = ex::find, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.extract_find), color = colors.t1) }
            ExtractUi.Loading -> Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                CircularProgressIndicator(color = colors.t2, strokeWidth = 2.dp, modifier = Modifier.size(18.dp)); Text(stringResource(Res.string.assist_loading), style = BrainType.meta, color = colors.t2)
            }
            is ExtractUi.Nothing -> Text(stringResource(if (st.reason == "off") Res.string.extract_off else Res.string.extract_nothing), style = BrainType.bodySmall, color = colors.t2)
            is ExtractUi.Failed -> Column {
                Text(stringResource(Res.string.extract_failed, st.code), style = BrainType.bodySmall, color = colors.rose)
                TextButton(onClick = ex::find, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.thread_retry)) }
            }
            is ExtractUi.Ready -> {
                Text(stringResource(Res.string.extract_title), style = BrainType.label, color = colors.t2)
                // a one-time code is not listed here: it is a «Copy code» chip on the message itself
                val rows = st.proposals.filter { it.kind != "code" }
                rows.forEach { p -> ProposalRow(p, ex) }
                if (rows.isEmpty()) Text(stringResource(Res.string.extract_codes_only), style = BrainType.bodySmall, color = colors.t2, modifier = Modifier.padding(top = Space.xs))
                st.note?.let { n -> Text(noteText(n), style = BrainType.meta, color = colors.rose, modifier = Modifier.padding(top = Space.xs)) }
                Text(stringResource(Res.string.extract_note), style = BrainType.meta, color = colors.t3, modifier = Modifier.padding(top = Space.xs))
            }
        }
        if (finance != null && messageId != null) FinanceOrderAction(finance, messageId)
    }
}

@Composable
private fun noteText(code: String): String = when (code.removePrefix("mail.")) {
    "no_calendar" -> stringResource(Res.string.extract_err_no_calendar)
    "no_contact" -> stringResource(Res.string.extract_err_no_contact)
    "ai_decided" -> stringResource(Res.string.extract_err_decided)
    else -> stringResource(Res.string.msg_failed, code)
}

@Composable
private fun ProposalRow(p: ExtractProposal, ex: ExtractController) {
    val colors = BrainTheme.colors
    val whenText = when (p.kind) {
        "date" -> p.start.replace('T', ' ')
        else -> if (p.due.isNotBlank()) stringResource(Res.string.extract_due, p.due) else ""
    }
    val ref = if (p.kind == "payment" && p.reference.isNotBlank()) stringResource(Res.string.extract_ref, p.reference) else ""
    Column(Modifier.fillMaxWidth().padding(top = Space.sm)) {
        Text(p.label, style = BrainType.cardTitle, color = colors.t1)
        if (whenText.isNotBlank()) Text(whenText, style = BrainType.meta, color = colors.t2)
        if (ref.isNotBlank()) Text(ref, style = BrainType.meta, color = colors.t2)
        if (p.quote.isNotBlank()) Text(stringResource(Res.string.extract_quote, p.quote), style = BrainType.meta, color = colors.t3, maxLines = 2)
        when (p.status) {
            "accepted" -> Text(stringResource(Res.string.extract_done), style = BrainType.label, color = colors.aqua, modifier = Modifier.padding(top = Space.xs))
            "dismissed" -> Text(stringResource(Res.string.extract_dismissed), style = BrainType.label, color = colors.t3, modifier = Modifier.padding(top = Space.xs))
            else -> Row(Modifier.padding(top = Space.xs), horizontalArrangement = Arrangement.spacedBy(Space.xs), verticalAlignment = Alignment.CenterVertically) {
                Button(onClick = { ex.accept(p.id, if (p.kind == "payment") "task" else "") }, modifier = Modifier.heightIn(min = 48.dp)) {
                    Text(stringResource(when (p.kind) { "date" -> Res.string.extract_add_calendar; "task" -> Res.string.extract_add_task; "payment" -> Res.string.extract_add_payment_task; else -> Res.string.extract_add_commitment }))
                }
                if (p.kind == "payment" && p.due.isNotBlank()) TextButton(onClick = { ex.accept(p.id, "calendar") }, modifier = Modifier.heightIn(min = 48.dp)) {
                    Text(stringResource(Res.string.extract_add_payment_calendar), color = colors.t1)
                }
                TextButton(onClick = { ex.dismiss(p.id) }, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.action_dismiss), color = colors.t2) }
            }
        }
    }
}

/** The state of the order sent for one message, as one line (and, while it waits, a button to look again). Shown under the message and in the card. */
@Composable
internal fun FinanceOrderLine(finance: FinanceOrderSender, messageId: String) {
    val colors = BrainTheme.colors
    LaunchedEffect(finance, messageId) { finance.peek(messageId) }
    val ui = finance.state.collectAsState().value[messageId] ?: return
    Column(Modifier.fillMaxWidth().padding(top = Space.xs)) {
        when (ui) {
            FinanceOrderUi.Sending -> Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                CircularProgressIndicator(color = colors.t2, strokeWidth = 2.dp, modifier = Modifier.size(16.dp)); Text(stringResource(Res.string.fin_sending), style = BrainType.meta, color = colors.t2)
            }
            is FinanceOrderUi.Failed -> Text(stringResource(Res.string.fin_failed, ui.code), style = BrainType.meta, color = colors.rose)
            is FinanceOrderUi.Answer -> {
                if (ui.summary.isNotBlank() && ui.state in setOf("pending", "recorded", "rejected")) Text(ui.summary, style = BrainType.meta, color = colors.t1)
                val (text, tone) = when (ui.state) {
                    "pending" -> stringResource(Res.string.fin_pending) to colors.t2
                    "recorded" -> stringResource(Res.string.fin_recorded) to colors.aqua
                    "rejected" -> stringResource(Res.string.fin_rejected) to colors.rose
                    "duplicate" -> stringResource(Res.string.fin_duplicate) to colors.t2
                    "needs_info" -> stringResource(Res.string.fin_needs, ui.missing.joinToString(", ")) to colors.rose
                    "off" -> stringResource(Res.string.fin_off) to colors.t3
                    else -> stringResource(Res.string.fin_unavailable) to colors.t3
                }
                Text(text, style = BrainType.meta, color = tone)
                if (ui.state == "needs_info" && ui.choices.isNotEmpty()) Text(stringResource(Res.string.fin_choices, ui.choices.joinToString(", ")), style = BrainType.meta, color = colors.t3)
                if (ui.state == "pending") TextButton(onClick = { finance.refresh(messageId) }, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.fin_check), color = colors.t1) }
            }
        }
    }
}

/** «Send to the Finance agent» in the extract card, next to the proposals' buttons: one tap, then the state of that message. */
@Composable
internal fun FinanceOrderAction(finance: FinanceOrderSender, messageId: String) {
    val colors = BrainTheme.colors
    val ui = finance.state.collectAsState().value[messageId]
    Column(Modifier.fillMaxWidth().padding(horizontal = Space.margin, vertical = Space.xs)) {
        if (ui == null || ui is FinanceOrderUi.Failed || (ui is FinanceOrderUi.Answer && ui.state in setOf("rejected", "needs_info")))
            TextButton(onClick = { finance.send(messageId) }, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.fin_send), color = colors.t1) }
        FinanceOrderLine(finance, messageId)
    }
}
