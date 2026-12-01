// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.platform

import androidx.compose.runtime.Composable
import kotlin.time.Clock
import org.jetbrains.compose.resources.StringResource

// What the shared screens need from the platform, and nothing else. Android: androidMain; iOS: iosMain.

/** Short message at the bottom of the screen (Android Toast; an alert on iOS). */
@Composable
expect fun rememberToaster(): (String) -> Unit

/** Reads the plain text on the clipboard (null = empty or not text). */
@Composable
expect fun rememberClipboardReader(): suspend () -> String?

/** «2 minutes ago», in the person's language. */
expect fun relativeTimeText(thenMillis: Long, nowMillis: Long): String

/** The one-line note under the sign-in form: where the token is kept on THIS platform. */
expect val tokenStorageNoteRes: StringResource

fun nowMillis(): Long = Clock.System.now().toEpochMilliseconds()
