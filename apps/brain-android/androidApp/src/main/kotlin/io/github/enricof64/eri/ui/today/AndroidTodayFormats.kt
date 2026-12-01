// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.today

import androidx.compose.runtime.Composable
import io.github.enricof64.eri.today.TodayDayFormats
import io.github.enricof64.eri.brainshell.sections.Money
import io.github.enricof64.eri.brainshell.sections.fmt1
import java.time.LocalDate
import java.time.format.TextStyle

/**
 * Android's spelling of the dates and sums of Oggi: `java.time` and `NumberFormat` in the device locale, behind the
 * `TodayDayFormats` port of `:core:today` (SPEC 551). [ItFormat], [Money] and [fmt1] stay, ~12 other screens still call them;
 * they go to `kotlinx-datetime` with the step that moves `Format.kt`.
 */
object AndroidTodayFormats : TodayDayFormats {
    @Composable override fun shortWeekday(dateIso: String): String = runCatching {
        LocalDate.parse(dateIso).dayOfWeek
            .getDisplayName(TextStyle.SHORT, androidx.compose.ui.text.intl.Locale.current.platformLocale).replaceFirstChar { it.uppercase() }
    }.getOrDefault("")

    @Composable override fun relativeDay(iso: String?): String = ItFormat.relativeDay(iso)
    @Composable override fun money(v: Double): String = Money.eur(v)
    @Composable override fun signedMoney(v: Double): String = Money.signed(v)
    @Composable override fun signedPercent(p: Double): String = Money.pct(p)
    override fun score(v: Double?): String = fmt1(v)
    @Composable override fun journalDate(iso: String?): String? = ItFormat.relativeDay(iso).uppercase()

    override fun longDate(iso: String?): String = ItFormat.longDate(iso)
    override fun time(iso: String): String = ItFormat.time(iso)
    override fun isToday(iso: String): Boolean = ItFormat.isToday(iso)
}
