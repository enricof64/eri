// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.domain

import io.github.enricof64.eri.shared.model.AssistantNames

/**
 * The permanent Favourites entry named after the person's assistant: a tap starts a voice call
 * with it, inside this app. Pure model (no Android): the row, its place in the list, the search match and what
 * a tap does. Nothing here is stored: the name is read from the cached profile (`/v1/me`
 * `assistant_name`) each time, so a recent or a search never keeps a private copy.
 */
object AssistantFavourite {
    /** Name shown when the profile has none yet (or the server value is not acceptable). */
    const val DEFAULT_NAME = "ERI"

    /** Stable list key of the pinned row. */
    const val ROW_KEY = "assistant"

    /** The queries shorter than this do not surface the row in the keypad search (one digit matches half the alphabet). */
    const val MIN_QUERY = 2

    /** The name to show: the cached one when it passes the shared checks, else [DEFAULT_NAME]. Never blank. */
    fun displayName(cached: String?): String = AssistantNames.acceptFromServer(cached) ?: DEFAULT_NAME

    /** Longest wait for `/v1/me` when refreshing the name: the dialer never waits on the server. */
    const val REFRESH_TIMEOUT_MS = 4_000L

    /** Minimum gap between two refreshes (tab switches and resumes would otherwise ask every time). */
    const val REFRESH_MIN_GAP_MS = 30_000L

    /** Is a new `/v1/me` read worth making? Always on the first try ([lastAtMs] null), and again after [REFRESH_MIN_GAP_MS] (or if the clock went back). */
    fun refreshDue(lastAtMs: Long?, nowMs: Long): Boolean =
        lastAtMs == null || nowMs < lastAtMs || nowMs - lastAtMs >= REFRESH_MIN_GAP_MS

    /** One entry of the Favourites list: the pinned assistant or a starred contact. */
    sealed interface Item {
        data class Assistant(val name: String) : Item
        data class Contact(val contact: PhoneContact) : Item
    }

    /** The Favourites list: the assistant ALWAYS first (pinned, not removable), then the starred contacts in their order. */
    fun items(contacts: List<PhoneContact>, cachedName: String?): List<Item> =
        listOf<Item>(Item.Assistant(displayName(cachedName))) + contacts.filter { it.starred }.map { Item.Contact(it) }

    /** Does the keypad query (T9 digits) match the assistant's name, the way a contact's name would? */
    fun matchesQuery(query: String, cachedName: String?): Boolean {
        val q = query.filter { it in '0'..'9' }
        if (q.length < MIN_QUERY) return false
        return T9.match(q, PhoneContact(0, displayName(cachedName), emptyList()))?.nameRange != null
    }

    /**
     * What a tap on the row does. [START_CALL]: the voice call runs INSIDE ERI Telefono (its own call screen, same
     * assistant socket as the Assist pill). [CHAT_CALL]: no account here, but ERI Chat is installed: its voice mode.
     * [NO_ACCOUNT]: neither, say so.
     */
    enum class Tap { START_CALL, CHAT_CALL, NO_ACCOUNT }

    fun tap(hasProfile: Boolean, chatInstalled: Boolean): Tap = when {
        hasProfile -> Tap.START_CALL
        chatInstalled -> Tap.CHAT_CALL
        else -> Tap.NO_ACCOUNT
    }
}
