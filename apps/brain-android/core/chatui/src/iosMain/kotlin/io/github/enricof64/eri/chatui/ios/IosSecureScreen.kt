// SPDX-License-Identifier: MPL-2.0
@file:OptIn(kotlinx.cinterop.ExperimentalForeignApi::class)

package io.github.enricof64.eri.chatui.ios

import io.github.enricof64.eri.chatui.secretcard.CoveredSecureScreen
import io.github.enricof64.eri.chatui.secretcard.ScreenCoverPlatform
import io.github.enricof64.eri.chatui.secretcard.SecureScreen
import platform.Foundation.NSNotificationCenter
import platform.Foundation.NSOperationQueue
import platform.UIKit.UIApplication
import platform.UIKit.UIApplicationDidBecomeActiveNotification
import platform.UIKit.UIApplicationState
import platform.UIKit.UIApplicationWillResignActiveNotification
import platform.UIKit.UIColor
import platform.UIKit.UIScreen
import platform.UIKit.UIScreenCapturedDidChangeNotification
import platform.UIKit.UIView
import platform.UIKit.UIViewAutoresizingFlexibleHeight
import platform.UIKit.UIViewAutoresizingFlexibleWidth
import platform.UIKit.UIWindow
import platform.UIKit.UIWindowScene

/** The secure setup card's screen protection on iOS (brain-assist SPEC §838): the shared [CoveredSecureScreen] over UIKit. */
fun iosSecureScreen(): SecureScreen = CoveredSecureScreen(IosScreenCover())

private class IosScreenCover : ScreenCoverPlatform {
    // read from the notifications, not from `applicationState`: «will resign active» fires while the state still says active
    override var inactive: Boolean = UIApplication.sharedApplication.applicationState != UIApplicationState.UIApplicationStateActive
        private set
    override val captured: Boolean get() = UIScreen.mainScreen.isCaptured()

    private var cover: UIView? = null
    private var observers: List<Any> = emptyList()

    override fun setCovered(on: Boolean) {
        if (!on) { cover?.removeFromSuperview(); cover = null; return }
        if (cover != null) return
        val window = keyWindow() ?: return
        val view = UIView(frame = window.bounds)
        view.backgroundColor = UIColor.blackColor
        view.autoresizingMask = UIViewAutoresizingFlexibleWidth or UIViewAutoresizingFlexibleHeight
        window.addSubview(view)
        cover = view
    }

    override fun watch(onChange: () -> Unit) {
        unwatch()
        val center = NSNotificationCenter.defaultCenter
        val main = NSOperationQueue.mainQueue
        observers = listOf(
            center.addObserverForName(UIApplicationWillResignActiveNotification, null, main) { inactive = true; onChange() },
            center.addObserverForName(UIApplicationDidBecomeActiveNotification, null, main) { inactive = false; onChange() },
            center.addObserverForName(UIScreenCapturedDidChangeNotification, null, main) { onChange() },
        )
        inactive = UIApplication.sharedApplication.applicationState != UIApplicationState.UIApplicationStateActive
    }

    override fun unwatch() {
        val center = NSNotificationCenter.defaultCenter
        observers.forEach { center.removeObserver(it) }
        observers = emptyList()
    }

    private fun keyWindow(): UIWindow? = UIApplication.sharedApplication.connectedScenes
        .filterIsInstance<UIWindowScene>().flatMap { it.windows.filterIsInstance<UIWindow>() }.firstOrNull { it.isKeyWindow() }
}
