// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.ui.window.DialogProperties

// usePlatformInsets = false: the dialog is not inset by the safe area, so its background reaches the screen edges.
internal actual fun filesFullScreenDialog(): DialogProperties = DialogProperties(usePlatformDefaultWidth = false, usePlatformInsets = false)
