// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.sections

import platform.Foundation.NSLocale
import platform.Foundation.NSNumber
import platform.Foundation.NSNumberFormatter
import platform.Foundation.NSNumberFormatterDecimalStyle
import platform.Foundation.NSNumberFormatterRoundHalfEven
import platform.Foundation.NSNumberFormatterRoundHalfUp
import platform.Foundation.currentLocale

actual fun formatDecimal(v: Double, fractionDigits: Int, grouping: Boolean): String {
    val f = NSNumberFormatter()
    f.numberStyle = NSNumberFormatterDecimalStyle
    f.locale = NSLocale.currentLocale
    f.usesGroupingSeparator = grouping
    f.minimumFractionDigits = fractionDigits.toULong()
    f.maximumFractionDigits = fractionDigits.toULong()
    // the same two roundings the Android calls have: half-even for sums, half-up for plain scores
    f.roundingMode = if (grouping) NSNumberFormatterRoundHalfEven else NSNumberFormatterRoundHalfUp
    return f.stringFromNumber(NSNumber(v)) ?: v.toString()
}
