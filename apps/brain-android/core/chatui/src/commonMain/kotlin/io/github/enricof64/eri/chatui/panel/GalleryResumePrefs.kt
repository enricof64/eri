// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui.panel

import io.github.enricof64.eri.shared.profile.KeyValueStorage

/** «Resume the last chat» of the agent gallery (SPEC §17.6): the person's choice, kept between visits and launches. */
interface GalleryResumePrefs {
    fun get(): Boolean
    fun set(on: Boolean)
}

/** Kept for as long as the object lives (a fixture run, or a host with no storage). */
class MemoryGalleryResumePrefs(private var on: Boolean = false) : GalleryResumePrefs {
    override fun get() = on
    override fun set(on: Boolean) { this.on = on }
}

/** The same in the app's key-value storage, one value per profile (`eri.chat.gallery_resume.<profile>`, as Android keeps it per install). */
class KeyValueGalleryResumePrefs(private val storage: KeyValueStorage, profileId: String) : GalleryResumePrefs {
    private val key = "eri.chat.gallery_resume.$profileId"
    override fun get() = storage.getString(key) == "1"
    override fun set(on: Boolean) { storage.putString(key, if (on) "1" else null) }
}
