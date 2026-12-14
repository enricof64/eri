// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui.approval

import androidx.compose.runtime.Composable

/** The OS asks for no motion (Android: animations removed; iOS: Reduce Motion). It forces the progress list's animations OFF (SPEC §312.5b). */
@Composable
internal expect fun rememberReduceMotion(): Boolean
