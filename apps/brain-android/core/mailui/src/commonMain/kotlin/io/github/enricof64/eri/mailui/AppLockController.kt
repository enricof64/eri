// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update

/** Whether this device can ask the person to prove who they are (biometrics or the device passcode). */
enum class LockAvailability {
    AVAILABLE,

    /** No screen lock / no biometric is set up on the device: there is nothing to ask. */
    NOT_ENROLLED,

    /** No hardware, or the OS cannot do it. */
    UNSUPPORTED,
}

/** What came back from the system prompt. The OS owns the brute-force limits (lockout, back-off): this app never counts attempts. */
sealed interface AuthResult {
    data object Success : AuthResult

    /** The person dismissed the prompt (or the system did, e.g. the app went to the background while it was up). */
    data object Cancelled : AuthResult

    /** The OS refused (too many attempts, lockout, hardware error). Retrying is the person's choice. */
    data object Failed : AuthResult
}

/** The text of the system prompt, localised by the shared screens. */
class LockPrompt(val title: String, val reason: String)

/** The platform side of the lock: BiometricPrompt on Android, LocalAuthentication on iOS. A fake in the tests. */
interface DeviceAuthenticator {
    fun availability(): LockAvailability

    /** Shows the system prompt (biometrics with the device passcode as the fallback). Must not throw: a failure is [AuthResult.Failed]. */
    suspend fun authenticate(prompt: LockPrompt): AuthResult
}

/** The person's choices, persisted by the host (SharedPreferences / NSUserDefaults). Not a secret: it only says how long to wait. */
interface LockSettings {
    var enabled: Boolean
    var idleTimeoutMs: Long
}

/** In memory; the default of the tests and of a host that does not persist. [enabled] is ON by default for Mail. */
class MemoryLockSettings(override var enabled: Boolean = true, override var idleTimeoutMs: Long = AppLockController.DEFAULT_IDLE_MS) : LockSettings

enum class LockReason {
    /** Cold start. */
    START,

    /** Backgrounded for longer than the idle time. */
    IDLE,

    /** The person dismissed the prompt: no automatic re-prompt, so cancelling does not loop. */
    CANCELLED,

    /** The OS refused the attempt. */
    FAILED,

    /** The lock is on, but the device has no screen lock or biometric (or cannot do it). Nothing opens until the person decides. */
    NOT_AVAILABLE,

    /** Locked by hand (sign-out of the task, "lock now"). */
    MANUAL,
}

sealed interface LockState {
    data object Unlocked : LockState
    data class Locked(val reason: LockReason) : LockState
}

/**
 * The app lock of ERI Mail (copied from :core:financeui, so the Mail APK does not carry Finance), as pure logic (no clock, no UI, no platform: everything comes in through the constructor).
 *
 * - Cold start: `Locked(START)` when the lock is enabled, `Unlocked` when the person turned it off.
 * - [onBackground] / [onForeground]: after more than the idle time in the background the next foreground is `Locked(IDLE)`. A clock that
 *   went backwards counts as expired (never as "still fresh"), so changing the date cannot extend the grace period.
 * - [unlock] asks the [DeviceAuthenticator]; cancelling or failing keeps it locked, with no automatic retry.
 * - A device with nothing to ask (no screen lock): [LockReason.NOT_AVAILABLE], and only an explicit [continueWithoutLock] by the
 *   person opens it (and turns the lock off, so the choice is visible in the settings).
 * - Lock state lives only in memory, so a new process is always locked; there is no persisted "unlocked" flag to forge.
 */
class AppLockController(
    private val authenticator: DeviceAuthenticator,
    private val settings: LockSettings,
    private val nowMs: () -> Long,
) {
    private val _state = MutableStateFlow<LockState>(if (settings.enabled) LockState.Locked(LockReason.START) else LockState.Unlocked)
    val state: StateFlow<LockState> = _state.asStateFlow()

    private val _config = MutableStateFlow(LockConfig(settings.enabled, settings.idleTimeoutMs))
    val config: StateFlow<LockConfig> = _config.asStateFlow()

    private var backgroundedAt: Long? = null
    private var prompting = false

    val isUnlocked: Boolean get() = _state.value is LockState.Unlocked

    /** Asks the person. A second call while a prompt is up, or when already unlocked, does nothing. */
    suspend fun unlock(prompt: LockPrompt) {
        if (isUnlocked || prompting) return
        prompting = true
        try {
            when (authenticator.availability()) {
                LockAvailability.NOT_ENROLLED, LockAvailability.UNSUPPORTED -> _state.value = LockState.Locked(LockReason.NOT_AVAILABLE)
                LockAvailability.AVAILABLE -> when (authenticator.authenticate(prompt)) {
                    AuthResult.Success -> { backgroundedAt = null; _state.value = LockState.Unlocked }
                    AuthResult.Cancelled -> _state.value = LockState.Locked(LockReason.CANCELLED)
                    AuthResult.Failed -> _state.value = LockState.Locked(LockReason.FAILED)
                }
            }
        } finally {
            prompting = false
        }
    }

    /** The app left the foreground. Ignored while locked (nothing to protect yet) or while the system prompt itself is up. */
    fun onBackground() {
        if (isUnlocked && !prompting && backgroundedAt == null) backgroundedAt = nowMs()
    }

    /** The app came back: locks when the lock is on and the idle time has passed. */
    fun onForeground() {
        val since = backgroundedAt ?: return
        backgroundedAt = null
        if (!isUnlocked || !settings.enabled) return
        val away = nowMs() - since
        if (away < 0 || away >= settings.idleTimeoutMs) _state.value = LockState.Locked(LockReason.IDLE)
    }

    /** Locks now, whatever the idle time (the task was removed from recents, the host decides). Only if the lock is on. */
    fun lockNow() {
        backgroundedAt = null
        if (settings.enabled) _state.value = LockState.Locked(LockReason.MANUAL)
    }

    /** The toggle. Turning it ON keeps the current session open (the person just proved they hold the phone); OFF is only reachable unlocked. */
    fun setEnabled(on: Boolean) {
        if (!isUnlocked) return
        settings.enabled = on
        _config.update { it.copy(enabled = on) }
    }

    fun setIdleTimeoutMs(ms: Long) {
        if (!isUnlocked) return
        val v = ms.coerceAtLeast(0)
        settings.idleTimeoutMs = v
        _config.update { it.copy(idleTimeoutMs = v) }
    }

    /** From the "no screen lock" screen: the person chooses to use the app unprotected. Turns the lock OFF, which the settings then show. */
    fun continueWithoutLock() {
        if ((_state.value as? LockState.Locked)?.reason != LockReason.NOT_AVAILABLE) return
        settings.enabled = false
        _config.update { it.copy(enabled = false) }
        _state.value = LockState.Unlocked
    }

    companion object {
        const val DEFAULT_IDLE_MS = 60_000L
        val IDLE_CHOICES_MS = listOf(0L, 60_000L, 5 * 60_000L, 15 * 60_000L)

        /** A controller with the lock off and nothing to ask: tests and hosts that opt out. */
        fun off(nowMs: () -> Long = { 0L }) = AppLockController(NoAuthenticator, MemoryLockSettings(enabled = false), nowMs)
    }
}

data class LockConfig(val enabled: Boolean, val idleTimeoutMs: Long)

private object NoAuthenticator : DeviceAuthenticator {
    override fun availability() = LockAvailability.UNSUPPORTED
    override suspend fun authenticate(prompt: LockPrompt) = AuthResult.Failed
}
