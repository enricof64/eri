package io.github.enricof64.eri.tasks.screens

import io.github.enricof64.eri.tasks.ui.TasksEnv
import io.github.enricof64.eri.tasks.ui.TasksModel
import io.github.enricof64.eri.tasks.ui.TasksState
import io.github.enricof64.eri.tasks.ui.TasksDev
import androidx.compose.runtime.Composable
import io.github.enricof64.eri.tasks.domain.BoardRow
import io.github.enricof64.eri.tasks.domain.DueValue
import io.github.enricof64.eri.tasks.resources.Res
import io.github.enricof64.eri.tasks.resources.*
import kotlinx.datetime.DateTimeUnit
import kotlinx.datetime.LocalDate
import kotlinx.datetime.number
import kotlinx.datetime.plus
import org.jetbrains.compose.resources.stringArrayResource
import org.jetbrains.compose.resources.stringResource

// Day and time wording shared by the list, the sheet, the editor and the quick-add chips. The weekday and month names are
// resources (the shared module has no platform locale API): English and Italian, in the order of kotlinx-datetime.

/** «Tue 13 Oct» in the phone's language. */
@Composable
internal fun dayLabel(d: LocalDate): String {
    val wd = stringArrayResource(Res.array.weekdays_short)
    val mo = stringArrayResource(Res.array.months_short)
    return "${wd[d.dayOfWeek.ordinal]} ${d.day} ${mo[d.month.number - 1]}"
}

/** «Monday 16 November», «Lunedì 16 novembre»: the long date of the Today subtitle (as Android's `EEEE d MMMM`, capitalised). */
@Composable
internal fun longDate(d: LocalDate): String {
    val wd = stringArrayResource(Res.array.weekdays_long)
    val mo = stringArrayResource(Res.array.months_long)
    return "${wd[d.dayOfWeek.ordinal].replaceFirstChar { it.uppercase() }} ${d.day} ${mo[d.month.number - 1]}"
}

/** «Today», «Tomorrow», «Day after tomorrow», else «Fri 20 Nov» (the quick-add chip and the sheet). */
@Composable
internal fun dayChip(d: LocalDate, today: LocalDate): String = when (d) {
    today -> stringResource(Res.string.due_today)
    today.plus(1, DateTimeUnit.DAY) -> stringResource(Res.string.header_tomorrow)
    today.plus(2, DateTimeUnit.DAY) -> stringResource(Res.string.day_after_tomorrow)
    else -> dayLabel(d)
}

internal fun hhmm(h: Int, m: Int) = "${if (h < 10) "0" else ""}$h:${if (m < 10) "0" else ""}$m"

/** «Fri 16 Oct 18:00», «Today 18:00», «Tomorrow», the due of a row or of the editor. */
@Composable
internal fun dueText(d: DueValue, today: LocalDate): String {
    val day = when (d.date) {
        today -> stringResource(Res.string.due_today)
        today.plus(1, DateTimeUnit.DAY) -> stringResource(Res.string.due_tomorrow)
        else -> dayLabel(d.date)
    }
    val t = d.time ?: return day
    return stringResource(Res.string.due_at, day, hhmm(t.hour, t.minute))
}

/** The overline of a group: «LATE», «TODAY», «TOMORROW», «WEDNESDAY 18», «LATER». */
@Composable
internal fun headerTitle(h: BoardRow.Header, today: LocalDate): String = when {
    h.kind == BoardRow.Kind.OVERDUE -> stringResource(Res.string.header_overdue)
    h.kind == BoardRow.Kind.LATER -> stringResource(Res.string.header_later)
    h.day == today -> stringResource(Res.string.header_today)
    h.day == today.plus(1, DateTimeUnit.DAY) -> stringResource(Res.string.header_tomorrow)
    h.day != null -> {
        val d = h.day!!
        val wd = stringArrayResource(Res.array.weekdays_long)
        val mo = stringArrayResource(Res.array.months_short)
        wd[d.dayOfWeek.ordinal] + " " + d.day + (if (d.year != today.year || d.month != today.month) " " + mo[d.month.number - 1] else "")
    }
    else -> ""
}

/** Italian when the app's strings are (the weekday resource is the cheapest probe that needs no platform API). */
@Composable
internal fun isItalian(): Boolean = stringArrayResource(Res.array.weekdays_short).firstOrNull() == "lun"
