// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.brainshell.work

import androidx.compose.ui.window.DialogProperties
import kotlinx.datetime.LocalDate
import java.time.format.DateTimeFormatter

actual fun workShortDate(date: LocalDate): String =
    java.time.LocalDate.parse(date.toString()).format(DateTimeFormatter.ofPattern("d MMM"))

actual fun workWeekdayDay(date: LocalDate): String =
    java.time.LocalDate.parse(date.toString()).format(DateTimeFormatter.ofPattern("EEEE d"))

actual fun workFullScreenDialog(): DialogProperties = DialogProperties(usePlatformDefaultWidth = false, decorFitsSystemWindows = false)
