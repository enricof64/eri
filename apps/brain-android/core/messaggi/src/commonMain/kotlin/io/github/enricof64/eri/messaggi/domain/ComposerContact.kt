// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi.domain

/** One Android address-book entry offered by the "Nuovo messaggio" composer's live filter
 * (Obj 1) — see `AndroidContactNameResolver.contactsSnapshot`. [number] is whatever the address
 * book stored (not necessarily E.164 yet; normalized only once the owner actually confirms a send). */
data class ComposerContact(val name: String, val number: String)
