// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.domain

import io.github.enricof64.eri.shared.calls.PhoneNumbers

/**
 * Which number a contact gets in Favourites. A contact with one number needs no question; with several the person picks
 * ([Ask]), and [Ask.preselected] is only the number the contact already calls (the stored choice, the address book's
 * default or the first mobile — [NumberOrder]), never a guess of ours.
 */
object FavouriteNumberChoice {
    sealed interface Decision {
        /** One distinct number (or none): star straight away; [number] is null when there is nothing to store. */
        data class Direct(val number: String?) : Decision
        /** Several distinct numbers: show the picker. [preselected] indexes [options], or is -1. */
        data class Ask(val options: List<LabelledValue>, val preselected: Int) : Decision
    }

    /** [phones] as the contact page lists them, [ordered] = [PhoneContact.numbers] (first = the one calls use today). */
    fun decide(phones: List<LabelledValue>, ordered: List<String>): Decision {
        val distinct = ArrayList<LabelledValue>()
        for (p in phones) {
            if (p.value.isBlank()) continue
            if (distinct.none { it.value == p.value || PhoneNumbers.same(it.value, p.value) }) distinct += p
        }
        if (distinct.size <= 1) return Decision.Direct(distinct.firstOrNull()?.value ?: ordered.firstOrNull())
        val main = ordered.firstOrNull()
        val pre = if (main == null) -1 else distinct.indexOfFirst { it.value == main || PhoneNumbers.same(it.value, main) }
        return Decision.Ask(distinct, pre)
    }
}
