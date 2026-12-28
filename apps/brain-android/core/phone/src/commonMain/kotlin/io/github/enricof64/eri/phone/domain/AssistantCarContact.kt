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

    /** Only the reserved number is ever taken over; every other call goes out untouched. */
    fun redirect(handleNumber: String?): Redirect = if (isReserved(handleNumber)) Redirect.HANDLE_AS_ASSISTANT else Redirect.PASS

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
     */
    fun plan(enabled: Boolean, canWrite: Boolean, redirectionRoleHeld: Boolean, signedIn: Boolean, assistantName: String?, existing: Existing?): Action {
        val wanted = enabled && canWrite && redirectionRoleHeld && signedIn
        if (!wanted) return if (existing != null && canWrite) Action.Remove(existing.rawContactId) else Action.None
        val name = AssistantFavourite.displayName(assistantName)
        return when {
            existing == null -> Action.Create(name)
            existing.name != name || !existing.starred || !existing.numberOk -> Action.Update(existing.rawContactId, name)
            else -> Action.None
        }
    }
}
