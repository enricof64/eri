// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui

import androidx.compose.runtime.Composable

/** The system share sheet for a piece of text (an answer): `UIActivityViewController` on iOS, the chooser on Android. */
@Composable
expect fun rememberShareText(): (String) -> Unit
