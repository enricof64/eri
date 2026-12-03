// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.data

import android.content.Context
import androidx.core.content.edit

/**
 * The number the person picked as THE one of a contact (favourites call it, the Chiama tile uses it). Device-bound and
 * permission-free (no WRITE_CONTACTS): contactId → number as typed in the address book. Read by [PhoneProvider] when it
 * orders a contact's numbers ([io.github.enricof64.eri.phone.domain.NumberOrder]).
 */
class FavouriteNumberStore(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("phone_favourite_numbers", Context.MODE_PRIVATE)

    fun get(contactId: Long): String? = runCatching { prefs.getString(contactId.toString(), null) }.getOrNull()

    fun set(contactId: Long, number: String) { runCatching { prefs.edit { putString(contactId.toString(), number) } } }
}
