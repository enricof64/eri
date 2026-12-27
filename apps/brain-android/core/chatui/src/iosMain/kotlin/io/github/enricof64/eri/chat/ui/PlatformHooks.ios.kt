// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.State
import androidx.compose.runtime.collectAsState
import kotlinx.coroutines.flow.StateFlow
import androidx.compose.runtime.remember
import io.github.enricof64.eri.chatui.code.ApprovalGate
import kotlinx.cinterop.ExperimentalForeignApi
import kotlinx.coroutines.suspendCancellableCoroutine
import platform.Foundation.NSDate
import platform.Foundation.NSDateFormatter
import platform.Foundation.NSLocale
import platform.Foundation.dateWithTimeIntervalSince1970
import platform.Foundation.preferredLanguages
import platform.LocalAuthentication.LAContext
import platform.LocalAuthentication.LAPolicyDeviceOwnerAuthentication
import kotlin.coroutines.resume

// SPEC 513: to compile on a Mac. No screen on iOS asks for a toast yet.
@Composable
actual fun rememberToast(): (message: String, long: Boolean) -> Unit = remember { { _, _ -> } }

@Composable
actual fun rememberApprovalGateFactory(): (subtitle: String) -> ApprovalGate = remember { { _ -> IosUnlockGate() } }

/** Face ID / Touch ID, falling back to the passcode: the same prompt as `IosApprovalGate` in the iOS apps. A device with no passcode cannot approve. */
@OptIn(ExperimentalForeignApi::class)
private class IosUnlockGate : ApprovalGate {
    override suspend fun unlock(title: String): Boolean? {
        val ctx = LAContext()
        if (!ctx.canEvaluatePolicy(LAPolicyDeviceOwnerAuthentication, error = null)) return null
        return suspendCancellableCoroutine { k ->
            ctx.evaluatePolicy(LAPolicyDeviceOwnerAuthentication, localizedReason = title) { ok, _ -> if (k.isActive) k.resume(ok) }
        }
    }
}

actual fun clockText(epochMillis: Long): String {
    val f = NSDateFormatter().apply { dateFormat = "HH:mm" }
    return f.stringFromDate(NSDate.dateWithTimeIntervalSince1970(epochMillis / 1000.0))
}

actual fun deviceLanguage(): String =
    NSLocale.preferredLanguages.firstOrNull()?.toString()?.substringBefore('-')?.lowercase() ?: "en"

// SPEC 513: to compile on a Mac.
@Composable
actual fun KeepScreenOn() {
    androidx.compose.runtime.DisposableEffect(Unit) {
        platform.UIKit.UIApplication.sharedApplication.idleTimerDisabled = true
        onDispose { platform.UIKit.UIApplication.sharedApplication.idleTimerDisabled = false }
    }
}

@Composable
actual fun PlatformBackHandler(onBack: () -> Unit) = Unit

// SPEC 515: to compile on a Mac.
@Composable
actual fun <T> StateFlow<T>.collectLifecycle(): State<T> = collectAsState()

// SPEC 515: to compile on a Mac (no lifecycle owner is read: «in front» = in the composition).
@Composable
actual fun LifecycleStartedEffect(key: Any?, onStart: () -> Unit, onStop: () -> Unit) {
    androidx.compose.runtime.DisposableEffect(key) {
        onStart()
        onDispose { onStop() }
    }
}

@Composable
actual fun LifecycleResumedEffect(onResume: () -> Unit) {
    androidx.compose.runtime.LaunchedEffect(Unit) { onResume() }
}

actual fun dismissKeyboardOnListDrag(): Boolean = true
