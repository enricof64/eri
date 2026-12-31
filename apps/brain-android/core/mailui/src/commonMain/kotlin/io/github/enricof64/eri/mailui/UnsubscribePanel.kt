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
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.mail.UnsubOffer
import io.github.enricof64.eri.mail.UnsubState
import io.github.enricof64.eri.mail.UnsubscribeController
import io.github.enricof64.eri.mailui.resources.*
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/**
 * «Unsubscribe» under a message whose own headers offer a way out. It shows the methods by name (the host a one-click would call, or the
 * address a note would go to; never a full link) and does nothing until the person taps ONE. A note is only a draft: read it, then send it.
 */
@Composable
internal fun UnsubscribePanel(ctl: UnsubscribeController, mailbox: String, messageId: String, canSend: Boolean) {
    val colors = BrainTheme.colors
    val st = ctl.state.collectAsState().value[messageId]
    if (st == null) {
        TextButton(onClick = { ctl.open(mailbox, messageId) }, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.unsub_open), color = colors.t2) }
        return
    }
    var late by remember(messageId) { mutableStateOf(false) }
    Column(Modifier.fillMaxWidth().padding(top = Space.sm).clip(RoundedCornerShape(Radii.field)).background(colors.s2).padding(Space.md), verticalArrangement = Arrangement.spacedBy(Space.xs)) {
        when (st) {
            UnsubState.Loading, UnsubState.Working -> Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                CircularProgressIndicator(color = colors.t2, strokeWidth = 2.dp, modifier = Modifier.size(18.dp)); Text(stringResource(Res.string.unsub_working), style = BrainType.meta, color = colors.t2)
            }
            is UnsubState.Offer -> OfferBody(st.offer, canSend, onRun = { ctl.run(messageId, it) })
            is UnsubState.Done -> Text(stringResource(resultText(st.status), st.host), style = BrainType.bodySmall, color = colors.t1)
            is UnsubState.Review, is UnsubState.Sending -> {
                val a = (st as? UnsubState.Review)?.answer ?: (st as UnsubState.Sending).answer
                Text(stringResource(Res.string.unsub_draft_to, a.card.to.joinToString(", ")), style = BrainType.bodySmall, color = colors.t1)
                Row(horizontalArrangement = Arrangement.spacedBy(Space.xs)) {
                    Button(onClick = { ctl.send(messageId) }, enabled = st is UnsubState.Review, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.unsub_send)) }
                    TextButton(onClick = { ctl.close(messageId) }, enabled = st is UnsubState.Review, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.action_dismiss), color = colors.t2) }
                }
            }
            is UnsubState.Sent -> {
                Text(stringResource(Res.string.unsub_sent, st.answer.card.to.joinToString(", ")), style = BrainType.bodySmall, color = colors.t1)
                if (late) Text(stringResource(Res.string.unsub_undo_late), style = BrainType.meta, color = colors.amber)
                Row { TextButton(onClick = { ctl.undo(messageId) { late = true } }, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.unsub_undo)) } }
            }
            is UnsubState.Failed -> Text(stringResource(failText(st.code), st.code), style = BrainType.bodySmall, color = colors.rose)
        }
        if (st !is UnsubState.Review && st !is UnsubState.Sending && st !is UnsubState.Loading && st !is UnsubState.Working) {
            TextButton(onClick = { ctl.close(messageId) }, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.action_close), color = colors.t2) }
        }
    }
}

@Composable
private fun OfferBody(o: UnsubOffer, canSend: Boolean, onRun: (String) -> Unit) {
    val colors = BrainTheme.colors
    val methods = o.methods.filter { it.method == "one_click" || (it.method == "mailto" && canSend) }
    methods.forEach { m ->
        if (m.method == "one_click") {
            OutlinedButton(onClick = { onRun("one_click") }, modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp)) { Text(stringResource(Res.string.unsub_one_click, m.host)) }
            Text(stringResource(Res.string.unsub_one_click_note), style = BrainType.meta, color = colors.t3)
        } else {
            OutlinedButton(onClick = { onRun("mailto") }, modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp)) { Text(stringResource(Res.string.unsub_mailto, m.to)) }
            Text(stringResource(Res.string.unsub_mailto_note), style = BrainType.meta, color = colors.t3)
        }
    }
    if (methods.isEmpty()) Text(if (o.linkOnly) stringResource(Res.string.unsub_link_only, o.host) else stringResource(Res.string.unsub_none), style = BrainType.bodySmall, color = colors.t1)
}

private fun resultText(status: String) = when (status) {
    "done" -> Res.string.unsub_result_done; "redirect" -> Res.string.unsub_result_redirect; "refused" -> Res.string.unsub_result_refused; else -> Res.string.unsub_result_error
}

private fun failText(code: String) = when (code.removePrefix("mail.")) {
    "unsubscribe_blocked", "unsubscribe_bad_url" -> Res.string.unsub_err_blocked
    "unsubscribe_unavailable", "unsubscribe_disabled" -> Res.string.unsub_err_unavailable
    else -> Res.string.unsub_err_generic
}
