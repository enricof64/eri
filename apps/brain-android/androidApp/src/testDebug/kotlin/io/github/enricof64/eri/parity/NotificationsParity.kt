// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.parity

import io.github.enricof64.eri.inbox.Inbox
import io.github.enricof64.eri.shared.model.ApprovalRequest
import io.github.enricof64.eri.shared.model.InboxNotification
import io.github.enricof64.eri.ui.sections.NotificationsViewModel
import java.time.LocalDate
import java.time.ZoneId

/**
 * The states of Notifiche (SPEC 603) on invented data. The times are fixed hours of the local day (not «now minus an hour»), so two
 * runs on the same day draw the same clock column. Android's view model keeps its name and `preview` signature across the move, so this
 * file is the same before and after.
 */
object NotificationsFx {
    private fun at(daysAgo: Long, hour: Int, minute: Int): Double =
        LocalDate.now().minusDays(daysAgo).atTime(hour, minute).atZone(ZoneId.systemDefault()).toEpochSecond().toDouble()

    private val longBody = "A quiet day: one meeting at ten, the dentist at half past four, two tasks that are due. " +
        "The forecast says sun until the evening and a little rain after nine; the library books are due on Thursday, " +
        "and Sam wrote about Friday."

    fun list() = listOf(
        InboxNotification("n1", "briefing", "Morning brief", "A quiet day: one meeting, two tasks.", createdAt = at(0, 8, 5)),
        InboxNotification("n2", "reminder", "Water the plants", "You asked to be reminded this evening.", createdAt = at(0, 7, 30)),
        InboxNotification("n3", "alert", "Backup finished with a warning", "One folder was skipped.", createdAt = at(1, 22, 40)),
        InboxNotification("n4", "message", "New message from Sam", "Are we still on for Friday?", createdAt = at(2, 18, 15), read = true),
    )

    private fun expandedList() = listOf(
        InboxNotification("n1", "briefing", "Morning brief", longBody, createdAt = at(0, 8, 5)),
        InboxNotification("n2", "alert", "Backup could not be delivered", "Nobody was told: no channel was up.", createdAt = at(0, 7, 30), status = "undelivered"),
        InboxNotification("n3", "job", "Nightly jobs done", "All 14 jobs finished.", createdAt = at(1, 4, 10), read = true),
    )

    private fun approvals() = listOf(
        ApprovalRequest("a1", verb = "restart", arg = "nextcloud", text = "restart the container nextcloud", requester = "ERI", expires = System.currentTimeMillis() / 1000.0 + 3000, nonce = "n0nce"),
    )

    fun apply(vm: NotificationsViewModel, state: String) {
        val list = if (state == "expanded") expandedList() else list()
        Inbox.setUnread(if (state == "empty") 0 else list.count { !it.read })
        when (state) {
            "approvals" -> vm.preview(list, approvals = approvals())
            "empty" -> vm.preview(emptyList())
            "offline" -> vm.preview(list, offline = true)
            "more" -> vm.preview(list, nextBefore = at(3, 9, 0))
            "expanded" -> vm.preview(list, expanded = setOf("n1"))
            else -> vm.preview(list)
        }
    }
}
