// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui

import androidx.compose.runtime.Composable

/** ERI Chat for Android reads aloud through the shared `SpeechOut` (SPEC §624); ERI Brain's chat has no read-aloud (a tap-to-stop toggle it never had), so this stays null. */
@Composable
actual fun rememberReadAloud(): ReadAloud? = null
