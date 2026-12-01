// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.wiki

import android.content.Context
import io.github.enricof64.eri.shared.profile.KeyValueStorage

/**
 * The wiki's offline cache on Android: a preferences file of its own (not the profiles' file: pages are far bigger than a token),
 * never backed up (the apps turn backup off). Shared by every app that hosts the wiki, each in its own sandbox.
 */
class AndroidWikiStorage(context: Context) : KeyValueStorage {
    private val prefs = context.applicationContext.getSharedPreferences("eri_wiki_cache", Context.MODE_PRIVATE)
    override fun getString(key: String): String? = prefs.getString(key, null)
    override fun putString(key: String, value: String?) {
        prefs.edit().apply { if (value == null) remove(key) else putString(key, value) }.apply()
    }
}
