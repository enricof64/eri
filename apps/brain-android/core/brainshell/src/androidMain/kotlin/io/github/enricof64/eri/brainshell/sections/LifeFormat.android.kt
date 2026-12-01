// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.sections

import java.text.NumberFormat
import java.util.Locale

actual fun formatDecimal(v: Double, fractionDigits: Int, grouping: Boolean): String =
    if (grouping) {
        NumberFormat.getNumberInstance(Locale.getDefault()).apply {
            maximumFractionDigits = fractionDigits
            minimumFractionDigits = fractionDigits
        }.format(v)
    } else {
        String.format(Locale.getDefault(), "%.${fractionDigits}f", v)
    }
