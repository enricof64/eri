// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.urgentcall

import android.content.ComponentName
import android.content.Context
import android.net.Uri
import android.os.Bundle
import android.telecom.PhoneAccount
import android.telecom.PhoneAccountHandle
import android.telecom.TelecomManager
import android.util.Log

/**
 * The self-managed phone account of the assistant's calls: Telecom owns the audio route (headset, Bluetooth, car kit) and tells
 * the car and watches about the call; the app draws the ringing screen itself (`UrgentCallNotifier`, `UrgentCallActivity`),
 * because a self-managed call has no system UI. Needs `MANAGE_OWN_CALLS` (a normal permission, no prompt).
 */
object UrgentCallTelecom {
    private const val TAG = "UrgentCall"
    private const val ACCOUNT_ID = "eri-assistant-call"
    private const val SCHEME = "eri"

    fun handle(context: Context): PhoneAccountHandle =
        PhoneAccountHandle(ComponentName(context, UrgentCallConnectionService::class.java), ACCOUNT_ID)

    /** The address every call carries (a private scheme: nothing is dialled, nothing reaches the call log). */
    fun address(): Uri = Uri.fromParts(SCHEME, "assistant", null)

    /** Registers (or updates the label of) the account: the assistant's name, so Bluetooth and the car show who calls. */
    fun register(context: Context, label: String): Boolean = try {
        val tm = context.getSystemService(TelecomManager::class.java)
        val account = PhoneAccount.builder(handle(context), label)
            .setCapabilities(PhoneAccount.CAPABILITY_SELF_MANAGED)
            .setAddress(address())
            .addSupportedUriScheme(SCHEME)
            .build()
        tm.registerPhoneAccount(account)
        true
    } catch (e: Exception) {
        Log.w(TAG, "phone account not registered: ${e.javaClass.simpleName}")
        false
    }

    /**
     * Tells Telecom a call is ringing. False when it cannot (no permission, no Telecom on this device): the caller then shows the
     * ring as a plain notification without a Connection, so the call still reaches the person, only without the headset routing.
     */
    fun addIncoming(context: Context, callId: String, label: String): Boolean = try {
        if (!register(context, label)) false else {
            val extras = Bundle().apply {
                putParcelable(TelecomManager.EXTRA_INCOMING_CALL_ADDRESS, address())
                putString(UrgentCallManager.EXTRA_CALL_ID, callId)
            }
            context.getSystemService(TelecomManager::class.java).addNewIncomingCall(handle(context), extras)
            true
        }
    } catch (e: Exception) {
        Log.w(TAG, "incoming call refused by Telecom: ${e.javaClass.simpleName}")
        false
    }
}
