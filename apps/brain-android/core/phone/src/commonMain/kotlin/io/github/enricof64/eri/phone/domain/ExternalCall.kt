// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.domain

/**
 * SPEC §189.31: a call another ERI app asks ERI Telefono to place — ERI Chat's car pill
 * (Android Auto) or ERI Brain's pill — so the person's per-contact choices hold everywhere:
 * the channel (cellular / WhatsApp / Business / clone, synced with the server's
 * `phone_contact_channels`) and the SIM (this phone's). Pure: the receiver only runs it.
 *
 * No screen is assumed (in the car the phone is in a pocket): a cellular call goes through
 * Telecom (Android Auto shows it), a WhatsApp call needs an activity, which an app may not
 * start from the background — the Shizuku shell may. Without it the answer says so, and the
 * assistant can offer the cellular call: never a silent switch of channel.
 */
object ExternalCall {
    /** `via` of the `call` tool → the channel; null/blank = the contact's own preference. */
    fun channel(via: String?, preferred: CallChannel): CallChannel {
        val v = via?.trim()?.lowercase().orEmpty()
        if (v.isEmpty()) return if (preferred == CallChannel.WHATSAPP_ASK) CallChannel.WHATSAPP else preferred
        return when (v) {
            "cell", "cellular", "sim" -> CallChannel.CELLULAR
            "whatsapp", "whatsapp_ask" -> CallChannel.WHATSAPP
            "whatsapp_business", "business" -> CallChannel.WHATSAPP_BUSINESS
            "whatsapp_clone", "clone" -> CallChannel.WHATSAPP_CLONE
            else -> preferred
        }
    }

    sealed interface Route {
        /** Through Telecom (cellular, emergency excluded upstream): fine with no screen. */
        data class Telecom(val action: DialAction.Cellular) : Route
        /** A WhatsApp call row opened by the shell. */
        data class ShellWhatsApp(val action: DialAction.WhatsAppVoip) : Route
        data class Fail(val reason: String) : Route
    }

    /**
     * What to do with the planned [action] when no screen can be assumed. [explicit] = the
     * request named the channel («su WhatsApp»): then a plan that fell back to cellular (no
     * WhatsApp, no international number) fails instead of switching channel.
     */
    fun route(action: DialAction, shellReady: Boolean, explicit: Boolean = false): Route = when (action) {
        is DialAction.Cellular -> when {
            action.prefillOnly -> Route.Fail(NOT_DEFAULT)
            explicit && action.fellBackFrom?.isWhatsApp == true -> Route.Fail(NO_WHATSAPP)
            else -> Route.Telecom(action)
        }
        is DialAction.WhatsAppVoip -> if (shellReady) Route.ShellWhatsApp(action) else Route.Fail(NEEDS_SHIZUKU)
        // the clone has no call row ERI can open; the chat is not a call
        is DialAction.WhatsAppClone, is DialAction.WhatsAppChat -> Route.Fail(NO_CALL_ROW)
        is DialAction.Emergency -> Route.Fail(EMERGENCY)
        is DialAction.Invalid -> Route.Fail(INVALID)
        else -> Route.Fail(INVALID)
    }

    // English, model-facing (the assistant explains it in Italian)
    const val NEEDS_SHIZUKU = "a WhatsApp call needs the phone screen or Shizuku running on the phone; offer a cellular call"
    const val NO_CALL_ROW = "this contact has no WhatsApp call entry on this phone (or it is in the clone): offer a cellular call"
    const val NO_WHATSAPP = "WhatsApp is not available for this number on this phone: offer a cellular call"
    const val NOT_DEFAULT = "ERI Telefono cannot place calls by itself without the phone permission"
    const val EMERGENCY = "emergency numbers are dialled by the person, never by the assistant"
    const val INVALID = "not a number that can be called"
}
