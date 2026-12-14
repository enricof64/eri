// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import androidx.compose.ui.graphics.Color

// SPEC 515: to compile on a Mac.
actual fun parseWorkColor(hex: String): Color? = parseColor(hex)
