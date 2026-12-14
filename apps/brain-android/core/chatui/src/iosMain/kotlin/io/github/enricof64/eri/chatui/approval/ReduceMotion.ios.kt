// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui.approval

import androidx.compose.runtime.Composable
import platform.UIKit.UIAccessibilityIsReduceMotionEnabled

@Composable
internal actual fun rememberReduceMotion(): Boolean = UIAccessibilityIsReduceMotionEnabled()
