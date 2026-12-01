// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.composer

import io.github.enricof64.eri.shared.profile.KeyValueStorage

/** The choice remembered for a conversation on this device. */
data class StoredChoice(val model: String?, val chosen: String?)

/** Where the per-conversation choice lives. */
interface ComposerPrefs {
    fun get(conversationId: String): StoredChoice?
    fun set(conversationId: String, choice: StoredChoice)
}

class MemoryComposerPrefs : ComposerPrefs {
    private val map = HashMap<String, StoredChoice>()
    override fun get(conversationId: String) = map[conversationId]
    override fun set(conversationId: String, choice: StoredChoice) { map[conversationId] = choice }
}

/** The same, in the app's key-value storage (UserDefaults on iOS): `model TAB choice`, each possibly empty. */
class KeyValueComposerPrefs(private val storage: KeyValueStorage) : ComposerPrefs {
    override fun get(conversationId: String): StoredChoice? {
        val raw = storage.getString(KEY + conversationId) ?: return null
        val parts = raw.split('\t')
        return StoredChoice(parts.getOrNull(0)?.ifBlank { null }, parts.getOrNull(1)?.ifBlank { null })
    }
    override fun set(conversationId: String, choice: StoredChoice) {
        storage.putString(KEY + conversationId, "${choice.model.orEmpty()}\t${choice.chosen.orEmpty()}")
    }
    private companion object { const val KEY = "eri.chat.composer." }
}
