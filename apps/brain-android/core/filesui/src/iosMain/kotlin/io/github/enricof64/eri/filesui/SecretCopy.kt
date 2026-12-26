// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.text.AnnotatedString

@Composable
internal actual fun rememberSecretCopier(): (String) -> Unit {
    val clip = LocalClipboardManager.current
    return remember(clip) { { text -> clip.setText(AnnotatedString(text)) } }
}
