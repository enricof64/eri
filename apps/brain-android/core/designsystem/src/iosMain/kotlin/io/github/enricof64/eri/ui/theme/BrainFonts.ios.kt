package io.github.enricof64.eri.ui.theme

import androidx.compose.ui.text.font.FontFamily

// TODO(ios): load the Geist TTFs from the app bundle (bytes at start-up); until then the system fonts.
actual object BrainFonts {
    actual val Geist: FontFamily = FontFamily.SansSerif
    actual val GeistMono: FontFamily = FontFamily.Monospace
}
