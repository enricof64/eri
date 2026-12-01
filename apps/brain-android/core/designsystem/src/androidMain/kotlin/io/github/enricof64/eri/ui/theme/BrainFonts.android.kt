// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.theme

import androidx.compose.ui.text.font.Font
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import io.github.enricof64.eri.core.designsystem.R

// Geist + Geist Mono, bundled (SIL OFL 1.1 — assets/licenses/Geist-OFL.txt)
actual object BrainFonts {
    actual val Geist = FontFamily(
        Font(R.font.geist_light, FontWeight.Light),
        Font(R.font.geist_regular, FontWeight.Normal),
        Font(R.font.geist_medium, FontWeight.Medium),
        Font(R.font.geist_semibold, FontWeight.SemiBold),
        Font(R.font.geist_bold, FontWeight.Bold),
    )
    actual val GeistMono = FontFamily(
        Font(R.font.geist_mono_regular, FontWeight.Normal),
        Font(R.font.geist_mono_medium, FontWeight.Medium),
    )
}
