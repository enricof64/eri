// SPDX-License-Identifier: MPL-2.0
@file:OptIn(kotlinx.cinterop.ExperimentalForeignApi::class, kotlinx.cinterop.BetaInteropApi::class)

package io.github.enricof64.eri.iosfinance

import io.github.enricof64.eri.financeui.AppLockController
import io.github.enricof64.eri.financeui.AuthResult
import io.github.enricof64.eri.financeui.DeviceAuthenticator
import io.github.enricof64.eri.financeui.LockAvailability
import io.github.enricof64.eri.financeui.LockPrompt
import io.github.enricof64.eri.financeui.LockSettings
import kotlinx.cinterop.ObjCObjectVar
import kotlinx.cinterop.alloc
import kotlinx.cinterop.memScoped
import kotlinx.cinterop.ptr
import kotlinx.cinterop.value
import kotlinx.coroutines.suspendCancellableCoroutine
import platform.Foundation.NSError
import platform.Foundation.NSNotificationCenter
import platform.Foundation.NSOperationQueue
import platform.Foundation.NSUserDefaults
import platform.LocalAuthentication.LAContext
import platform.LocalAuthentication.LAErrorAppCancel
import platform.LocalAuthentication.LAErrorBiometryNotAvailable
import platform.LocalAuthentication.LAErrorBiometryNotEnrolled
import platform.LocalAuthentication.LAErrorPasscodeNotSet
import platform.LocalAuthentication.LAErrorSystemCancel
import platform.LocalAuthentication.LAErrorUserCancel
import platform.LocalAuthentication.LAPolicyDeviceOwnerAuthentication
import platform.UIKit.UIApplication
import platform.UIKit.UIApplicationDidBecomeActiveNotification
import platform.UIKit.UIApplicationDidEnterBackgroundNotification
import platform.UIKit.UIApplicationWillEnterForegroundNotification
import platform.UIKit.UIApplicationWillResignActiveNotification
import platform.UIKit.UIColor
import platform.UIKit.UIScene
import platform.UIKit.UIView
import platform.UIKit.UIWindow
import platform.UIKit.UIWindowScene
import platform.UIKit.UIViewAutoresizingFlexibleHeight
import platform.UIKit.UIViewAutoresizingFlexibleWidth
import kotlin.coroutines.resume

/**
 * Face ID / Touch ID with the device passcode as the fallback: `LAPolicyDeviceOwnerAuthentication` (NOT `...WithBiometrics`, which has
 * no passcode fallback). The OS counts wrong attempts and falls back to the passcode / locks out; this app never counts them.
 * Needs `NSFaceIDUsageDescription` (Info.plist, localised): without it Face ID is refused.
 */
class LocalAuthenticator : DeviceAuthenticator {
    override fun availability(): LockAvailability = memScoped {
        val err = alloc<ObjCObjectVar<NSError?>>()
        if (LAContext().canEvaluatePolicy(LAPolicyDeviceOwnerAuthentication, err.ptr)) return LockAvailability.AVAILABLE
        when (err.value?.code) {
            LAErrorPasscodeNotSet, LAErrorBiometryNotEnrolled -> LockAvailability.NOT_ENROLLED
            LAErrorBiometryNotAvailable -> LockAvailability.AVAILABLE // lockout / busy: the passcode path stays; evaluatePolicy reports it
            else -> LockAvailability.UNSUPPORTED
        }
    }

    override suspend fun authenticate(prompt: LockPrompt): AuthResult = suspendCancellableCoroutine { cont ->
        val ctx = LAContext()
        cont.invokeOnCancellation { ctx.invalidate() }
        // the reply arrives on a private queue; the controller is main-thread-confined, so hop back before resuming
        ctx.evaluatePolicy(LAPolicyDeviceOwnerAuthentication, localizedReason = prompt.reason) { ok, error ->
            val r = when {
                ok -> AuthResult.Success
                error?.code in setOf(LAErrorUserCancel, LAErrorSystemCancel, LAErrorAppCancel) -> AuthResult.Cancelled
                else -> AuthResult.Failed
            }
            NSOperationQueue.mainQueue.addOperationWithBlock { if (cont.isActive) cont.resume(r) }
        }
    }
}

/** The lock choices in `NSUserDefaults` (not backed up with the cache's file; not secret). ON by default. */
class DefaultsLockSettings(private val d: NSUserDefaults = NSUserDefaults.standardUserDefaults) : LockSettings {
    override var enabled: Boolean
        get() = if (d.objectForKey("finance.lock.enabled") == null) true else d.boolForKey("finance.lock.enabled")
        set(v) = d.setBool(v, forKey = "finance.lock.enabled")
    override var idleTimeoutMs: Long
        get() = if (d.objectForKey("finance.lock.idleMs") == null) AppLockController.DEFAULT_IDLE_MS else d.integerForKey("finance.lock.idleMs")
        set(v) = d.setInteger(v, forKey = "finance.lock.idleMs")
}

/**
 * The lifecycle half of the lock on iOS: background / foreground feed the idle timer, and an opaque cover goes over the window whenever
 * the app is not active, so the app-switcher snapshot, the control centre and an incoming call never show a balance. The cover is
 * added on `willResignActive` (before the snapshot) and removed on `didBecomeActive`.
 */
object LockLifecycle {
    private var cover: UIView? = null
    private val tokens = mutableListOf<Any>()

    fun install(lock: AppLockController) {
        if (tokens.isNotEmpty()) return
        val nc = NSNotificationCenter.defaultCenter
        fun on(name: String?, block: () -> Unit) { tokens += nc.addObserverForName(name, null, NSOperationQueue.mainQueue) { _ -> block() } }
        on(UIApplicationWillResignActiveNotification) { showCover() }
        on(UIApplicationDidBecomeActiveNotification) { hideCover() }
        on(UIApplicationDidEnterBackgroundNotification) { lock.onBackground() }
        on(UIApplicationWillEnterForegroundNotification) { lock.onForeground() }
    }

    private fun window(): UIWindow? {
        val scene = UIApplication.sharedApplication.connectedScenes.firstOrNull { it is UIWindowScene } as? UIWindowScene
        return scene?.windows?.firstOrNull { (it as? UIWindow)?.isKeyWindow() == true } as? UIWindow ?: (scene?.windows?.firstOrNull() as? UIWindow)
    }

    private fun showCover() {
        if (cover != null) return
        val w = window() ?: return
        val v = UIView(frame = w.bounds)
        v.backgroundColor = UIColor.blackColor
        v.autoresizingMask = UIViewAutoresizingFlexibleWidth or UIViewAutoresizingFlexibleHeight
        w.addSubview(v)
        cover = v
    }

    private fun hideCover() {
        cover?.removeFromSuperview()
        cover = null
    }
}
