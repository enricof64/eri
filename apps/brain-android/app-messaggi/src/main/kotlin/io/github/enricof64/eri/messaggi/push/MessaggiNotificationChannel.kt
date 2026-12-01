// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.push

import io.github.enricof64.eri.core.push.AppNotifications
import io.github.enricof64.eri.shared.push.ChannelImportance

/** The one Android notification channel ERI Messaggi needs so far: a new WhatsApp/SMS/RCS
 * message — HIGH, like the other apps' "someone answered" channels, since this is something a
 * human is waiting for. A future channel (e.g. delivery/bridge errors) gets its own id here,
 * never reusing this one for something quieter (Android never lets an app lower a channel's
 * importance again once a user has seen it). */
object MessaggiNotificationChannel {
    const val ID = "messaggi_v1"

    fun definition(): AppNotifications.Channel = AppNotifications.Channel(
        id = ID,
        name = "Messaggi",
        description = "Nuovi messaggi WhatsApp e SMS/RCS",
        importance = ChannelImportance.HIGH,
    )
}
