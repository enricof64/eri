// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.theme

import androidx.compose.ui.text.font.Font
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.platform.Font
import kotlinx.cinterop.ExperimentalForeignApi
import kotlinx.cinterop.addressOf
import kotlinx.cinterop.usePinned
import platform.Foundation.NSBundle
import platform.Foundation.NSData
import platform.Foundation.dataWithContentsOfFile
import platform.posix.memcpy

// Geist + Geist Mono (SIL OFL 1.1, assets/licenses/Geist-OFL.txt). The TTFs are the same files the Android build bundles
// (core/designsystem/src/androidMain/res/font); the Xcode project (apps/brain-ios) copies them into the app bundle and
// they are read once, at first use. A font missing from the bundle (another host app) falls back to the system family.
@OptIn(ExperimentalForeignApi::class)
private fun NSData.toBytes(): ByteArray = ByteArray(length.toInt()).also { out ->
    if (out.isNotEmpty()) out.usePinned { memcpy(it.addressOf(0), bytes, length) }
}

private fun bundled(name: String, weight: FontWeight): Font? {
    val path = NSBundle.mainBundle.pathForResource(name, "ttf") ?: return null
    val bytes = NSData.dataWithContentsOfFile(path)?.toBytes() ?: return null
    return Font(identity = name, data = bytes, weight = weight)
}

private fun family(fallback: FontFamily, vararg faces: Pair<String, FontWeight>): FontFamily {
    val fonts = faces.mapNotNull { (name, weight) -> bundled(name, weight) }
    return if (fonts.isEmpty()) fallback else FontFamily(fonts)
}

actual object BrainFonts {
    actual val Geist: FontFamily = family(
        FontFamily.SansSerif,
        "geist_light" to FontWeight.Light, "geist_regular" to FontWeight.Normal, "geist_medium" to FontWeight.Medium,
        "geist_semibold" to FontWeight.SemiBold, "geist_bold" to FontWeight.Bold,
    )
    actual val GeistMono: FontFamily = family(
        FontFamily.Monospace,
        "geist_mono_regular" to FontWeight.Normal, "geist_mono_medium" to FontWeight.Medium,
    )
}
