// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.ui.theme.assistantLabel
import androidx.compose.runtime.Composable
import androidx.compose.runtime.State
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chatui.resources.*
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chat.conversation.GroupUi
import io.github.enricof64.eri.chatui.approval.ApprovalStrings
import io.github.enricof64.eri.chatui.approval.GroupActions
import io.github.enricof64.eri.chatui.approval.GroupResultCard
import io.github.enricof64.eri.chatui.approval.GroupedApprovalCard
import io.github.enricof64.eri.shared.model.ApprovalGroup
import kotlinx.coroutines.delay

/** SPEC §312: what the grouped approval card does on this screen; the approve is unlocked ONCE for the whole call, the deny never. */
class GroupApprovalActions(
    val onToggle: (groupId: String, id: String) -> Unit,
    val onSelectAll: (groupId: String, all: Boolean) -> Unit,
    val onApprove: (group: ApprovalGroup, ids: Set<String>) -> Unit,
    val onDenyAll: (group: ApprovalGroup) -> Unit,
    val onDenyItem: (group: ApprovalGroup, id: String) -> Unit,
    val onDismiss: (groupId: String) -> Unit,
)

/** Ticks the clock every few seconds while a card waits, so a group whose members expire stops being offered. */
@Composable
fun rememberApprovalClock(active: Boolean): State<Long> =
    produceState(kotlin.time.Clock.System.now().toEpochMilliseconds(), active) {
        value = kotlin.time.Clock.System.now().toEpochMilliseconds()
        while (active) { delay(5_000); value = kotlin.time.Clock.System.now().toEpochMilliseconds() }
    }

@Composable
fun GroupedApproval(group: ApprovalGroup, ui: GroupUi, actions: GroupApprovalActions?) {
    val unlockThen = rememberUnlockThen()
    val strings = remember { ApprovalStrings.forLanguage(deviceLanguage()) }
    val unlockTitle = stringResource(Res.string.code_unlock_title, group.title.ifBlank { strings.summaryPlain(group.cards.size) })
    val unlockSub = stringResource(Res.string.approval_unlock_subtitle, assistantLabel())
    val noLock = stringResource(Res.string.code_unlock_none)
    if (actions == null) {
        // no way to decide here: the members stay visible as read-only cards, never vanish
        androidx.compose.foundation.layout.Column(verticalArrangement = androidx.compose.foundation.layout.Arrangement.spacedBy(8.dp)) {
            group.cards.forEach { InlineApprovalCard(it, sending = false, error = null, onDecide = null) }
        }
        return
    }
    GroupedApprovalCard(group, ui, strings, GroupActions(
        onToggle = { actions.onToggle(group.id, it) },
        onSelectAll = { actions.onSelectAll(group.id, it) },
        // ONE unlock for the whole call
        onApprove = { ids -> unlockThen(unlockTitle, unlockSub, noLock) { actions.onApprove(group, ids) } },
        onDenyAll = { actions.onDenyAll(group) },
        onDenyItem = { actions.onDenyItem(group, it) },
    ), Modifier)
}

@Composable
fun GroupedApprovalResult(groupId: String, ui: GroupUi, actions: GroupApprovalActions?) {
    val strings = remember { ApprovalStrings.forLanguage(deviceLanguage()) }
    GroupResultCard(ui, strings, GroupActions({}, {}, { _ -> }, {}, {}, onDismiss = { actions?.onDismiss?.invoke(groupId) }))
}
