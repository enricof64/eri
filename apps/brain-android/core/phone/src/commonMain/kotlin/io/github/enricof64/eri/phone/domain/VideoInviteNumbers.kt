// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.domain

import io.github.enricof64.eri.shared.calls.PhoneNumbers

/**
 * Which numbers of a person can receive a video-call invite by SMS or WhatsApp: the mobiles first; only when there
 * is none, any number that can take an SMS; only when there is still none, the [fallback] (the number of the call
 * in progress, or of the card). Duplicates (same number written two ways) are one entry. More than one = the UI asks.
 */
object VideoInviteNumbers {
    fun candidates(phones: List<LabelledValue>, fallback: List<String> = emptyList()): List<String> {
        fun distinct(l: List<String>): List<String> {
            val out = ArrayList<String>()
            for (n in l) if (n.isNotBlank() && out.none { it == n || PhoneNumbers.same(it, n) }) out += n
            return out
        }
        val mobiles = distinct(phones.filter { PhoneKinds.isMobile(it.typeCode) }.map { it.value })
        if (mobiles.isNotEmpty()) return mobiles
        val sms = distinct(phones.filter { PhoneKinds.canSms(it.typeCode) }.map { it.value })
        if (sms.isNotEmpty()) return sms
        return distinct(fallback)
    }
}
