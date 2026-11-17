package io.github.enricof64.eri.chatui.approval

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.State
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.produceState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.conversation.ApprovalRow
import io.github.enricof64.eri.chat.conversation.InlineApprovalsUi
import io.github.enricof64.eri.chatui.ApprovalNotice
import io.github.enricof64.eri.chatui.ChatController
import io.github.enricof64.eri.shared.model.ApprovalCard
import io.github.enricof64.eri.shared.model.ApprovalLogic
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.delay

private fun nowMillis(): Long = kotlin.time.Clock.System.now().toEpochMilliseconds()

/** A clock for the countdown and for the expiry of a group, ticking while a card waits. */
@Composable
internal fun rememberApprovalNow(active: Boolean): State<Long> = produceState(nowMillis(), active) {
    value = nowMillis()
    while (active) { delay(1_000); value = nowMillis() }
}

/**
 * The approval cards under the conversation (SPEC §26.3, §312): ONE card for a group of pending requests, single cards
 * for the rest. [LazyListScope] items of the (reversed) message list. «Deny» is never gated; the approve unlocks once.
 */
fun LazyListScope.approvalItems(ui: InlineApprovalsUi, rows: List<ApprovalRow>, controller: ChatController, strings: ApprovalStrings, nowMillis: Long) {
    rows.forEach { row ->
        item(key = row.key) {
            when (row) {
                is ApprovalRow.Single -> SingleApprovalCard(row.card, ui, controller, strings, nowMillis)
                is ApprovalRow.Group -> {
                    val unlock = strings.unlockReason(row.group.title.ifBlank { strings.summaryPlain(row.group.cards.size) })
                    GroupedApprovalCard(row.group, row.ui, strings, GroupActions(
                        onToggle = { controller.toggleGroupItem(row.group.id, it) },
                        onSelectAll = { controller.selectAllGroup(row.group.id, it) },
                        onApprove = { ids -> controller.decideGroup(row.group, approve = true, unlockTitle = unlock, ids = ids) },
                        onDenyAll = { controller.decideGroup(row.group, approve = false, unlockTitle = unlock) },
                        onDenyItem = { controller.decideGroup(row.group, approve = false, unlockTitle = unlock, only = it) },
                    ), Modifier.padding(horizontal = 16.dp, vertical = 6.dp))
                }
                is ApprovalRow.Result -> GroupResultCard(row.ui, strings,
                    GroupActions({}, {}, { _ -> }, {}, {}, onDismiss = { controller.dismissGroup(row.id) }), Modifier.padding(horizontal = 16.dp, vertical = 6.dp))
            }
        }
    }
}

/** A single approval card: what, who, the parameters, a countdown and «Approve» (after the unlock) / «Deny». */
@Composable
internal fun SingleApprovalCard(card: ApprovalCard, ui: InlineApprovalsUi, controller: ChatController, strings: ApprovalStrings, nowMillis: Long) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(16.dp)
    val sending = card.id in ui.sending
    val pending = ApprovalLogic.canDecide(card.status, card.expiresMillis, nowMillis)
    val title = card.title.ifBlank { card.text }
    Column(
        Modifier.padding(horizontal = 16.dp, vertical = 6.dp).fillMaxWidth().clip(shape).background(c.amberDeep)
            .border(BorderStroke(1.dp, c.amberContainer), shape).padding(14.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        Text(strings.cardLabel, style = BrainType.overline, color = c.amber)
        Text(title, style = BrainType.cardTitle, color = c.t1)
        if (card.paramsText.isNotBlank()) Text(card.paramsText, style = BrainType.mono, color = c.t1, modifier = Modifier.horizontalScroll(rememberScrollState()))
        when {
            pending && card.canApprove && controller.canApprove && card.nonce != null -> {
                Text(strings.expiresIn(ApprovalLogic.countdown(card.expiresMillis, nowMillis)), style = BrainType.bodySmall, color = c.t2)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    BrainButton(strings.approveOne, onClick = { controller.decideApproval(card, true, strings.unlockReason(title)) },
                        height = 40.dp, enabled = !sending, modifier = Modifier.weight(1f))
                    TextButton(onClick = { controller.decideApproval(card, false, "") }, enabled = !sending) { Text(strings.denyOne, color = c.t1) }
                }
            }
            pending -> Text(strings.onPhone, style = BrainType.body, color = c.t1)
            else -> Text(strings.cardState(if (card.status == "pending") "expired" else card.status), style = BrainType.body, color = c.t1)
        }
        ui.errors[card.id]?.let { Text(it, style = BrainType.bodySmall, color = c.rose) }
    }
}

/** The unlock's notice as one quiet line above the composer. */
@Composable
fun ApprovalNoticeLine(controller: ChatController, strings: ApprovalStrings) {
    val n by controller.approvalNotice.collectAsState()
    val c = BrainTheme.colors
    val text = when (n) { ApprovalNotice.NO_LOCK -> strings.noLock; ApprovalNotice.UNLOCK_FAILED -> strings.unlockFailed; null -> return }
    androidx.compose.runtime.LaunchedEffect(n) { delay(5_000); controller.dismissApprovalNotice() }
    Text(text, style = BrainType.bodySmall, color = c.rose, modifier = Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 6.dp))
}
