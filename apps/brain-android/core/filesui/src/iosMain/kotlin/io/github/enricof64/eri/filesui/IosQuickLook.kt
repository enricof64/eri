// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import kotlinx.cinterop.BetaInteropApi
import kotlinx.cinterop.ExperimentalForeignApi
import platform.Foundation.NSURL
import platform.QuickLook.QLPreviewController
import platform.QuickLook.QLPreviewControllerDataSourceProtocol
import platform.QuickLook.QLPreviewItemProtocol
import platform.UIKit.UIActivityViewController
import platform.darwin.NSInteger
import platform.darwin.NSObject

/**
 * "Open with" on iOS is Quick Look: the system previewer shows what the app does not draw itself (audio, video, Office documents,
 * archives, pictures the app cannot decode) and carries its own share button. [share] opens the share sheet with the local file.
 * Both present from the top view controller; a call before any window exists does nothing.
 */
@OptIn(ExperimentalForeignApi::class, BetaInteropApi::class)
internal object IosQuickLook {
    /** The controller keeps its data source weakly: the one on screen is held here until the next call. */
    private var current: Source? = null

    fun preview(path: String, title: String) {
        val top = IosFiles.topViewController() ?: return
        val src = Source(Item(NSURL.fileURLWithPath(path), title)).also { current = it }
        val ql = QLPreviewController()
        ql.dataSource = src
        top.presentViewController(ql, animated = true, completion = null)
    }

    fun share(path: String) {
        val top = IosFiles.topViewController() ?: return
        val sheet = UIActivityViewController(activityItems = listOf(NSURL.fileURLWithPath(path)), applicationActivities = null)
        top.presentViewController(sheet, animated = true, completion = null)
    }

    private class Item(private val url: NSURL, private val title: String) : NSObject(), QLPreviewItemProtocol {
        override fun previewItemURL(): NSURL? = url
        override fun previewItemTitle(): String? = title
    }

    private class Source(private val item: Item) : NSObject(), QLPreviewControllerDataSourceProtocol {
        override fun numberOfPreviewItemsInPreviewController(controller: QLPreviewController): NSInteger = 1
        override fun previewController(controller: QLPreviewController, previewItemAtIndex: NSInteger): QLPreviewItemProtocol = item
    }
}
