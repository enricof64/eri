// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.iosnote

import platform.UIKit.UIActivityViewController

/** The system share sheet with the note's text (Android: ACTION_SEND). The title is already the note's first line. */
internal fun shareNoteText(@Suppress("UNUSED_PARAMETER") title: String, text: String) {
    val sheet = UIActivityViewController(activityItems = listOf(text), applicationActivities = null)
    topViewController()?.presentViewController(sheet, animated = true, completion = null)
}
