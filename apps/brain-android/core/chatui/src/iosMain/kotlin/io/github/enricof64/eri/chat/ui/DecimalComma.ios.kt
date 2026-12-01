// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.ui

import androidx.compose.runtime.Composable
import io.github.enricof64.eri.chatui.resources.*
import org.jetbrains.compose.resources.stringResource

// Same rule as the ERI Code live screen (CodeLiveUi): the Italian text says "true".
@Composable
actual fun decimalComma(): Boolean = stringResource(Res.string.codeui_live_decimal_comma) == "true"
