// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

/** Recipient suggestions from the phone's own address book and from the server's: one list, each address once, the phone first. */
object ContactMerge {
    const val MAX = 8

    fun merge(phone: List<ContactSuggestion>, server: List<ContactSuggestion>, max: Int = MAX): List<ContactSuggestion> {
        val seen = mutableSetOf<String>()
        val out = mutableListOf<ContactSuggestion>()
        for (c in phone + server) {
            val fresh = c.addresses.filter { a -> MailQuote.isAddress(a) && seen.add(a.trim().lowercase()) }
            if (fresh.isNotEmpty()) out += c.copy(addresses = fresh)
            if (out.size >= max) break
        }
        return out
    }
}
