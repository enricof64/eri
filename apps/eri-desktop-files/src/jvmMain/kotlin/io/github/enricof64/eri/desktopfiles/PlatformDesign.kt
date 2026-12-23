// SPDX-License-Identifier: MPL-2.0
// :core:designsystem on the Mac. The voice orb is not part of ERI Files: its platform pieces are inert here.
package io.github.enricof64.eri.ui.components

import androidx.compose.foundation.layout.size
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Description
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.toComposeImageBitmap
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType

/** A window has no back button; the screens have their own "up" and "close". */
@Composable
actual fun FileBrowserBackHandler(enabled: Boolean, onBack: () -> Unit) = Unit

actual fun decodeFileImage(bytes: ByteArray): ImageBitmap? =
    runCatching { org.jetbrains.skia.Image.makeFromEncoded(bytes).toComposeImageBitmap() }.getOrNull()

/** Skia has no colour-emoji font here: the three emoji of the browser are drawn as vector icons. */
@Composable
actual fun FileEntryGlyph(glyph: String) {
    val icon = when (glyph) {
        "📁" -> Icons.Rounded.Folder
        "📄" -> Icons.Rounded.Description
        "🔒" -> Icons.Rounded.Lock
        else -> null
    }
    if (icon != null) Icon(icon, null, tint = BrainTheme.colors.t2, modifier = Modifier.size(22.dp))
    else Text(glyph, style = BrainType.body)
}

actual fun reducedMotion(): Boolean = false

@Composable
internal actual fun rememberScreenVisible(): Boolean = true

@Composable
internal actual fun rememberPowerSaver(visible: Boolean): Boolean = false

@Composable
internal actual fun rememberHapticTick(): () -> Unit = {}

@Composable
internal actual fun rememberLongPressTick(): () -> Unit = {}

internal actual class OrbPainter actual constructor() {
    actual fun draw(scope: DrawScope, v: VoiceVisuals, style: OrbStyle, dark: Boolean) = Unit
}
