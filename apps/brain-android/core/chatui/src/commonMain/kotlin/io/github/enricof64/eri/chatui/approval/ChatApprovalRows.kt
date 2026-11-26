package io.github.enricof64.eri.chatui.approval

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.State
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.produceState
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.conversation.ApprovalRow
import io.github.enricof64.eri.chat.ui.GroupApprovalActions
import io.github.enricof64.eri.chat.conversation.InlineApprovalsUi
import io.github.enricof64.eri.chat.ui.GroupedApproval
import io.github.enricof64.eri.chat.ui.GroupedApprovalResult
import io.github.enricof64.eri.chat.ui.InlineApprovalCard
import io.github.enricof64.eri.chat.ui.LocalUnlockThen
import io.github.enricof64.eri.chatui.ApprovalNotice
import io.github.enricof64.eri.chatui.ChatController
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
 * The approval cards under the conversation (SPEC §26.3, §312, SPEC 612): the cards are Android's, [InlineApprovalCard] for a
 * single request and [GroupedApproval] / [GroupedApprovalResult] for a group; this only hands them the controller. [LazyListScope]
 * items of the (reversed) message list. «Deny» is never gated; the approve unlocks once, through [ChatController.unlockThen]
 * (so a missing lock or a refusal still lands in [ApprovalNoticeLine]).
 */
fun LazyListScope.approvalItems(ui: InlineApprovalsUi, rows: List<ApprovalRow>, controller: ChatController) {
    val actions = GroupApprovalActions(
        onToggle = controller::toggleGroupItem,
        onSelectAll = controller::selectAllGroup,
        onApprove = { group, ids -> controller.decideGroupNow(group, approve = true, ids = ids) },
        onDenyAll = { group -> controller.decideGroupNow(group, approve = false) },
        onDenyItem = { group, id -> controller.decideGroupNow(group, approve = false, only = id) },
        onDismiss = controller::dismissGroup,
    )
    rows.forEach { row ->
        item(key = row.key) {
            Box(Modifier.padding(horizontal = 16.dp, vertical = 6.dp)) {
                CompositionLocalProvider(LocalUnlockThen provides { title, _, _, then -> controller.unlockThen(title, then) }) {
                    when (row) {
                        is ApprovalRow.Single -> InlineApprovalCard(
                            row.card, sending = row.card.id in ui.sending, error = ui.errors[row.card.id],
                            // no lock to ask on this host: the card says «approve on the phone»
                            onDecide = { approve: Boolean, remember: Boolean -> controller.decideCard(row.card, approve, remember) }.takeIf { controller.canApprove },
                            loadImage = controller::approvalImage,
                        )
                        is ApprovalRow.Group -> GroupedApproval(row.group, row.ui, actions.takeIf { controller.canApprove })
                        is ApprovalRow.Result -> GroupedApprovalResult(row.id, row.ui, actions)
                    }
                }
            }
        }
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
