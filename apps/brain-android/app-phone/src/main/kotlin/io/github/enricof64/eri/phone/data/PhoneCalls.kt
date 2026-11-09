package io.github.enricof64.eri.phone.data

import android.Manifest
import android.annotation.SuppressLint
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.telecom.PhoneAccountHandle
import io.github.enricof64.eri.phone.domain.EmergencyNumbers
import io.github.enricof64.eri.phone.domain.SimUi
import io.github.enricof64.eri.phone.domain.SimState
import androidx.core.net.toUri
import android.telecom.TelecomManager
import android.telephony.TelephonyManager
import android.util.Log
import io.github.enricof64.eri.phone.domain.CallChannel
import io.github.enricof64.eri.phone.domain.DialAction
import io.github.enricof64.eri.phone.domain.DialPlan

/**
 * Places calls THROUGH THE SYSTEM (SPEC §189, P1): ERI Telefono is a secondary
 * dialer, the in-call screen stays the phone's own (Samsung's on the Fold, with
 * its recorder). Cellular = TelecomManager.placeCall (same as ACTION_CALL);
 * emergency numbers always go to the system dialer pre-filled.
 */
class PhoneCalls(context: Context, private val provider: PhoneProvider) {
    private val app = context.applicationContext

    /** What happened, for a toast / the after-call sheet. */
    sealed interface Outcome {
        data class Placed(val action: DialAction) : Outcome
        data class Failed(val reason: String) : Outcome
    }

    /** The SIM's answer OR the built-in list: a failure of the first never makes an emergency call ordinary. */
    fun isEmergency(number: String): Boolean = EmergencyNumbers.known(number) || runCatching {
        (app.getSystemService(Context.TELEPHONY_SERVICE) as TelephonyManager).isEmergencyNumber(number)
    }.getOrDefault(false)

    private val telecom get() = app.getSystemService(Context.TELECOM_SERVICE) as TelecomManager

    /** Call-capable SIMs (READ_PHONE_STATE); empty without the permission or with one SIM's worth of info. */
    @SuppressLint("MissingPermission") // checked
    fun sims(): List<SimUi> {
        if (!provider.has(Manifest.permission.READ_PHONE_STATE)) return emptyList()
        return runCatching {
            val def = runCatching { telecom.getDefaultOutgoingPhoneAccount(android.telecom.PhoneAccount.SCHEME_TEL)?.id }.getOrNull()
            val tmBase = app.getSystemService(Context.TELEPHONY_SERVICE) as TelephonyManager
            val accounts = telecom.callCapablePhoneAccounts
            val fromAccounts = accounts.mapIndexed { i, h ->
                val acct = telecom.getPhoneAccount(h)
                // «Solo chiamate di emergenza» / no service / off, per SIM (§189.25)
                val state = runCatching {
                    when (tmBase.createForPhoneAccountHandle(h)?.serviceState?.state) {
                        android.telephony.ServiceState.STATE_EMERGENCY_ONLY -> SimState.EMERGENCY_ONLY
                        android.telephony.ServiceState.STATE_OUT_OF_SERVICE -> SimState.NO_SERVICE
                        android.telephony.ServiceState.STATE_POWER_OFF -> SimState.OFF
                        else -> SimState.OK
                    }
                }.getOrDefault(SimState.OK)
                SimUi(h.id, acct?.label?.toString().orEmpty(), i, if (acct?.isEnabled == false) SimState.OFF else state, isDefault = h.id == def)
            }
            // §189.26 (owner's Fold): Telecom leaves out the SIM that is «solo emergenze», so the
            // chip vanished. The active subscriptions fill the list: a SIM without a call-capable
            // account is shown as unusable, never chosen.
            val subIdsWithAccount = accounts.mapNotNull { h -> runCatching { tmBase.getSubscriptionId(h) }.getOrNull() }.toSet()
            val extra = runCatching {
                app.getSystemService(android.telephony.SubscriptionManager::class.java).activeSubscriptionInfoList.orEmpty()
                    .filter { it.subscriptionId !in subIdsWithAccount }
                    .map { si ->
                        val st = runCatching { tmBase.createForSubscriptionId(si.subscriptionId).serviceState?.state }.getOrNull()
                        SimUi("sub:${si.subscriptionId}", si.displayName?.toString().orEmpty(), si.simSlotIndex,
                            if (st == android.telephony.ServiceState.STATE_POWER_OFF) SimState.OFF
                            else if (st == android.telephony.ServiceState.STATE_OUT_OF_SERVICE) SimState.NO_SERVICE else SimState.EMERGENCY_ONLY)
                    }
            }.getOrDefault(emptyList())
            io.github.enricof64.eri.phone.domain.SimPicker.merge(fromAccounts, extra)
        }.getOrDefault(emptyList())
    }

    /** Every call-capable account (for a call waiting for its SIM). */
    @SuppressLint("MissingPermission")
    fun handles(): List<PhoneAccountHandle> =
        if (!provider.has(Manifest.permission.READ_PHONE_STATE)) emptyList() else runCatching { telecom.callCapablePhoneAccounts }.getOrDefault(emptyList())

