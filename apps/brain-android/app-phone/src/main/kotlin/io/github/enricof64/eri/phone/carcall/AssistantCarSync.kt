// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.carcall

import android.app.role.RoleManager
import android.content.Context
import android.util.Log
import androidx.core.content.edit
import io.github.enricof64.eri.phone.PhoneContainer
import io.github.enricof64.eri.phone.data.AssistantCarContactStore
import io.github.enricof64.eri.phone.domain.AssistantCarContact
import io.github.enricof64.eri.shared.profile.assistantName

/**
 * The opt-in «Show the assistant as a contact (for the car)» and the one place that keeps the address book in line with it.
 * [sync] is cheap and idempotent: call it at start, on resume, after the name refresh, when the switch changes and when the
 * profile changes. It creates, renames or removes the contact as [AssistantCarContact.plan] decides.
 */
object AssistantCarSync {
    private const val TAG = "EriCarContact"
    private const val PREFS = "assistant_car"
    private const val KEY_ON = "contact_on"
    private const val KEY_CARD_NUMBERS = "card_numbers"
    private const val KEY_CARD_ID = "card_contact_id"

    fun enabled(context: Context): Boolean =
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getBoolean(KEY_ON, false)

    fun setEnabled(context: Context, on: Boolean) =
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit { putBoolean(KEY_ON, on) }

    /** Is this app the call-redirection app? Without it a tap on the contact would try to dial the reserved number. */
    fun redirectionRoleHeld(context: Context): Boolean = runCatching {
        val rm = context.getSystemService(RoleManager::class.java)
        rm.isRoleAvailable(ROLE_CALL_REDIRECTION) && rm.isRoleHeld(ROLE_CALL_REDIRECTION)
    }.getOrDefault(false)

    fun redirectionRoleAvailable(context: Context): Boolean =
        runCatching { context.getSystemService(RoleManager::class.java).isRoleAvailable(ROLE_CALL_REDIRECTION) }.getOrDefault(false)

    fun roleIntent(context: Context) = runCatching {
        context.getSystemService(RoleManager::class.java).createRequestRoleIntent(ROLE_CALL_REDIRECTION)
    }.getOrNull()

    /** The contact id of the server's assistant card (seen at the last sync), or -1: the app's own lists hide it, the pinned tile already is the assistant. */
    fun cardContactId(context: Context): Long =
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getLong(KEY_CARD_ID, -1L)

    /** The numbers of the server's assistant card that calls are redirected for (empty unless the switch, the role and a profile are all there). */
    fun cardNumbers(context: Context): Set<String> =
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getStringSet(KEY_CARD_NUMBERS, emptySet()).orEmpty()

    @Synchronized
    fun sync(app: PhoneContainer) {
        val ctx = app.context
        val store = AssistantCarContactStore(ctx)
        val signedIn = app.profiles.state.value.active != null
        // the server's own card (SPEC 1005), when the person turned «Contact card» on and the contacts sync delivered it
        val card = store.findSyncedCard()
        if (AssistantCarContact.shouldStar(card) && store.canWrite() && card != null) {
            Log.i(TAG, "sync: starring the server's card")
            store.starContact(card.contactId)
        }
        val roleHeld = redirectionRoleHeld(ctx)
        ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit {
            putLong(KEY_CARD_ID, card?.contactId ?: -1L)
            putStringSet(KEY_CARD_NUMBERS, AssistantCarContact.redirectNumbers(card, enabled(ctx), roleHeld, signedIn))
        }
        val action = AssistantCarContact.plan(
            enabled = enabled(ctx), canWrite = store.canWrite(), redirectionRoleHeld = roleHeld,
            signedIn = signedIn, assistantName = app.profiles.assistantName(), existing = store.find(), syncedCard = card,
        )
        if (action != AssistantCarContact.Action.None) {
            Log.i(TAG, "sync: ${action::class.simpleName}")
            store.apply(action)
        }
    }

    /** `android.app.role.CALL_REDIRECTION` (RoleManager.ROLE_CALL_REDIRECTION, API 29; spelled out so lint need not know it). */
    const val ROLE_CALL_REDIRECTION = "android.app.role.CALL_REDIRECTION"
}
