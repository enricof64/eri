// SPDX-License-Identifier: AGPL-3.0-only
@file:OptIn(kotlinx.cinterop.ExperimentalForeignApi::class, kotlinx.cinterop.BetaInteropApi::class)

package io.github.enricof64.eri.shared.share

import platform.Foundation.NSFileManager
import platform.Foundation.NSNotificationCenter
import platform.Foundation.NSString
import platform.Foundation.NSUTF8StringEncoding
import platform.Foundation.create
import platform.Foundation.writeToFile

/**
 * The app's half of the iOS widgets (SPEC §471): the snapshot a widget shows is a JSON file in the App Group (`Widgets/<file>`), written
 * atomically. WidgetKit's `WidgetCenter` is Swift-only, so Kotlin cannot ask for a reload itself: it posts [CHANGED] and the Swift host
 * (`WidgetBridge`, apps/brain-ios/Shared) reloads the timelines. Without an App Group both are no-ops.
 */
object AppGroupWidgets {
    const val CHANGED = "io.github.enricof64.eri.widgets.changed"

    private fun dir(): String? = AppGroup.containerPath()?.let { "$it/Widgets" }

    fun write(file: String, json: String) {
        val d = dir() ?: return
        NSFileManager.defaultManager.createDirectoryAtPath(d, withIntermediateDirectories = true, attributes = null, error = null)
        NSString.create(string = json).writeToFile("$d/$file", atomically = true, encoding = NSUTF8StringEncoding, error = null)
        NSNotificationCenter.defaultCenter.postNotificationName(CHANGED, `object` = null)
    }

    /** Signed out: the widget must not keep showing the last person's titles. */
    fun clear(file: String) {
        val d = dir() ?: return
        NSFileManager.defaultManager.removeItemAtPath("$d/$file", error = null)
        NSNotificationCenter.defaultCenter.postNotificationName(CHANGED, `object` = null)
    }
}
