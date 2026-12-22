// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import androidx.compose.runtime.Composable
import io.github.enricof64.eri.finance.FinanceCache
import io.github.enricof64.eri.shared.BrainRepository

/**
 * The app lock hook (placeholder, SPEC §905 privacy): a host that has a biometric prompt plugs it here. The shipped hosts use
 * [None] for now; the gate (`FinanceApp`) already waits for [unlock] before it draws a single figure, and asks again when the app
 * comes back from the background, so turning a real lock on later changes the host only.
 */
interface AppLock {
    /** True when a lock is configured: the gate shows the locked screen and calls [unlock] before any amount. */
    val enabled: Boolean

    /** Asks the person (biometrics, device passcode). True = unlocked. Must never throw: a failure is `false`. */
    suspend fun unlock(): Boolean

    object None : AppLock {
        override val enabled = false
        override suspend fun unlock() = true
    }
}

/** What the platform side gives the shared screens (the same shape as ERI Task's `TaskAppEnv`). */
class FinanceAppEnv(
    /** The profiles (server address + token) and the HTTP client: the same login machinery as the other ERI apps. */
    val repository: BrainRepository,
    /** The offline cache of one profile: SQLite on a path excluded from backups (the host opens it). Memory is a valid answer. */
    val cacheFor: (profileId: String) -> FinanceCache,
    val nowMs: () -> Long,
    val appLock: AppLock = AppLock.None,
    /** A profile was signed out: the host deletes its cached figures (the file, the rows). */
    val onSignedOut: (profileId: String) -> Unit = {},
    /** Android's back button while [enabled]; iOS has none (the screens draw their own Back). */
    val backHandler: @Composable (enabled: Boolean, onBack: () -> Unit) -> Unit = { _, _ -> },
    /** DEBUG SEAM: runs before the UI (seeds a profile from the launch arguments); never in release builds. */
    val devPrepare: suspend () -> Unit = {},
    /** Start in the demo (a launch argument for screenshots and the App Review build); the person can leave it. */
    val startInDemo: Boolean = false,
)
