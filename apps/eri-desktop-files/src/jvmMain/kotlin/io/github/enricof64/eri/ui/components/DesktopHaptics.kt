// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.components

import androidx.compose.runtime.Composable

/** A Mac has no haptic motor: the shared design system's haptics do nothing here. */
@Composable
internal actual fun rememberHapticPerformer(): (BrainHapticKind) -> Unit = { }
