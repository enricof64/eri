// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.ui

import androidx.compose.ui.graphics.Color

/**
 * A work project's colour as the server wrote it. Android reads it with `android.graphics.Color.parseColor` (`#RRGGBB`,
 * `#AARRGGBB` and the system's colour names), as the screen always did; iOS reads `#RRGGBB`.
 */
expect fun parseWorkColor(hex: String): Color?
