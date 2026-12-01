// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui

/** "5 min ago", "yesterday"… in the device language; null when the time is unknown. [epochSeconds] is the server's `updated_at`. */
expect fun relativeAge(epochSeconds: Double): String?

/**
 * The same, spelled out as the system does it at minute resolution («5 minutes ago», «yesterday», not abbreviated):
 * the agent home page of the roster (SPEC 515). [epochSeconds] is a plain epoch time and 0 is shown as such (no null).
 */
expect fun relativeTimeSpan(epochSeconds: Double): String

/** «Mon, 5 Jan, 08:00»: weekday, date and time in the device's style, abbreviated (the preview of the next runs of a scheduled task). */
@androidx.compose.runtime.Composable
expect fun rememberDateTimeLabel(): (epochSeconds: Double) -> String
