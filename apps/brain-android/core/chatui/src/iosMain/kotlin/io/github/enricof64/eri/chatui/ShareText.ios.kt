// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import platform.UIKit.UIActivityViewController
import platform.UIKit.UIApplication
import platform.UIKit.UINavigationController
import platform.UIKit.UITabBarController
import platform.UIKit.UIViewController
import platform.UIKit.UIWindow
import platform.UIKit.UIWindowScene
import platform.UIKit.popoverPresentationController

@Composable
actual fun rememberShareText(): (String) -> Unit = remember { { text -> shareText(text) } }

private fun shareText(text: String) {
    val top = topViewController() ?: return
    val sheet = UIActivityViewController(activityItems = listOf(text), applicationActivities = null)
    // iPad needs an anchor for the popover; the middle of the screen is fine for a share sheet
    sheet.popoverPresentationController?.sourceView = top.view
    top.presentViewController(sheet, animated = true, completion = null)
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
