// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.components

import android.graphics.BitmapFactory
import androidx.activity.compose.BackHandler
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap

@Composable
actual fun FileBrowserBackHandler(enabled: Boolean, onBack: () -> Unit) = BackHandler(enabled = enabled, onBack = onBack)

actual fun decodeFileImage(bytes: ByteArray): ImageBitmap? = BitmapFactory.decodeByteArray(bytes, 0, bytes.size)?.asImageBitmap()

@Composable
actual fun FileEntryGlyph(glyph: String) {
    androidx.compose.material3.Text(glyph, style = io.github.enricof64.eri.ui.theme.BrainType.body)
}
