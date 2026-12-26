// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import android.content.ClipData
import android.content.ClipDescription
import android.content.ClipboardManager
import android.content.Context
import android.os.Build
import android.os.PersistableBundle
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.platform.LocalContext

/** Copies [text] flagged as sensitive (Android 13+ hides it from the copy preview). */
internal fun copySecretToClipboard(context: Context, label: String, text: String) {
    val clip = ClipData.newPlainText(label, text)
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
        clip.description.extras = PersistableBundle().apply { putBoolean(ClipDescription.EXTRA_IS_SENSITIVE, true) }
    }
    context.getSystemService(ClipboardManager::class.java)?.setPrimaryClip(clip)
}

@Composable
internal actual fun rememberSecretCopier(): (String) -> Unit {
    val context = LocalContext.current
    return remember(context) { { text -> copySecretToClipboard(context, "secret", text) } }
}
