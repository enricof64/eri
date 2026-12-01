// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.data

import android.annotation.SuppressLint
import android.content.Context
import android.telecom.PhoneAccountHandle
import android.telephony.SubscriptionManager
import android.telephony.TelephonyManager
import androidx.core.content.edit
import io.github.enricof64.eri.phone.recording.CallRecorderClient

/**
 * Recording a Wi-Fi call (SPEC §189.26). On VoWiFi (IMS over IWLAN) the call audio does not
 * go through the capture path the shell can read — the owner confirmed it on his Fold. The
 * only way to record is to move the call to the cellular network: switch Wi-Fi calling off
 * (ImsMmTelManager, through the Shizuku shell) and let IMS hand the call over to LTE, which
 * works only where the network supports IWLAN→LTE handover — otherwise the call DROPS. So:
 * - mid-call it is only done after the person confirms that warning;
 * - before an outgoing call that the auto-record rule will record (setting off by default)
 *   it is switched off just before dialling;
 * - the previous state is persisted with commit() BEFORE switching and restored when the
 *   calls end, at the next app start, and on resume — so a crash never leaves Wi-Fi calling
 *   off for good.
 */
class WifiCallingGuard(context: Context, private val shell: CallRecorderClient) {
    private val app = context.applicationContext
    private val prefs = app.getSharedPreferences("phone_wifi_calling", Context.MODE_PRIVATE)

    /** The person's switch: «Passa alla rete cellulare per registrare» (device-bound, off by default). */
    var autoSwitch: Boolean
        get() = prefs.getBoolean("auto", false)
        set(v) { prefs.edit { putBoolean("auto", v) } }

    /** The subscription of a call's account (or the default voice one). */
    @SuppressLint("MissingPermission") // a SecurityException falls back to the default voice subscription
    fun subFor(handle: PhoneAccountHandle?): Int = runCatching {
        val tm = app.getSystemService(TelephonyManager::class.java)
        handle?.let { tm.getSubscriptionId(it) }?.takeIf { it != SubscriptionManager.INVALID_SUBSCRIPTION_ID }
            ?: SubscriptionManager.getDefaultVoiceSubscriptionId()
    }.getOrDefault(SubscriptionManager.getDefaultVoiceSubscriptionId())

    /** Is the phone's voice on Wi-Fi now (secondary-dialer mode has no Call object)? */
    @SuppressLint("MissingPermission")
    fun voiceOnWifi(): Boolean = runCatching {
        app.getSystemService(TelephonyManager::class.java).voiceNetworkType == TelephonyManager.NETWORK_TYPE_IWLAN
    }.getOrDefault(false)

    /** Can ERI switch Wi-Fi calling at all here (Shizuku up and the shell allowed)? Blocking. */
    fun canSwitch(subId: Int): Boolean = shell.wifiCalling(subId) != null

    /** Switches Wi-Fi calling off for [subId], remembering it was on. Blocking; false = not done. */
    @SuppressLint("ApplySharedPref")
    fun switchOff(subId: Int): Boolean {
        val on = shell.wifiCalling(subId) ?: return false
        if (!on) return true
        // persisted BEFORE the switch: a crash right after still restores it
        prefs.edit(commit = true) { putStringSet("restore", restoreSet() + subId.toString()) }
        return shell.setWifiCalling(subId, false)
    }

    /** Puts back every Wi-Fi calling ERI switched off. Blocking; keeps the ones it could not restore. */
    fun restoreAll() {
        val left = restoreSet().filterNot { id -> id.toIntOrNull()?.let { shell.setWifiCalling(it, true) } == true }.toSet()
        prefs.edit(commit = true) { putStringSet("restore", left) }
    }

    fun pendingRestore(): Boolean = restoreSet().isNotEmpty()

    private fun restoreSet(): Set<String> = prefs.getStringSet("restore", emptySet()).orEmpty().toSet()
}
