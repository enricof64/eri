// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.theme

import androidx.compose.ui.text.font.FontFamily
import java.time.LocalTime

// The Geist files are not bundled in the Mac app yet: the system font stands in (same metrics classes, no layout code depends on them).
actual object BrainFonts {
    actual val Geist: FontFamily = FontFamily.SansSerif
    actual val GeistMono: FontFamily = FontFamily.Monospace
}

internal actual fun currentHourOfDay(): Int = LocalTime.now().hour
