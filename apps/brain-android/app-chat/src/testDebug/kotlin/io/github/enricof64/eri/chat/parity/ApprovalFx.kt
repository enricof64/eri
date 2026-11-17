package io.github.enricof64.eri.chat.parity

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.conversation.GroupUi
import io.github.enricof64.eri.chatui.FixtureChatBackend
import io.github.enricof64.eri.chatui.approval.ApprovalStrings
import io.github.enricof64.eri.chatui.approval.GroupActions
import io.github.enricof64.eri.chatui.approval.GroupedApprovalCard
import io.github.enricof64.eri.shared.model.ApprovalGroup
import io.github.enricof64.eri.shared.model.ApprovalGroups
import io.github.enricof64.eri.shared.model.GroupSelection

/** The grouped approval card on the shared fixture data (SPEC §312). */
object ApprovalFx {
    @Composable
    fun group(lang: String, open: Boolean) {
        val cards = FixtureChatBackend.FIXTURE_APPROVAL_CARDS
        val sel = ApprovalGroups.sync(GroupSelection(), cards)
        Box(Modifier.fillMaxSize().padding(16.dp)) {
            GroupedApprovalCard(
                ApprovalGroup(cards.first().groupId!!, cards.first().groupTitle.orEmpty(), cards),
                GroupUi(selection = sel), ApprovalStrings.forLanguage(lang),
                GroupActions({}, {}, { _ -> }, {}, {}), startOpen = open,
            )
        }
    }
}
