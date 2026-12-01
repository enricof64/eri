// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.push

import android.content.Context
import androidx.core.content.edit
import io.github.enricof64.eri.chat.chatContainer
import io.github.enricof64.eri.core.push.PushConfig
import io.github.enricof64.eri.core.push.PushController
import io.github.enricof64.eri.shared.push.PushApp

/**
 * ERI Chat's own UnifiedPush registration (SPEC §4.A.3): one instance per
 * profile, registered on the server with `app = "chat"`, so chat answers,
 * ERI Code and chat-originated approvals arrive HERE instead of in Second
 * Brain. The logic is shared (:core:push); only the first-run prompt is Chat's.
 */
object ChatPushManager : PushController({ ctx ->
    val app = ctx.chatContainer
    PushConfig(
        app = PushApp.CHAT, label = "ERI Chat", prefsName = "chat_push", logTag = "ChatPush",
        profiles = app.profiles, http = app.http, scope = app.appScope, deviceId = { app.deviceId },
    )
}) {
    /** Whether this profile has been prompted to enable push (2026-10-25). */
    fun isPrompted(ctx: Context, profileId: String): Boolean =
        prefs(ctx).getBoolean("push_prompted.$profileId", false)

    /** Mark this profile as prompted (shown the first-time push enable dialog). */
    fun markPrompted(ctx: Context, profileId: String) {
        prefs(ctx).edit { putBoolean("push_prompted.$profileId", true) }
    }
}
