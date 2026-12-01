// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.ui

import androidx.compose.runtime.Composable
import androidx.compose.ui.platform.LocalConfiguration
import java.text.DecimalFormatSymbols
import java.util.Locale

@Composable
actual fun decimalComma(): Boolean {
    val locale = LocalConfiguration.current.locales[0] ?: Locale.ROOT
    return DecimalFormatSymbols.getInstance(locale).decimalSeparator == ','
}
