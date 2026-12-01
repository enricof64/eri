// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.domain

import kotlinx.datetime.DayOfWeek

/** NFD, marks removed, lowercase: the folding T9 matches names with. Android: java.text.Normalizer, as before. */
internal expect fun foldAccents(s: String): String

/**
 * The full weekday name for the recents' header («lunedì»), in the device language or in [languageTag] (a BCP-47 tag,
 * used by the tests). Android: java.time.DayOfWeek.getDisplayName, as before.
 */
internal expect fun weekdayDisplayName(day: DayOfWeek, languageTag: String? = null): String
