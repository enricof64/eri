// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.domain

import kotlinx.datetime.DayOfWeek
import platform.Foundation.NSString
import platform.Foundation.create
import platform.Foundation.decomposedStringWithCanonicalMapping

// iOS Telefono is not planned (no dialer role, no call log), so the weekday name below stays a stub. The accent folding is
// real (NFD through Foundation, combining marks removed) so the shared T9 tests hold on iOS as they do on Android.

internal actual fun foldAccents(s: String): String =
    NSString.create(string = s).decomposedStringWithCanonicalMapping
        .filter { it.code !in 0x0300..0x036F }
        .lowercase()

internal actual fun weekdayDisplayName(day: DayOfWeek, languageTag: String?): String =
    day.name.lowercase().replaceFirstChar { it.uppercase() }
