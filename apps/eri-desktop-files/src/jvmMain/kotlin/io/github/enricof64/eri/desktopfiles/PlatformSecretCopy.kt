// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import java.awt.Toolkit
import java.awt.datatransfer.StringSelection

/** An ordinary copy: the Mac has no "sensitive clip" flag; the system clipboard is what the person pastes from. */
@Composable
internal actual fun rememberSecretCopier(): (String) -> Unit = remember {
    { text: String -> runCatching { Toolkit.getDefaultToolkit().systemClipboard.setContents(StringSelection(text), null) } }
}
