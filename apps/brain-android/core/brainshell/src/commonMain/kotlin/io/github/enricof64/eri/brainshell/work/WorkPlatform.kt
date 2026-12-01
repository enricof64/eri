// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.work

import androidx.compose.ui.window.DialogProperties
import kotlinx.datetime.LocalDate

/** «3 Dec» / «3 dic»: the short date of a due day, in the phone's language (Android: `d MMM`). */
expect fun workShortDate(date: LocalDate): String

/** «Thursday 26» / «giovedì 26»: the day of Oggi's kicker, in the phone's language (Android: `EEEE d`). */
expect fun workWeekdayDay(date: LocalDate): String

/** The properties of a Dialog that fills the screen: Android also draws behind the system bars (the content pads them itself). */
expect fun workFullScreenDialog(): DialogProperties
