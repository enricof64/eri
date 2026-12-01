// SPDX-License-Identifier: AGPL-3.0-only
@file:OptIn(kotlinx.cinterop.ExperimentalForeignApi::class, kotlinx.cinterop.BetaInteropApi::class)

package io.github.enricof64.eri.ui.platform

import org.jetbrains.compose.resources.StringResource
import io.github.enricof64.eri.core.onboarding.generated.resources.Res
import io.github.enricof64.eri.core.onboarding.generated.resources.onboarding_token_storage_ios
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import platform.Foundation.NSDate
import platform.Foundation.NSRelativeDateTimeFormatter
import platform.Foundation.NSRelativeDateTimeFormatterUnitsStyleFull
import platform.Foundation.dateWithTimeIntervalSince1970
import platform.UIKit.UIAlertAction
import platform.UIKit.UIAlertActionStyleDefault
import platform.UIKit.UIAlertController
import platform.UIKit.UIAlertControllerStyleAlert
import platform.UIKit.UIApplication
import platform.UIKit.UINavigationController
import platform.UIKit.UIPasteboard
import platform.UIKit.UITabBarController
import platform.UIKit.UIViewController
import platform.UIKit.UIWindow

/** The view controller on top of the app's key window (what a modal must be presented from). */
internal fun topViewController(): UIViewController? {
    val window = UIApplication.sharedApplication.windows.firstOrNull { (it as UIWindow).isKeyWindow() } as? UIWindow
    var top = window?.rootViewController ?: return null
    while (true) {
        top = when {
            top.presentedViewController != null -> top.presentedViewController!!
            top is UINavigationController -> top.visibleViewController ?: return top
            top is UITabBarController -> top.selectedViewController ?: return top
            else -> return top
        }
    }
}

@Composable
actual fun rememberToaster(): (String) -> Unit = remember {
    { message: String ->
        // iOS has no toast: a small alert with one button.
        val alert = UIAlertController.alertControllerWithTitle(null, message, UIAlertControllerStyleAlert)
        alert.addAction(UIAlertAction.actionWithTitle("OK", UIAlertActionStyleDefault, null))
        topViewController()?.presentViewController(alert, animated = true, completion = null)
    }
}

@Composable
actual fun rememberClipboardReader(): suspend () -> String? = remember {
    { UIPasteboard.generalPasteboard.string }
}

actual fun relativeTimeText(thenMillis: Long, nowMillis: Long): String {
    val formatter = NSRelativeDateTimeFormatter().apply { unitsStyle = NSRelativeDateTimeFormatterUnitsStyleFull }
    return formatter.localizedStringForDate(
        NSDate.dateWithTimeIntervalSince1970(thenMillis / 1000.0),
        relativeToDate = NSDate.dateWithTimeIntervalSince1970(nowMillis / 1000.0),
    )
}

actual val tokenStorageNoteRes: StringResource = Res.string.onboarding_token_storage_ios
