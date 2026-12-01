// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.sections

import android.content.Context
import androidx.compose.runtime.Composable
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.AppContainer
import io.github.enricof64.eri.approvals.ApprovalsCore
import io.github.enricof64.eri.brainshell.sections.ApiInboxBackend
import io.github.enricof64.eri.brainshell.sections.NotificationsController
import io.github.enricof64.eri.chat.ChatHandoff
import io.github.enricof64.eri.container
import io.github.enricof64.eri.inbox.Inbox
import io.github.enricof64.eri.inbox.InboxPrefsStorage
import io.github.enricof64.eri.push.Notifier
import io.github.enricof64.eri.shared.model.ApprovalRequest
import io.github.enricof64.eri.shared.model.InboxCache
import io.github.enricof64.eri.shared.model.InboxNotification
import io.github.enricof64.eri.shared.nav.BrainRoute
import io.github.enricof64.eri.brainshell.sections.NotificationsScreen as SharedNotificationsScreen

/**
 * Notifiche is `:core:brainshell`'s `NotificationsScreen` (SPEC 603); this is Android's part: the view model that holds its controller
 * (over the app-wide [Inbox] and the copy of the page kept on the phone), and what opens a link or an approval.
 */
class NotificationsViewModel(app: AppContainer, ctx: Context) : SectionViewModel(app) {
    val controller = NotificationsController(
        ApiInboxBackend { repo.api() }, viewModelScope, Inbox.state, InboxCache(InboxPrefsStorage(ctx)),
        profileId = { app.profiles.state.value.active?.id },
    )

    init { controller.start() }

    override fun onProfileChanged() = controller.reset()

    /** Debug design gallery and the parity shots: fixed sample data, no server. */
    internal fun preview(
        list: List<InboxNotification>,
        approvals: List<ApprovalRequest> = emptyList(),
        offline: Boolean = false,
        nextBefore: Double? = null,
        expanded: Set<String> = emptySet(),
    ) = controller.preview(list, approvals, offline, nextBefore, expanded)
}

@Composable
fun NotificationsScreen() {
    val ctx = LocalContext.current
    val app = ctx.container
    val vm = viewModel { NotificationsViewModel(app, ctx.applicationContext) }
    SharedNotificationsScreen(
        vm.controller,
        onOpenLink = { n, link ->
            val route = BrainRoute.parse(link)
            // The briefing and the other conversations open in ERI Chat; without the app (or with an invalid id) the full text stays
            // here, open in place. Any other link goes to the system.
            if (route is BrainRoute.Chat) ChatHandoff.open(ctx, route.conversationId)
            else { runCatching { ctx.startActivity(Notifier.openIntent(ctx, link, n.id)) }; true }
        },
        onOpenApproval = { r -> runCatching { ctx.startActivity(ApprovalsCore.detailIntent(ctx, r.id, app.profiles.state.value.active?.id, r.nonce)) } },
    )
}
