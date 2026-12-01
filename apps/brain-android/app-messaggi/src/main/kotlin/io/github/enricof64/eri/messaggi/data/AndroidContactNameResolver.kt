// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.provider.ContactsContract.CommonDataKinds.Phone
import io.github.enricof64.eri.messaggi.domain.ComposerContact
import io.github.enricof64.eri.shared.calls.PhoneNumbers

/**
 * Resolves a bridge ghost's phone-shaped display name to the owner's own Android contact name (P3
 * punch list point 4) — the same address book `app-phone` reads (synced from Nextcloud via
 * DAVx5, confirmed by the owner), read the same way `PhoneProvider.contactsUnsafe()` does there, but
 * this module does not depend on `app-phone`: it is a small enough query to duplicate rather than
 * pull in a whole sibling app module for one lookup.
 *
 * Matching goes through [PhoneNumbers.matchKey] (last 9 digits), exactly the rule `wa-analisi`'s
 * `corpus.py` already uses for this same job — immune to which country-code prefix a contact's
 * card happens to use versus how WhatsApp/gmessages formatted the number.
 *
 * The contacts snapshot is read once and cached for this resolver's lifetime: a conversation
 * screen calls this once per distinct sender while it is open, not once per message, but the
 * Android address book does not change mid-session often enough to justify re-querying it.
 *
 * [nameFor] is called from inside `MatrixSyncEngine`'s `accLock` (it is what
 * [io.github.enricof64.eri.messaggi.domain.RoomAccumulator]'s own `resolveContact` ends up
 * calling) — so the FIRST such call, which has to run the actual `ContentResolver` query, would
 * otherwise hold that lock for as long as the query takes, blocking `markRead`/`loadOlder` on the
 * Main thread behind it. [preload] exists to do that same query ahead of time, off that lock
 * entirely (see `MessaggiContainer.preloadContacts`, called once READ_CONTACTS is actually
 * granted) — by the time any lock is involved, [loaded] is already `true` and [nameFor] is just a
 * map lookup. This class synchronizes itself too, since [preload] and [nameFor] can still race
 * from different dispatchers (IO vs. whichever thread is inside `accLock`). */
class AndroidContactNameResolver(context: Context) {
    private val app = context.applicationContext
    private val cache = HashMap<String, String>()
    private val cacheLock = Any()
    // Not `by lazy`: permission can be granted by the user *after* this resolver already tried
    // and failed once (the runtime prompt is async — see MainActivity), so the cache is filled on
    // the first call that finds the permission actually granted, not just the first call ever.
    @Volatile private var loaded = false

    private fun hasPermission(): Boolean =
        app.checkSelfPermission(Manifest.permission.READ_CONTACTS) == PackageManager.PERMISSION_GRANTED

    /** Does the actual (slow) contacts query now, synchronously — call this off any lock and off
     * the main thread (see the class doc). A no-op if the permission isn't granted yet or this
     * was already loaded. */
    fun preload() {
        if (loaded || !hasPermission()) return
        val loadedContacts = loadContacts()
        synchronized(cacheLock) {
            cache.putAll(loadedContacts)
            loaded = true
        }
    }

    /** `null` when contacts permission was never granted or nothing matches — the caller then
     * keeps whatever name the bridge already gave. */
    fun nameFor(phoneCandidate: String): String? {
        if (!loaded) preload()
        if (!loaded) return null
        val key = PhoneNumbers.matchKey(phoneCandidate) ?: return null
        return synchronized(cacheLock) { cache[key] }
    }

    private fun loadContacts(): Map<String, String> {
        if (!hasPermission()) return emptyMap()
        val out = LinkedHashMap<String, String>()
        runCatching {
            app.contentResolver.query(
                Phone.CONTENT_URI,
                arrayOf(Phone.DISPLAY_NAME_PRIMARY, Phone.NUMBER),
                null, null, null,
            )?.use { c ->
                while (c.moveToNext()) {
                    val name = c.getString(0)?.trim().orEmpty()
                    val number = c.getString(1)
                    if (name.isEmpty()) continue
                    val key = PhoneNumbers.matchKey(number) ?: continue
                    out.putIfAbsent(key, name)
                }
            }
        }
        return out
    }

    // Separate from [cache]/[loaded] above (which only ever need name-by-matchKey for a lookup):
    // the composer's live contact filter (Obj 1) needs the actual (name, number) pairs to list and
    // search, not a collapsed map. Loaded on its own, off the main thread (same contract as
    // [preload]: call from `Dispatchers.IO`), and cached for this resolver's lifetime for the same
    // reason [cache] is — the address book does not change mid-session often enough to justify
    // re-querying it every time the composer screen opens.
    @Volatile private var contactsSnapshot: List<ComposerContact>? = null

    /** Every (name, number) pair in the address book, one row per raw number (a contact with two
     * numbers appears twice — the composer's filter searches/shows them independently, same as
     * Android's own "Nuovo messaggio"), sorted by name. Empty without READ_CONTACTS — never
     * triggers the runtime prompt itself (see [MainActivity][io.github.enricof64.eri.messaggi.MainActivity]). */
    fun contactsSnapshot(): List<ComposerContact> {
        contactsSnapshot?.let { return it }
        if (!hasPermission()) return emptyList()
        val loaded = runCatching {
            val out = ArrayList<ComposerContact>()
            app.contentResolver.query(
                Phone.CONTENT_URI,
                arrayOf(Phone.DISPLAY_NAME_PRIMARY, Phone.NUMBER),
                null, null, "${Phone.DISPLAY_NAME_PRIMARY} ASC",
            )?.use { c ->
                while (c.moveToNext()) {
                    val name = c.getString(0)?.trim().orEmpty()
                    val number = c.getString(1)?.trim().orEmpty()
                    if (name.isEmpty() || number.isEmpty()) continue
                    out += ComposerContact(name, number)
                }
            }
            out
        }.getOrDefault(emptyList())
        contactsSnapshot = loaded
        return loaded
    }
}
