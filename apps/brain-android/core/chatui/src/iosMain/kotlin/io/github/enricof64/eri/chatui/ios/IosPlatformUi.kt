// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.ios

import kotlinx.cinterop.ExperimentalForeignApi
import platform.UIKit.UIApplication
import platform.UIKit.UISceneActivationStateForegroundActive
import platform.UIKit.UIViewController
import platform.UIKit.UIWindow
import platform.UIKit.UIWindowScene

/**
 * The view controller to present from. `keyWindow` is nil in a scene-based app on current iOS (a picker presented from it
 * silently does nothing), so the window comes from the foreground scene. Same helper as ERI Note's.
 */
@OptIn(ExperimentalForeignApi::class)
internal fun topViewController(): UIViewController? {
    val scenes = UIApplication.sharedApplication.connectedScenes.filterIsInstance<UIWindowScene>()
    val scene = scenes.firstOrNull { it.activationState == UISceneActivationStateForegroundActive } ?: scenes.firstOrNull()
    val window = scene?.windows?.filterIsInstance<UIWindow>()?.firstOrNull { it.isKeyWindow() } ?: scene?.windows?.firstOrNull() as? UIWindow
    var top: UIViewController? = window?.rootViewController
    while (top?.presentedViewController != null) top = top.presentedViewController
    return top
}
