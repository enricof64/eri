// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.runtime.Composable
import io.github.enricof64.eri.filesui.resources.*
import org.jetbrains.compose.resources.stringArrayResource

/** A date for a person, never ISO: `26 Dec 2026` / `26 dic 2026`. Month names come from the string resources, so the language follows the app. */
@Composable
internal fun dateText(sec: Long): String = FilesFormat.label(sec, stringArrayResource(Res.array.months_short))

/** `1.5 MB · 26 Dec 2026`: size and date of a file in one compact, always-the-same form. */
@Composable
internal fun fileSummary(bytes: Long, sec: Long): String = FilesFormat.rowSummary(bytes, sec, stringArrayResource(Res.array.months_short))
