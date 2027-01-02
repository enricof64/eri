// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.ui.window.DialogProperties

/**
 * Properties of a full-screen dialog: no platform margins, and the window reaches the screen edges so the page background fills the
 * area behind the status and navigation bars (no grey bands above and below). The content itself stays clear of the bars through
 * [screenInsets].
 */
internal expect fun filesFullScreenDialog(): DialogProperties
