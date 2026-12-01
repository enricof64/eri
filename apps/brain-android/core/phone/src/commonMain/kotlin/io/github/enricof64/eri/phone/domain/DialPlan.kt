// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.domain

import io.github.enricof64.eri.shared.calls.PhoneNumbers

/**
 * How a contact is called (SPEC §189.4). The choice is the person's and syncs
 * through `/v1/app/settings` (`phone_contact_channels`); what is installed is
 * the phone's, so the plan falls back to the cellular network when the chosen
 * app is missing here.
 */
enum class CallChannel(val wire: String, val packageName: String?) {
    CELLULAR("cell", null),
    WHATSAPP("whatsapp", "com.whatsapp"),
    WHATSAPP_BUSINESS("whatsapp_business", "com.whatsapp.w4b"),
    /**
     * «Chiedi»: an intent no package pinned, so Samsung's Dual Messenger chooser
     * offers the cloned WhatsApp (Android user 95) next to the main one. An app
     * cannot target another Android user itself (INTERACT_ACROSS_USERS is
     * signature-only), so this is the only way to reach the clone.
     */
    WHATSAPP_ASK("whatsapp_ask", null),
    /**
     * The Samsung Dual Messenger copy of WhatsApp (another Android user, usually 95). Not
     * reachable by package from this user: through Shizuku (`am start --user N`, the shell
     * may start activities in other users) to the chat, else the clone's main screen via
     * LauncherApps (SPEC §189.17).
     */
    WHATSAPP_CLONE("whatsapp_clone", null);

    val isWhatsApp: Boolean get() = this != CELLULAR

    companion object {
        fun fromWire(s: String?): CallChannel = entries.firstOrNull { it.wire == s } ?: CELLULAR
        val WHATSAPP_PACKAGES = listOf("com.whatsapp", "com.whatsapp.w4b")
    }
}

/** What pressing «Chiama» does. Executed by `PhoneCalls`; decided here, without Android. */
sealed interface DialAction {
    /** Through Telecom (`placeCall` / ACTION_CALL). [prefillOnly] = no CALL_PHONE: the system dialer opens with the number. */
    data class Cellular(val number: String, val prefillOnly: Boolean, val fellBackFrom: CallChannel? = null, val simId: String? = null) : DialAction
    /**
     * Emergency numbers never go through an app's choice (no WhatsApp, no SIM preference).
     * As a secondary dialer: the system dialer pre-filled (ACTION_DIAL; ACTION_CALL cannot
     * place them). As the DEFAULT dialer ([viaTelecom]): `placeCall` directly — Telecom
     * lets the default dialer place emergency calls, and ACTION_DIAL would come back to us.
     */
    data class Emergency(val number: String, val viaTelecom: Boolean = false) : DialAction
    /** WhatsApp's own «voice call» row of the contact (what the system Contacts app fires). */
    data class WhatsAppVoip(val packageName: String, val dataId: Long) : DialAction
    /** The Dual Messenger clone: [viaShell] = the chat through Shizuku; else its main screen (LauncherApps). */
    data class WhatsAppClone(val digits: String, val viaShell: Boolean) : DialAction
    /** The chat (`https://wa.me/<digits>`) in [packageName] or, null, in the chooser: one tap on the phone icon from there. */
    data class WhatsAppChat(val packageName: String?, val digits: String) : DialAction
    data class Invalid(val number: String) : DialAction
    /** `*#*#code#*#*`: a secret code, sent to the apps that listen for it (default dialer only). */
    data class SecretCode(val code: String) : DialAction
    /** `*#06#`: the IMEI is not readable by apps — the system's device info page. */
    data object DeviceInfo : DialAction
}

object DialPlan {
    /**
     * [voipRow] = the id of the contact's WhatsApp «voice call» data row in
     * that package's raw contacts (null when WhatsApp has not synced it, or the
     * contacts permission is missing).
     */
    fun plan(
        number: String,
        channel: CallChannel,
        isEmergency: Boolean,
        canCall: Boolean,
        installed: Set<String>,
        voipRow: (String) -> Long? = { null },
        defaultCc: String = PhoneNumbers.DEFAULT_CC,
        /** ERI Telefono holds ROLE_DIALER (P2). */
        defaultDialer: Boolean = false,
        /** The SIM (PhoneAccountHandle id) chosen for this call or contact; null = the system's. */
        simId: String? = null,
        /** A Dual Messenger WhatsApp exists (LauncherApps sees it in another profile). */
        clone: Boolean = false,
        /** Shizuku is running and allows ERI (the shell can open the clone's chat). */
        shell: Boolean = false,
    ): DialAction {
        val n = number.trim()
        if (isEmergency) return DialAction.Emergency(n, viaTelecom = defaultDialer)
        if (n.isEmpty() || n.none { it.isDigit() }) return DialAction.Invalid(n)
        fun cell(from: CallChannel? = null) = DialAction.Cellular(n, prefillOnly = !canCall, fellBackFrom = from, simId = simId)
        // codes, not numbers: never WhatsApp, never a contact's channel
        when (Mmi.kind(n)) {
            Mmi.Kind.SECRET -> return DialAction.SecretCode(Mmi.secretCode(n)!!)
            Mmi.Kind.IMEI -> return DialAction.DeviceInfo
            Mmi.Kind.MMI -> return cell()
            Mmi.Kind.NONE -> Unit
        }
        if (!channel.isWhatsApp) return cell()
        // wa.me wants the international digits without + or 00
        val e164 = PhoneNumbers.toE164(n, defaultCc) ?: return cell(channel)
        val digits = e164.removePrefix("+")
        if (channel == CallChannel.WHATSAPP_CLONE) {
            return when {
                clone -> DialAction.WhatsAppClone(digits, viaShell = shell)
                installed.any { it in CallChannel.WHATSAPP_PACKAGES } -> DialAction.WhatsAppChat(null, digits)
                else -> cell(channel)
            }
        }
        return when (val pkg = channel.packageName) {
            null -> if (installed.any { it in CallChannel.WHATSAPP_PACKAGES }) DialAction.WhatsAppChat(null, digits) else cell(channel)
            else -> if (pkg !in installed) cell(channel)
            else voipRow(pkg)?.let { DialAction.WhatsAppVoip(pkg, it) } ?: DialAction.WhatsAppChat(pkg, digits)
        }
    }
}

/** The per-contact choices, keyed like the caller index (last 9 digits): a number written two ways is one key. */
object ChannelChoices {
    fun keyOf(number: String): String? = PhoneNumbers.matchKey(number)

    fun channelFor(choices: Map<String, String>, numbers: List<String>): CallChannel =
        numbers.firstNotNullOfOrNull { n -> keyOf(n)?.let { choices[it] } }?.let { CallChannel.fromWire(it) } ?: CallChannel.CELLULAR

    /** [choices] with [channel] for every number of the contact; CELLULAR removes the key (the default). */
    fun set(choices: Map<String, String>, numbers: List<String>, channel: CallChannel): Map<String, String> {
        val keys = numbers.mapNotNull { keyOf(it) }
        val out = choices.toMutableMap()
        keys.forEach { if (channel == CallChannel.CELLULAR) out.remove(it) else out[it] = channel.wire }
        return out
    }
}
