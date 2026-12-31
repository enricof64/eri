// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance.app

import android.content.Context
import android.content.SharedPreferences
import androidx.biometric.BiometricManager
import androidx.biometric.BiometricManager.Authenticators.BIOMETRIC_WEAK
import androidx.biometric.BiometricManager.Authenticators.DEVICE_CREDENTIAL
import androidx.biometric.BiometricPrompt
import androidx.core.content.ContextCompat
import androidx.fragment.app.FragmentActivity
import io.github.enricof64.eri.financeui.AuthResult
import io.github.enricof64.eri.financeui.DeviceAuthenticator
import io.github.enricof64.eri.financeui.LockAvailability
import io.github.enricof64.eri.financeui.LockPrompt
import io.github.enricof64.eri.financeui.LockSettings
import kotlinx.coroutines.suspendCancellableCoroutine
import java.lang.ref.WeakReference
import kotlin.coroutines.resume

/** Any enrolled biometric OR the screen-lock PIN / pattern / password (the OS decides, and the OS rate-limits and locks out wrong attempts). */
internal const val AUTHENTICATORS = BIOMETRIC_WEAK or DEVICE_CREDENTIAL

/**
 * [DeviceAuthenticator] on `androidx.biometric.BiometricPrompt`, with the device credential as the fallback (a single system sheet, no
 * custom PIN screen here). The prompt needs the foreground [FragmentActivity]; with none there is nothing to show and the answer is
 * [AuthResult.Failed], which keeps the app locked. No `CryptoObject`: the gate is the UI (nothing is composed while locked); the cache
 * key itself sits in the Keystore and protects the file at rest, it is not bound to this prompt.
 */
class BiometricAuthenticator(private val context: Context, private val activity: () -> FragmentActivity?) : DeviceAuthenticator {
    override fun availability(): LockAvailability = when (BiometricManager.from(context).canAuthenticate(AUTHENTICATORS)) {
        BiometricManager.BIOMETRIC_SUCCESS -> LockAvailability.AVAILABLE
        BiometricManager.BIOMETRIC_ERROR_NONE_ENROLLED -> LockAvailability.NOT_ENROLLED
        // a sensor that is busy right now (HW_UNAVAILABLE) is transient: the prompt will report it and the person retries
        BiometricManager.BIOMETRIC_ERROR_HW_UNAVAILABLE -> LockAvailability.AVAILABLE
        else -> LockAvailability.UNSUPPORTED
    }

    override suspend fun authenticate(prompt: LockPrompt): AuthResult {
        val a = activity() ?: return AuthResult.Failed
        return suspendCancellableCoroutine { cont ->
            val bp = BiometricPrompt(a, ContextCompat.getMainExecutor(a), object : BiometricPrompt.AuthenticationCallback() {
                override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) { if (cont.isActive) cont.resume(AuthResult.Success) }

                override fun onAuthenticationError(errorCode: Int, errString: CharSequence) {
                    val r = when (errorCode) {
                        BiometricPrompt.ERROR_USER_CANCELED, BiometricPrompt.ERROR_NEGATIVE_BUTTON, BiometricPrompt.ERROR_CANCELED -> AuthResult.Cancelled
                        else -> AuthResult.Failed // lockout, no hardware, ...: stays locked; the OS enforces the back-off
                    }
                    if (cont.isActive) cont.resume(r)
                }
                // onAuthenticationFailed (a wrong finger): the sheet stays up and the OS counts it; nothing to do
            })
            val info = BiometricPrompt.PromptInfo.Builder()
                .setTitle(prompt.title).setSubtitle(prompt.reason)
                .setAllowedAuthenticators(AUTHENTICATORS)
                .setConfirmationRequired(false)
                .build()
            cont.invokeOnCancellation { runCatching { bp.cancelAuthentication() } }
            bp.authenticate(info)
        }
    }
}

/** The person's lock choices in app-private SharedPreferences (excluded from backup: allowBackup=false and the extraction rules). Not secret. */
class PrefsLockSettings(context: Context) : LockSettings {
    private val prefs: SharedPreferences = context.getSharedPreferences("finance_lock", Context.MODE_PRIVATE)
    override var enabled: Boolean
        get() = prefs.getBoolean("enabled", true) // default ON
        set(v) { prefs.edit().putBoolean("enabled", v).apply() }
    override var idleTimeoutMs: Long
        get() = prefs.getLong("idle_ms", 60_000L)
        set(v) { prefs.edit().putLong("idle_ms", v).apply() }
}

/** The screenshot choice in its own app-private file (not the lock file, which holds only the lock's two keys). Not secret, not backed up. */
class PrefsScreenshotSettings(context: Context) : io.github.enricof64.eri.ui.privacy.ScreenshotSettings {
    private val prefs: SharedPreferences = context.getSharedPreferences("finance_privacy", Context.MODE_PRIVATE)
    override var allowed: Boolean
        get() = prefs.getBoolean("allow_screenshots", io.github.enricof64.eri.ui.privacy.ScreenshotPolicy.DEFAULT_ALLOWED)
        set(v) { prefs.edit().putBoolean("allow_screenshots", v).apply() }
}

/** «Hide amounts» in the same private file as the screenshot choice. Not secret, not backed up. */
class PrefsAmountsStore(context: Context) : io.github.enricof64.eri.financeui.AmountsStore {
    private val prefs: SharedPreferences = context.getSharedPreferences("finance_privacy", Context.MODE_PRIVATE)
    override var hidden: Boolean
        get() = prefs.getBoolean("hide_amounts", false)
        set(v) { prefs.edit().putBoolean("hide_amounts", v).apply() }
}

/** «Blank the app switcher while amounts are hidden» in the same private file. Off by default. Not secret, not backed up. */
class PrefsSwitcherSettings(context: Context) : io.github.enricof64.eri.financeui.SwitcherSettings {
    private val prefs: SharedPreferences = context.getSharedPreferences("finance_privacy", Context.MODE_PRIVATE)
    override var enabled: Boolean
        get() = prefs.getBoolean("blank_switcher", io.github.enricof64.eri.financeui.SwitcherPrivacy.DEFAULT_ENABLED)
        set(v) { prefs.edit().putBoolean("blank_switcher", v).apply() }
}

/** The foreground activity the prompt attaches to; weak, so a destroyed activity is never kept. */
class ForegroundActivity {
    private var ref = WeakReference<FragmentActivity>(null)
    fun set(a: FragmentActivity?) { ref = WeakReference(a) }
    fun get(): FragmentActivity? = ref.get()
}
