// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.ui

import androidx.compose.ui.graphics.Color

actual fun parseWorkColor(hex: String): Color? = runCatching { Color(android.graphics.Color.parseColor(hex)) }.getOrNull()
