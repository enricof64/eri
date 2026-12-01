// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import android.content.Context
import io.github.enricof64.eri.chat.conversation.ClockTimerHost
import io.github.enricof64.eri.chat.conversation.ClockTimerPolicy
import io.github.enricof64.eri.chat.conversation.PendingClockTimer
import io.github.enricof64.eri.chat.data.PrefsPendingClockTimerStore
import io.github.enricof64.eri.chat.push.ChatNotifier

/** [ClockTimerHost] on the phone (SPEC §33.4): process state, preferences, the heads-up notification. */
class AndroidClockTimerHost(private val context: Context, profileId: String) : ClockTimerHost {
    override val store = PrefsPendingClockTimerStore(context, profileId)
    override fun appInForeground() = ClockTimer.appInForeground()
    override fun nowMs() = System.currentTimeMillis()
    override fun showReady(timer: PendingClockTimer) =
        ChatNotifier.showTimerReady(context, timer, ClockTimerPolicy.notificationTimeoutMs(timer, nowMs()))
    override fun cancelReady(timerId: String) = ChatNotifier.cancelTimerReady(context, timerId)
}
