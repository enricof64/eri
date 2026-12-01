// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.code

import androidx.compose.runtime.Composable

/**
 * The app is in front: ERI Code follows a session's event stream only then. With `view=1` the server shows the approvals on screen instead of
 * pushing them, so a stream left open in the background would hide the push. Android reads the lifecycle (at least STARTED); iOS the
 * application's background / foreground notifications.
 */
@Composable
internal expect fun rememberAppInFront(): Boolean
