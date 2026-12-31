// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui.offline

import io.github.enricof64.eri.ui.theme.Radii
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.CloudOff
import androidx.compose.material.icons.rounded.ErrorOutline
import androidx.compose.material.icons.rounded.Schedule
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chatui.ChatErrorTexts
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.shared.net.ChatErrorWhat
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/**
 * What the waiting messages' buttons ask of the host that draws them (SPEC §392): [ChatHost] on iOS, [ChatQueue] on Android.
 * One drawing for both, so «Send now», «Try again» and «Cancel» mean the same thing on either phone.
 */
interface PendingController {
    /** «Try again» on a message that failed. */
    fun retryPending(turnId: String)
    /** «Send now» on a message that waits: the queue tries at once instead of at its next backoff. */
    fun sendPendingNow()
    /** «Cancel»: the message leaves the queue and its text goes back to the composer. */
    fun cancelPending(turnId: String)
}

/** The one-line banner over a list or a chat that is the offline copy (SPEC §392). */
@Composable
fun OfflineBanner(text: String, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    Row(
        modifier.fillMaxWidth().padding(horizontal = Space.gutter, vertical = Space.xs).clip(RoundedCornerShape(Radii.iconTile)).background(c.s2)
            .padding(horizontal = Space.md, vertical = Space.sm),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(Icons.Rounded.CloudOff, null, Modifier.size(16.dp), tint = c.t3)
        Spacer(Modifier.size(Space.sm))
        Text(text, style = BrainType.bodySmall, color = c.t2)
    }
}

/** The state of one waiting message in words: what it is doing, or what failed, the likely cause and what to do. */
@Composable
private fun statusLine(m: PendingMessage, errs: ChatErrorTexts): String = when (m.state) {
    PendingState.FAILED -> errs.stored(m.errorKind, m.errorCode, ChatErrorWhat.SEND) ?: stringResource(Res.string.offline_failed)
    PendingState.SENDING -> stringResource(Res.string.offline_sending)
    else -> {
        val last = errs.stored(m.errorKind, m.errorCode, null)
        val base = stringResource(if (m.state == PendingState.VERIFY) Res.string.offline_sending else Res.string.offline_waiting)
        if (last == null) base else base + "\n" + stringResource(Res.string.offline_last_try, last)
    }
}

/** A message waiting to be sent, as a bubble in its chat: the text, its state, and Send now / Try again and Cancel. */
@Composable
fun PendingBubble(m: PendingMessage, errs: ChatErrorTexts, controller: PendingController, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val failed = m.state == PendingState.FAILED
    Column(modifier.fillMaxWidth().padding(horizontal = Space.gutter, vertical = Space.xs), horizontalAlignment = Alignment.End, verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Column(Modifier.widthIn(max = 320.dp).clip(RoundedCornerShape(Radii.tile)).background(c.s2).padding(horizontal = 14.dp, vertical = 10.dp)) {
            Text(m.text, style = BrainType.body, color = c.t2)
        }
        Row(Modifier.widthIn(max = 320.dp), verticalAlignment = Alignment.Top) {
            Icon(if (failed) Icons.Rounded.ErrorOutline else Icons.Rounded.Schedule, null, Modifier.size(14.dp).padding(top = 2.dp), tint = if (failed) c.rose else c.t3)
            Spacer(Modifier.size(Space.xs))
            Text(statusLine(m, errs), style = BrainType.meta, color = if (failed) c.rose else c.t3)
        }
        PendingActions(m, controller)
    }
}

@Composable
private fun PendingActions(m: PendingMessage, controller: PendingController) {
    val c = BrainTheme.colors
    if (m.state == PendingState.SENDING) return
    Row {
        if (m.state == PendingState.FAILED) TextButton(onClick = { controller.retryPending(m.turnId) }) { Text(stringResource(Res.string.offline_retry), color = c.t1) }
        else TextButton(onClick = { controller.sendPendingNow() }) { Text(stringResource(Res.string.offline_send_now), color = c.t1) }
        TextButton(onClick = { controller.cancelPending(m.turnId) }) { Text(stringResource(Res.string.offline_cancel), color = c.t3) }
    }
}

/** The waiting messages of the open chat after its messages, in a list that is not reversed (the shared conversation pane): oldest first. */
fun LazyListScope.pendingTailItems(pending: List<PendingMessage>, errs: ChatErrorTexts, controller: PendingController) {
    items(pending, key = { "pending-" + it.turnId }) { m -> PendingBubble(m, errs, controller) }
}

/** The waiting messages of every chat, over the list of chats: a chat started offline has no row to show them yet. */
@Composable
fun PendingListSection(pending: List<PendingMessage>, errs: ChatErrorTexts, controller: PendingController) {
    if (pending.isEmpty()) return
    val c = BrainTheme.colors
    Column(Modifier.fillMaxWidth().padding(horizontal = Space.gutter, vertical = Space.xs)) {
        Text(stringResource(Res.string.offline_list_title), style = BrainType.meta, color = c.t3)
        pending.take(LIST_ROWS).forEach { m ->
            Column(Modifier.fillMaxWidth().padding(vertical = Space.xs)) {
                Text(m.text, style = BrainType.body, color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis)
                Text(statusLine(m, errs), style = BrainType.meta, color = if (m.state == PendingState.FAILED) c.rose else c.t3)
                PendingActions(m, controller)
            }
        }
        if (pending.size > LIST_ROWS) Text(stringResource(Res.string.offline_list_more, pending.size - LIST_ROWS), style = BrainType.meta, color = c.t3)
    }
}

private const val LIST_ROWS = 3
