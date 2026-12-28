// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.domain

/**
 * «Show the assistant as a contact (for the car)»: the pure decisions. Android Auto's phone screen is driven by the
 * device's starred contacts and by Telecom calls, not by this app's Favourites tile, so (opt-in) the assistant is
 * written once into the address book as a starred contact whose only number is [RESERVED_NUMBER]. A call to that
 * number is caught by the call-redirection service BEFORE it reaches the network and becomes a voice session with
 * the assistant instead. Nothing here touches Android; the platform part only executes what these functions decide.
 */
object AssistantCarContact {
    /**
     * The synthetic number of the contact. +999 is the ITU's reserved (unassigned) country code, so even if the
     * redirection did not run (role revoked while the contact was still there) the carrier has nothing to route:
     * the call fails, it never reaches a real person. Never shown or sent anywhere outside the phone.
     */
    const val RESERVED_NUMBER = "+9990000000"
    private const val RESERVED_DIGITS = "9990000000"

    /** Marks the raw contact as ours (RawContacts.SOURCE_ID), so it can be found, renamed and removed. */
    const val SOURCE_ID = "eri.assistant.car.v1"

    /** Is [raw] (any spelling Telecom may hand over: `+999 000 0000`, `00999…`, `tel:` stripped) the reserved number? */
    fun isReserved(raw: String?): Boolean {
        val d = raw.orEmpty().filter { it in '0'..'9' }.removePrefix("00")
        return d == RESERVED_DIGITS
    }

    /** What the redirection service does with an outgoing call. */
    enum class Redirect { PASS, HANDLE_AS_ASSISTANT }

    /**
     * Only the reserved number, and the numbers of the server's own assistant card ([redirectNumbers], at most a couple), are ever taken
     * over; every other call goes out untouched.
     */
    fun redirect(handleNumber: String?, cardNumbers: Set<String> = emptySet()): Redirect =
        if (isReserved(handleNumber) || cardNumbers.any { sameNumber(handleNumber, it) }) Redirect.HANDLE_AS_ASSISTANT else Redirect.PASS

    /** The same number in two spellings: all digits equal, or (both at least 9 digits) the last 9 digits equal. */
    fun sameNumber(a: String?, b: String?): Boolean {
        val x = a.orEmpty().filter { it in '0'..'9' }
        val y = b.orEmpty().filter { it in '0'..'9' }
        if (x.isEmpty() || y.isEmpty()) return false
        return x == y || (x.length >= 9 && y.length >= 9 && x.takeLast(9) == y.takeLast(9))
    }

    /**
     * The assistant's card made by the SERVER (SPEC 1005: eri-pim writes a vCard with `X-ERI-ASSISTANT:1`, `X-ERI-FAVORITE:1`, the
     * assistant's number and a call endpoint; the contacts sync puts it in the person's address book). Read from the address book.
     */
    data class SyncedCard(val contactId: Long, val starred: Boolean, val favouriteMarker: Boolean, val numbers: List<String>)

    /** Star the server's card locally: vCard has no starred field, so the server writes `X-ERI-FAVORITE:1` and the phone does the starring. */
    fun shouldStar(card: SyncedCard?): Boolean = card != null && card.favouriteMarker && !card.starred

    /**
     * The numbers of the server's card that a call is redirected for, kept on the phone only: while the switch is on, the role is held and a
     * profile is signed in (the same conditions as the local contact), otherwise none, so a call to the card then goes out as it always did.
     */
    fun redirectNumbers(card: SyncedCard?, enabled: Boolean, redirectionRoleHeld: Boolean, signedIn: Boolean): Set<String> =
        if (card != null && enabled && redirectionRoleHeld && signedIn) card.numbers.filter { it.any { c -> c.isDigit() } }.toSet() else emptySet()

    /** The contact as found in the address book. */
    data class Existing(val rawContactId: Long, val name: String?, val starred: Boolean, val numberOk: Boolean)

    sealed interface Action {
        data object None : Action
        data class Create(val name: String) : Action
        /** Name changed (the assistant was renamed), or the star / number was lost. */
        data class Update(val rawContactId: Long, val name: String) : Action
        data class Remove(val rawContactId: Long) : Action
    }

    /**
     * What to do now. The contact must exist only while ALL of these hold: the person switched it on, the app may write
     * contacts, the call-redirection role is held (without it a tap would try to dial the number) and a profile is
     * signed in (without it the call could not start). Otherwise it is removed. [assistantName] is the cached profile
     * name; it is never stored apart from the contact itself.
     *
     * **Precedence.** When the server's own card is in the address book ([SyncedCard]), it WINS: it owns the name, the picture, the star
     * and the number, so no local contact is made (it would be a duplicate) and an existing local one is removed. The car path then
     * works on the card's number ([redirectNumbers]). Without a card the local contact is the fallback, as before.
     */
    fun plan(
        enabled: Boolean, canWrite: Boolean, redirectionRoleHeld: Boolean, signedIn: Boolean, assistantName: String?, existing: Existing?,
        syncedCard: SyncedCard? = null,
    ): Action {
        val wanted = enabled && canWrite && redirectionRoleHeld && signedIn && syncedCard == null
        if (!wanted) return if (existing != null && canWrite) Action.Remove(existing.rawContactId) else Action.None
        val name = AssistantFavourite.displayName(assistantName)
        return when {
            existing == null -> Action.Create(name)
            existing.name != name || !existing.starred || !existing.numberOk -> Action.Update(existing.rawContactId, name)
            else -> Action.None
        }
    }
}
