// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.ios.artifacts

import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import io.github.enricof64.eri.chatui.artifacts.ArtifactPlatform
import io.github.enricof64.eri.chatui.artifacts.ArtifactSurfaceSpec
import kotlinx.cinterop.ExperimentalForeignApi
import kotlinx.cinterop.addressOf
import kotlinx.cinterop.usePinned
import platform.Foundation.NSData
import platform.Foundation.NSFileManager
import platform.Foundation.NSTemporaryDirectory
import platform.Foundation.NSURL
import platform.Foundation.NSUUID
import platform.Foundation.create
import platform.Foundation.writeToURL
import platform.UIKit.UIActivityViewController
import platform.UIKit.UIApplication
import platform.UIKit.UINavigationController
import platform.UIKit.UITabBarController
import platform.UIKit.UIViewController
import platform.UIKit.UIWindow
import platform.UIKit.UIWindowScene
import platform.UIKit.popoverPresentationController

/** iOS side of the artifacts feature: the WKWebView preview and the share sheet for a file. */
class IosArtifactPlatform : ArtifactPlatform {
    @Composable
    override fun Surface(spec: ArtifactSurfaceSpec, modifier: Modifier) = IosArtifactWebView(spec, modifier)

    @OptIn(ExperimentalForeignApi::class)
    override fun shareFile(name: String, mime: String, bytes: ByteArray) {
        val top = topViewController() ?: return
        // one fresh folder per share, removed when the sheet closes; the name is already a single safe path segment
        val dir = NSTemporaryDirectory() + "artifact-share/" + NSUUID().UUIDString + "/"
        val fm = NSFileManager.defaultManager
        fm.createDirectoryAtPath(dir, withIntermediateDirectories = true, attributes = null, error = null)
        val url = NSURL.fileURLWithPath(dir + name)
        val data = if (bytes.isEmpty()) NSData() else bytes.usePinned { NSData.create(bytes = it.addressOf(0), length = bytes.size.toULong()) }
        if (!data.writeToURL(url, atomically = true)) return
        val sheet = UIActivityViewController(activityItems = listOf(url), applicationActivities = null)
        sheet.completionWithItemsHandler = { _, _, _, _ -> fm.removeItemAtPath(dir, error = null) }
        // iPad needs an anchor for the popover; the middle of the screen is fine for a share sheet
        sheet.popoverPresentationController?.sourceView = top.view
        top.presentViewController(sheet, animated = true, completion = null)
    }
}

private fun topViewController(): UIViewController? {
    val window: UIWindow? = UIApplication.sharedApplication.connectedScenes
        .filterIsInstance<UIWindowScene>().flatMap { it.windows.filterIsInstance<UIWindow>() }.firstOrNull { it.isKeyWindow() }
    var vc = window?.rootViewController
    while (true) {
        vc = when {
            vc?.presentedViewController != null -> vc.presentedViewController
            vc is UINavigationController -> vc.visibleViewController ?: return vc
            vc is UITabBarController -> vc.selectedViewController ?: return vc
            else -> return vc
        }
    }
}
