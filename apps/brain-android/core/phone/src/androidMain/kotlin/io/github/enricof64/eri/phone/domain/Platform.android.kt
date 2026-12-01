// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.domain

import kotlinx.datetime.DayOfWeek
import kotlinx.datetime.isoDayNumber
import java.text.Normalizer
import java.time.format.TextStyle
import java.util.Locale

internal actual fun foldAccents(s: String): String =
    Normalizer.normalize(s, Normalizer.Form.NFD).replace(Regex("\\p{M}+"), "").lowercase()

internal actual fun weekdayDisplayName(day: DayOfWeek, languageTag: String?): String =
    java.time.DayOfWeek.of(day.isoDayNumber).getDisplayName(TextStyle.FULL, languageTag?.let(Locale::forLanguageTag) ?: Locale.getDefault())
