package io.github.enricof64.eri.iosnote

import platform.UIKit.UIActivityViewController
import platform.UIKit.UIApplication
import platform.UIKit.UIViewController

/** The system share sheet with the note's text (Android: ACTION_SEND). The title is already the note's first line. */
internal fun shareNoteText(@Suppress("UNUSED_PARAMETER") title: String, text: String) {
    var top: UIViewController? = UIApplication.sharedApplication.keyWindow?.rootViewController
    while (top?.presentedViewController != null) top = top.presentedViewController
    val sheet = UIActivityViewController(activityItems = listOf(text), applicationActivities = null)
    top?.presentViewController(sheet, animated = true, completion = null)
}
