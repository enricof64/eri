// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.components

import androidx.compose.runtime.Composable
import androidx.compose.foundation.layout.size
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Description
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.ui.unit.dp
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.toComposeImageBitmap

@Composable
actual fun FileBrowserBackHandler(enabled: Boolean, onBack: () -> Unit) = Unit

actual fun decodeFileImage(bytes: ByteArray): ImageBitmap? =
    runCatching { org.jetbrains.skia.Image.makeFromEncoded(bytes).toComposeImageBitmap() }.getOrNull()

@Composable
actual fun FileEntryGlyph(glyph: String) {
    val icon = when (glyph) {
        "\uD83D\uDCC1" -> Icons.Rounded.Folder          // 📁
        "\uD83D\uDCC4" -> Icons.Rounded.Description     // 📄
        "\uD83D\uDD12" -> Icons.Rounded.Lock            // 🔒
        else -> null
    }
    if (icon != null) androidx.compose.material3.Icon(icon, null, tint = io.github.enricof64.eri.ui.theme.BrainTheme.colors.t2, modifier = androidx.compose.ui.Modifier.size(22.dp))
    else androidx.compose.material3.Text(glyph, style = io.github.enricof64.eri.ui.theme.BrainType.body)
}
