package io.github.enricof64.eri.chat.ui

import android.widget.Toast
import androidx.compose.runtime.Composable
import androidx.compose.runtime.State
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.chat.conversation.GroupUi
import io.github.enricof64.eri.chatui.approval.ApprovalStrings
import io.github.enricof64.eri.chatui.approval.GroupActions
import io.github.enricof64.eri.chatui.approval.GroupResultCard
import io.github.enricof64.eri.chatui.approval.GroupedApprovalCard
import io.github.enricof64.eri.shared.model.ApprovalGroup
import kotlinx.coroutines.delay
import java.util.Locale
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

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
internal fun rememberApprovalClock(active: Boolean): State<Long> =
    produceState(System.currentTimeMillis(), active) {
        value = System.currentTimeMillis()
        while (active) { delay(5_000); value = System.currentTimeMillis() }
    }

@Composable
internal fun GroupedApproval(group: ApprovalGroup, ui: GroupUi, actions: GroupApprovalActions?) {
    val context = LocalContext.current
    val strings = remember { ApprovalStrings.forLanguage(Locale.getDefault().language) }
    val unlockTitle = stringResource(Res.string.code_unlock_title, group.title.ifBlank { strings.summaryPlain(group.cards.size) })
    val unlockSub = stringResource(R.string.approval_unlock_subtitle)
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
        onApprove = { ids -> unlockThen(context, unlockTitle, unlockSub, onNoLock = { Toast.makeText(context, noLock, Toast.LENGTH_LONG).show() }) { actions.onApprove(group, ids) } },
        onDenyAll = { actions.onDenyAll(group) },
        onDenyItem = { actions.onDenyItem(group, it) },
    ), Modifier)
}

@Composable
internal fun GroupedApprovalResult(groupId: String, ui: GroupUi, actions: GroupApprovalActions?) {
    val strings = remember { ApprovalStrings.forLanguage(Locale.getDefault().language) }
    GroupResultCard(ui, strings, GroupActions({}, {}, { _ -> }, {}, {}, onDismiss = { actions?.onDismiss?.invoke(groupId) }))
}
