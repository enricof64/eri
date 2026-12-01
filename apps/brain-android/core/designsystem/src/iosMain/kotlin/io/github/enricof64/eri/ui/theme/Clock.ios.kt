// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.theme

import platform.Foundation.NSCalendar
import platform.Foundation.NSCalendarUnitHour
import platform.Foundation.NSDate

internal actual fun currentHourOfDay(): Int =
    NSCalendar.currentCalendar.component(NSCalendarUnitHour, fromDate = NSDate()).toInt()
