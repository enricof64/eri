// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.domain

/** «Add to existing contact» picker (SPEC §319): search the contacts the app already loaded by name or number. */
object ContactPicker {
    fun filter(contacts: List<PhoneContact>, query: String): List<PhoneContact> {
        val q = query.trim().lowercase()
        if (q.isEmpty()) return contacts.sortedBy { it.name.lowercase() }
        val digits = q.filter(Char::isDigit)
        return contacts.filter { ct ->
            ct.name.lowercase().contains(q) || (digits.length >= 3 && ct.numbers.any { it.filter(Char::isDigit).contains(digits) })
        }.sortedBy { it.name.lowercase() }
    }
}
