// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.domain

/**
 * One way the "Nuovo messaggio" composer (Obj 1/2) can send a brand new message — the "Con:"
 * chip's options. Either an already-discovered bridge login ([Bridge]: a WhatsApp number or the
 * one shared SMS/RCS bridge entry — see [MessagingAccount]), or the native-SMS bypass ([NativeSms]:
 * Obj 2, Android's own `SmsManager` on a specific SIM, never touching the `mautrix-gmessages`
 * bridge at all — the only way to pick a SIM explicitly, since the bridge inherits whatever SIM
 * Google itself decided per conversation and exposes no API to override that).
 *
 * [id] is a stable key for persisting "last used channel" ([label]/display text is not: it can
 * change if a WhatsApp login is renamed) and for the `?:`-equality checks the UI needs.
 */
sealed interface ComposerChannel {
    val id: String
    val label: String

    data class Bridge(val account: MessagingAccount) : ComposerChannel {
        override val id: String get() = account.categoryId
        override val label: String get() = when (account.source) {
            RoomSource.WHATSAPP -> "WhatsApp ${account.label}"
            RoomSource.SMS_RCS -> account.label
            RoomSource.INSTAGRAM -> account.label
            RoomSource.OTHER -> account.label
        }
    }

    /** [simLabel] is whatever the chosen [android.telephony.SubscriptionInfo] calls itself
     * (carrier name, or a short "IT"/"FR" derived from [android.telephony.SubscriptionInfo.getCountryIso]
     * when the carrier name is blank) — never a hardcoded number, see `NativeSmsChannels`. */
    data class NativeSms(val subscriptionId: Int, val simLabel: String) : ComposerChannel {
        override val id: String get() = "$NATIVE_SMS_ID_PREFIX$subscriptionId"
        override val label: String get() = "SMS $simLabel · solo SMS"
    }

    companion object {
        const val NATIVE_SMS_ID_PREFIX = "native-sms:"
    }
}
