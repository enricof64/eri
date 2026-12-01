// SPDX-License-Identifier: AGPL-3.0-only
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
import io.github.enricof64.eri.chatui.ChatHost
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

/** The unlock's notice as one quiet line above the composer. */
@Composable
fun ApprovalNoticeLine(controller: ChatHost, strings: ApprovalStrings) {
    val n by controller.approvalNotice.collectAsState()
    val c = BrainTheme.colors
    val text = when (n) { ApprovalNotice.NO_LOCK -> strings.noLock; ApprovalNotice.UNLOCK_FAILED -> strings.unlockFailed; null -> return }
    androidx.compose.runtime.LaunchedEffect(n) { delay(5_000); controller.dismissApprovalNotice() }
    Text(text, style = BrainType.bodySmall, color = c.rose, modifier = Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 6.dp))
}
