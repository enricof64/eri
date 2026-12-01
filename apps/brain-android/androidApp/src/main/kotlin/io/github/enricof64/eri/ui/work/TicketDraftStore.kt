// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.work

import android.content.Context
import io.github.enricof64.eri.brainshell.work.TicketDrafts
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.work.TicketDraftRules
import io.github.enricof64.eri.shared.work.TicketDraftSnapshot

/**
 * The «Nuovo ticket» draft on the device (ticket #46): one SharedPreferences
 * file per profile (a shared device keeps each person's own, like
 * [io.github.enricof64.eri.chat.data.PrefsPendingClockTimerStore]), one entry
 * per [TicketDraftRules.key] inside it. Never throws: a draft lost to a full
 * disk or a wiped store is no worse than today.
 */
class TicketDraftStore(context: Context, profileId: String) : TicketDrafts {
    private val prefs = context.getSharedPreferences(
        "work-ticket-drafts-" + profileId.replace(Regex("[^A-Za-z0-9_-]"), "_"), Context.MODE_PRIVATE,
    )

    override fun load(key: String): TicketDraftSnapshot? =
        prefs.getString(key, null)?.let { runCatching { BrainJson.decodeFromString(TicketDraftSnapshot.serializer(), it) }.getOrNull() }

    /** A blank draft ([TicketDraftRules.isBlank]) is removed rather than stored. */
    override fun save(key: String, draft: TicketDraftSnapshot) {
        runCatching {
            if (TicketDraftRules.isBlank(draft)) prefs.edit().remove(key).apply()
            else prefs.edit().putString(key, BrainJson.encodeToString(TicketDraftSnapshot.serializer(), draft)).apply()
        }
    }

    override fun clear(key: String) {
        runCatching { prefs.edit().remove(key).apply() }
    }
}
