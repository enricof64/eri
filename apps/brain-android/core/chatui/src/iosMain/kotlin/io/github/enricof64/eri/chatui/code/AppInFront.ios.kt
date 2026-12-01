// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.code

import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import platform.Foundation.NSNotificationCenter
import platform.Foundation.NSOperationQueue
import platform.UIKit.UIApplication
import platform.UIKit.UIApplicationDidEnterBackgroundNotification
import platform.UIKit.UIApplicationState
import platform.UIKit.UIApplicationWillEnterForegroundNotification

@Composable
internal actual fun rememberAppInFront(): Boolean {
    var front by remember { mutableStateOf(UIApplication.sharedApplication.applicationState != UIApplicationState.UIApplicationStateBackground) }
    DisposableEffect(Unit) {
        val center = NSNotificationCenter.defaultCenter
        val back = center.addObserverForName(UIApplicationDidEnterBackgroundNotification, null, NSOperationQueue.mainQueue) { front = false }
        val fore = center.addObserverForName(UIApplicationWillEnterForegroundNotification, null, NSOperationQueue.mainQueue) { front = true }
        onDispose { center.removeObserver(back); center.removeObserver(fore) }
    }
    return front
}
