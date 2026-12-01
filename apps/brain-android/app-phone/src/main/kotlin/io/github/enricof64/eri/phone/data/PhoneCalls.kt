// SPDX-License-Identifier: AGPL-3.0-only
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
/** The SIM list and what each Android source returned (§189.28 «Diagnostica SIM»). */
data class SimSources(val merged: List<SimUi>, val log: List<String>)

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
    fun sims(): List<SimUi> = io.github.enricof64.eri.phone.domain.Safety.orElse(emptyList(),
        { android.util.Log.w("EriSim", "SIM list refused", it) }) { simSources().merged }

    /**
     * The SIMs, from every source Android offers (§189.28): a deactivated or emergency-only SIM
     * is missing from some of them on the owner's Fold, so each is read on its own and merged by
     * subscription id / slot. What each returned is kept for the «Diagnostica SIM» page and the log.
     */
    @SuppressLint("MissingPermission")
    fun simSources(): SimSources {
        val log = ArrayList<String>()
        if (!provider.has(Manifest.permission.READ_PHONE_STATE)) return SimSources(emptyList(), listOf("READ_PHONE_STATE: not granted"))
        val tmBase = app.getSystemService(Context.TELEPHONY_SERVICE) as TelephonyManager
        val sm = app.getSystemService(android.telephony.SubscriptionManager::class.java)
        fun stateOf(tm: TelephonyManager?): SimState = runCatching {
            when (tm?.serviceState?.state) {
                android.telephony.ServiceState.STATE_EMERGENCY_ONLY -> SimState.EMERGENCY_ONLY
                android.telephony.ServiceState.STATE_OUT_OF_SERVICE -> SimState.NO_SERVICE
                android.telephony.ServiceState.STATE_POWER_OFF -> SimState.OFF
                null -> SimState.OK
                else -> SimState.OK
            }
        }.getOrDefault(SimState.OK)
        val def = runCatching { telecom.getDefaultOutgoingPhoneAccount(android.telecom.PhoneAccount.SCHEME_TEL)?.id }.getOrNull()
        log += "defaultOutgoing: ${def ?: "none"}"
        val modems = runCatching { tmBase.activeModemCount }.getOrDefault(-1)
        log += "activeModemCount: $modems"

        // 1. call-capable PhoneAccounts (what Telecom can dial with)
        val accounts = runCatching { telecom.callCapablePhoneAccounts }.getOrElse { log += "callCapablePhoneAccounts: ${it.javaClass.simpleName}"; emptyList() }
        log += "callCapablePhoneAccounts: ${accounts.size}"
        val bySub = LinkedHashMap<Int, SimUi>()
        val noSub = ArrayList<SimUi>()
        accounts.forEachIndexed { i, h ->
            // SDK 37 wants READ_PHONE_NUMBERS here: a refusal must never take the app down
            val acct = runCatching { telecom.getPhoneAccount(h) }.getOrElse { log += "getPhoneAccount: ${it.javaClass.simpleName}"; null }
            val sub = runCatching { tmBase.getSubscriptionId(h) }.getOrDefault(-1)
            val tm = runCatching { tmBase.createForPhoneAccountHandle(h) }.getOrNull()
            val slot = runCatching { sm.getActiveSubscriptionInfo(sub)?.simSlotIndex }.getOrNull() ?: i
            val st = if (acct?.isEnabled == false) SimState.OFF else stateOf(tm)
            val ui = SimUi(h.id, acct?.label?.toString().orEmpty(), slot, st, isDefault = h.id == def)
            log += "  account ${mask(h.id)} sub=$sub slot=$slot label=«${ui.label}» state=$st default=${ui.isDefault}"
            if (sub >= 0) bySub[sub] = ui else noSub += ui
        }
        // 2. all PhoneAccounts (system API: usually refused, tried anyway)
        runCatching { telecom.javaClass.getMethod("getAllPhoneAccountHandles").invoke(telecom) as? List<*> }
            .onSuccess { log += "getAllPhoneAccountHandles: ${it?.size ?: 0}" }.onFailure { log += "getAllPhoneAccountHandles: refused" }
        // 3. subscriptions: active, then available / accessible (privileged, tried)
        fun addSubs(name: String, list: List<android.telephony.SubscriptionInfo>?) {
            log += "$name: ${list?.size ?: "refused"}"
            list.orEmpty().forEach { si ->
                log += "  sub ${si.subscriptionId} slot=${si.simSlotIndex} name=«${si.displayName}» carrier=«${si.carrierName}»"
                if (si.subscriptionId !in bySub) {
                    val tm = runCatching { tmBase.createForSubscriptionId(si.subscriptionId) }.getOrNull()
                    val st = stateOf(tm).let { if (it == SimState.OK) SimState.EMERGENCY_ONLY else it } // no call account = cannot call
                    bySub[si.subscriptionId] = SimUi("sub:${si.subscriptionId}", si.displayName?.toString().orEmpty(), si.simSlotIndex, st)
                }
            }
        }
        addSubs("activeSubscriptionInfoList", runCatching { sm.activeSubscriptionInfoList }.getOrNull())
        // getAvailableSubscriptionInfoList is a system API: by reflection, usually refused
        addSubs("availableSubscriptionInfoList", runCatching {
            @Suppress("UNCHECKED_CAST")
            sm.javaClass.getMethod("getAvailableSubscriptionInfoList").invoke(sm) as? List<android.telephony.SubscriptionInfo>
        }.getOrNull())
        addSubs("accessibleSubscriptionInfoList", runCatching { sm.accessibleSubscriptionInfoList }.getOrNull())
        // 4. slots without any subscription (a deactivated SIM): shown as off
        val known = (bySub.values + noSub).map { it.slot }.toSet()
        val empty = (0 until maxOf(modems, 0)).filter { it !in known }.map { SimUi("slot:$it", "", it, SimState.OFF) }
        val merged = io.github.enricof64.eri.phone.domain.SimPicker.merge(bySub.values.toList() + noSub, empty)
        log += "merged: " + merged.joinToString { "${it.slot}:${io.github.enricof64.eri.phone.domain.SimPicker.short(it)}/${it.state}" }
        android.util.Log.i("EriSim", log.joinToString("\n"))
        return SimSources(merged, log)
    }

    /** Ids and numbers are masked on the diagnostic page (screenshots get shared). */
    private fun mask(s: String): String = if (s.length <= 4) s else "…" + s.takeLast(4)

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

    /** §189.33: a video call (the carrier's ViLTE) through Telecom, on [simId]'s account when known. */
    @SuppressLint("MissingPermission")
    fun video(number: String, simId: String? = null): Boolean = provider.has(Manifest.permission.CALL_PHONE) && runCatching {
        telecom.placeCall(tel(number), Bundle().apply {
            putInt(TelecomManager.EXTRA_START_CALL_WITH_VIDEO_STATE, android.telecom.VideoProfile.STATE_BIDIRECTIONAL)
            handle(simId)?.let { putParcelable(TelecomManager.EXTRA_PHONE_ACCOUNT_HANDLE, it) }
        })
        true
    }.getOrDefault(false)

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
    } catch (e: RuntimeException) {
        // anything else the platform throws (IllegalArgument, UnsupportedOperation…): a message, not a crash
        Log.w(TAG, "call failed", e); Outcome.Failed("error")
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
        // the system dialer pre-filled; failing that, Telecom directly — each attempt guarded, never a crash
        if (runCatching { start(Intent(Intent.ACTION_DIAL, tel(a.number))) }.isSuccess) return
        runCatching { telecom.placeCall(tel(a.number), Bundle()) }.onFailure { Log.e(TAG, "emergency: both paths refused", it) }
    }

    private fun tel(number: String): Uri = Uri.fromParts("tel", number, null)

    private fun start(i: Intent) = app.startActivity(i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))

    companion object { private const val TAG = "EriPhone" }
}
