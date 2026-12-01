// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.domain

import kotlinx.datetime.DayOfWeek

// iOS Telefono is not planned (no dialer role, no call log): these are explicit stubs so the module still compiles for
// the iOS targets. If an iOS app ever needs T9 or the recents header, replace them with Foundation's
// decomposedStringWithCanonicalMapping and NSDateFormatter.

internal actual fun foldAccents(s: String): String = s.lowercase()

internal actual fun weekdayDisplayName(day: DayOfWeek, languageTag: String?): String =
    day.name.lowercase().replaceFirstChar { it.uppercase() }
