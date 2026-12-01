// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.calls

import android.content.Context
import android.telecom.TelecomManager
import android.util.Log
import io.github.enricof64.eri.BuildConfig

/**
 * ERI Telefono (`app-phone`) now has its OWN native contact card, call
 * recording and in-call screen (restyle stages 1-9, this session). Before it
 * existed, ERI Brain's older overlay ([CallerCard], P7 «scheda chiamante») was
 * built to float over whatever dialer was active, including Samsung's. Once
 * ERI Telefono is the device's DEFAULT dialer, that overlay duplicates ERI
 * Telefono's own native card — see [CallStateReceiver.handle].
 *
 * This does NOT also gate P7's recording import
 * ([CallsWork.scanSoon]/`importEnabled`): that scanner reads the folder of
 * ShizuCallRecorder, a third-party app that records on its own regardless of
 * which app is the default dialer. It is unrelated to — and does not overlap
 * with — ERI Telefono's own (separate, opt-in, off-by-default) Shizuku
 * recorder, which writes to its own private storage and uploads itself
 * directly. Investigated this session; see [CallStateReceiver]'s class doc
 * for the full reasoning and the noted (unresolved) duplicate-ingestion risk
 * if a user ever runs both recorders on the same call.
 *
 * Signal: [TelecomManager.getDefaultDialerPackage] — public API since API 23,
 * no permission and no `<queries>` entry needed (a direct system-service
 * query, not a package-visibility-gated lookup of another app). It is
 * deliberately NOT a bare "is ERI Telefono installed?" check: ERI Telefono can
 * be on the phone while Samsung's dialer is still the one Android hands calls
 * to (nothing else shows caller info then — the overlay must keep working),
 * versus ERI Telefono actually being the default and handling calls itself.
 *
 * Gated at the point of use ([CallStateReceiver], [CallsSettingsCard]'s
 * banner), never by flipping the stored `cardEnabled` setting: switching back
 * to Samsung's dialer, uninstalling ERI Telefono, or losing default-dialer
 * status for any other reason makes ERI Brain's own overlay resume
 * automatically on the very next call, with no stale setting to fix by hand.
 */
object CallHandoff {
    /**
     * Pure decision, unit-tested without a real [TelecomManager] (the system-service
     * call around it cannot be exercised in a plain JVM test — see [eriTelefonoHandlesCalls]).
     * `null`/unknown default dialer fails SAFE: keep ERI Brain's own overlay working rather
     * than risk showing nothing during a call.
     */
    fun callHandoffDecision(defaultDialerPackage: String?, eriTelefonoApplicationId: String): Boolean =
        defaultDialerPackage != null && defaultDialerPackage == eriTelefonoApplicationId

    /** True when ERI Telefono (this build type's own package) is the phone's current default dialer. */
    fun eriTelefonoHandlesCalls(context: Context): Boolean {
        val defaultDialer = runCatching {
            context.getSystemService(TelecomManager::class.java)?.defaultDialerPackage
        }.onFailure { Log.w(CallsCore.TAG, "dialer predefinito illeggibile: ${it.message}") }.getOrNull()
        return callHandoffDecision(defaultDialer, BuildConfig.PHONE_PACKAGE)
    }
}