    @SuppressLint("MissingPermission")
    private fun handle(simId: String?): PhoneAccountHandle? =
        simId?.let { id -> runCatching { telecom.callCapablePhoneAccounts.firstOrNull { it.id == id } }.getOrNull() }

    fun plan(number: String, channel: CallChannel, simId: String? = null): DialAction = DialPlan.plan(
        number = number,
        channel = channel,
        isEmergency = isEmergency(number),
        canCall = provider.has(Manifest.permission.CALL_PHONE),
        installed = provider.installedWhatsApps(),
        voipRow = { pkg -> provider.whatsAppVoipRow(pkg, number) },
        defaultDialer = RoleGate.isDefault(app),
        simId = simId,
        clone = channel == CallChannel.WHATSAPP_CLONE && WhatsAppClone.find(app) != null,
        shell = channel == CallChannel.WHATSAPP_CLONE && shell?.shellReady() == true,
    )

    /** The Shizuku shell (set by the container): opens the clone's chat. */
    var shell: io.github.enricof64.eri.phone.recording.CallRecorderClient? = null

    @SuppressLint("MissingPermission") // checked by the plan (prefillOnly = no CALL_PHONE)
    fun execute(action: DialAction): Outcome = try {
        when (action) {
            is DialAction.Emergency -> emergency(action)
            is DialAction.Cellular ->
                if (action.prefillOnly) start(Intent(Intent.ACTION_DIAL, tel(action.number)))
                else telecom.placeCall(tel(action.number), Bundle().apply {
                    handle(action.simId)?.let { putParcelable(TelecomManager.EXTRA_PHONE_ACCOUNT_HANDLE, it) }
                })
            is DialAction.WhatsAppVoip -> start(
                Intent(Intent.ACTION_VIEW).setDataAndType(provider.voipRowUri(action.dataId), provider.mimeOf(action.dataId))
                    .setPackage(action.packageName),
            )
            is DialAction.WhatsAppClone -> {
                val c = WhatsAppClone.find(app) ?: return Outcome.Failed("no_app")
                val uri = "https://wa.me/${action.digits}"
                if (action.viaShell) shell?.openChatInUser(uri, "com.whatsapp", c.userId) { ok -> if (!ok) WhatsAppClone.openMain(app, c) }
                else if (!WhatsAppClone.openMain(app, c)) return Outcome.Failed("no_app")
            }
            is DialAction.WhatsAppChat -> start(
                Intent(Intent.ACTION_VIEW, "https://wa.me/${action.digits}".toUri()).apply { action.packageName?.let { setPackage(it) } },
            )
            is DialAction.Invalid -> return Outcome.Failed("invalid")
            is DialAction.SecretCode -> runCatching {
                (app.getSystemService(Context.TELEPHONY_SERVICE) as TelephonyManager).sendDialerSpecialCode(action.code)
            }.getOrElse { return Outcome.Failed("not_default") }
            DialAction.DeviceInfo -> start(Intent(android.provider.Settings.ACTION_DEVICE_INFO_SETTINGS))
        }
        Outcome.Placed(action)
    } catch (e: ActivityNotFoundException) {
        Log.w(TAG, "no app for ${action::class.simpleName}", e); Outcome.Failed("no_app")
    } catch (e: SecurityException) {
        Log.w(TAG, "call refused", e); Outcome.Failed("permission")
    }

    /** Long press on 1: the voicemail of the (default) SIM, through Telecom. */
    @SuppressLint("MissingPermission")
    fun voicemail(simId: String? = null): Outcome = try {
        telecom.placeCall(Uri.fromParts("voicemail", "", null), Bundle().apply {
            handle(simId)?.let { putParcelable(TelecomManager.EXTRA_PHONE_ACCOUNT_HANDLE, it) }
        })
        Outcome.Placed(DialAction.Cellular("voicemail", prefillOnly = false))
    } catch (e: SecurityException) { Outcome.Failed("permission") } catch (e: Exception) { Outcome.Failed("no_voicemail") }

    /**
     * Emergency: as the default dialer, Telecom places it (and binds the system dialer's
     * in-call UI too if ours fails); any error falls back to the system's dialer pre-filled.
     * This path never returns «failed» without having tried both.
     */
    @SuppressLint("MissingPermission")
    private fun emergency(a: DialAction.Emergency) {
        if (a.viaTelecom) {
            val ok = runCatching { telecom.placeCall(tel(a.number), Bundle()) }.isSuccess
            if (ok) return
        }
        try {
            start(Intent(Intent.ACTION_DIAL, tel(a.number)))
        } catch (e: ActivityNotFoundException) {
            telecom.placeCall(tel(a.number), Bundle())
        }
    }

    private fun tel(number: String): Uri = Uri.fromParts("tel", number, null)

    private fun start(i: Intent) = app.startActivity(i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))

    companion object { private const val TAG = "EriPhone" }
}
