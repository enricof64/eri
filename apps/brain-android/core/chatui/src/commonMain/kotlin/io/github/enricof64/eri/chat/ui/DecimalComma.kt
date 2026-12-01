// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.ui

import androidx.compose.runtime.Composable

/** The user's locale writes decimals with a comma (0,012). Android reads the device locale; iOS reads the shared `codeui_live_decimal_comma` text. */
@Composable
expect fun decimalComma(): Boolean
