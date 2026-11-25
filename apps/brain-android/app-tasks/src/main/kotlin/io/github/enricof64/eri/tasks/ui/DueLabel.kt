package io.github.enricof64.eri.tasks.ui

import androidx.compose.runtime.Composable
import io.github.enricof64.eri.tasks.domain.Due
import io.github.enricof64.eri.tasks.domain.DueValue
import io.github.enricof64.eri.tasks.screens.dueText
import kotlinx.datetime.TimeZone
import kotlinx.datetime.toKotlinLocalDate
import kotlinx.datetime.toKotlinTimeZone

/** «Fri 16 Oct 18:00», «Today 18:00», «Tomorrow»: the shared wording ([dueText]) for the editor's `java.time` due. */
@Composable
fun dueLabel(d: Due): String {
    val zone = (d as? Due.At)?.at?.zone?.toKotlinTimeZone() ?: TimeZone.currentSystemDefault()
    val v = if (d is Due.At) DueValue(d.date.toKotlinLocalDate(), kotlinx.datetime.LocalTime(d.at.hour, d.at.minute), zone) else DueValue(d.date.toKotlinLocalDate(), null, zone)
    return dueText(v, io.github.enricof64.eri.tasks.screens.systemToday())
}
