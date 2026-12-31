// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import androidx.compose.runtime.Composable
import io.github.enricof64.eri.finance.FinanceCache
import io.github.enricof64.eri.shared.BrainRepository

/** What the platform side gives the shared screens (the same shape as ERI Task's `TaskAppEnv`). */
class FinanceAppEnv(
    /** The profiles (server address + token) and the HTTP client: the same login machinery as the other ERI apps. */
    val repository: BrainRepository,
    /** The offline cache of one profile: SQLite on a path excluded from backups (the host opens it). Memory is a valid answer. */
    val cacheFor: (profileId: String) -> FinanceCache,
    val nowMs: () -> Long,
    /** The app lock (docs/dev/eri-finance-app.md, "Privacy"): the gate draws nothing but the lock screen while it is locked. */
    val appLock: AppLockController = AppLockController.off(),
    /** A profile was signed out: the host deletes its cached figures (the file, the rows). */
    val onSignedOut: (profileId: String) -> Unit = {},
    /** Android's back button while [enabled]; iOS has none (the screens draw their own Back). */
    val backHandler: @Composable (enabled: Boolean, onBack: () -> Unit) -> Unit = { _, _ -> },
    /** DEBUG SEAM: runs before the UI (seeds a profile from the launch arguments); never in release builds. */
    val devPrepare: suspend () -> Unit = {},
    /** Start in the demo (a launch argument for screenshots and the App Review build); the person can leave it. */
    val startInDemo: Boolean = false,
    /** The app version for the About dialog (the host's build; blank shows a dash). */
    val version: String = "",
    /** ERI Brain's package on this phone, to offer "Use the ERI Brain profile" (the same-key share, Android only); null = no such button. */
    val sharingPackage: String? = null,
    /** «Allow screenshots» (a local setting): null = the host has none and the row is not drawn (iOS). */
    val screenshots: io.github.enricof64.eri.ui.privacy.ScreenshotPolicy? = null,
    /** «Hide amounts» (the eye in the top bar): a local choice of this app on this device. In memory unless the host passes a store. */
    val amounts: AmountsVisibility = AmountsVisibility(),
    /** «Blank the app switcher while amounts are hidden» (a local option, off by default): null = the host has none and the row is not drawn (iOS). */
    val switcher: SwitcherPrivacy? = null,
)
