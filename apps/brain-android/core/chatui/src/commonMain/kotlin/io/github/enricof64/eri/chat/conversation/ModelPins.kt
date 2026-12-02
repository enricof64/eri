// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.conversation

import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.shared.history.ModelLocation
import io.github.enricof64.eri.shared.history.location

/**
 * SPEC §73.3: the cloud models a person pinned to the top of the picker. Pure rules shared by the picker, the chat and the Settings
 * pages (Android, iOS; the web has the same in `composer-menus.js`). The list is stored per person on the server (`pinned_models` of the
 * chat preferences) so it follows them across devices.
 *
 * `pins == null` (never customised) and `[]` both mean «nothing pinned»: no model of any provider is favoured by default, the model in
 * use stays up (the picker adds it) and the other cloud models are under «More models», open while nothing is pinned.
 */
object ModelPins {
    /** Every cloud model, in the server's order. */
    fun cloud(models: List<CodeModelInfo>): List<CodeModelInfo> = models.filter { it.location() == ModelLocation.API }

    /** The pinned ids that still exist as cloud models, in the person's order (none when [pins] is null). */
    fun effective(models: List<CodeModelInfo>, pins: List<String>?): List<String> {
        if (pins == null) return emptyList()
        val known = cloud(models).map { it.id }.toSet()
        return pins.filter { it in known }.distinct()
    }

    /** [id] pinned (at the end) or unpinned. */
    fun toggle(models: List<CodeModelInfo>, pins: List<String>?, id: String): List<String> {
        val now = effective(models, pins)
        return if (id in now) now - id else now + id
    }

    /** [id] one place up ([delta] -1) or down (+1) among the pinned; unchanged at the ends or when it is not pinned. */
    fun move(models: List<CodeModelInfo>, pins: List<String>?, id: String, delta: Int): List<String> {
        val now = effective(models, pins).toMutableList()
        val from = now.indexOf(id)
        val to = from + delta
        if (from < 0 || to < 0 || to >= now.size) return now
        now.add(to, now.removeAt(from))
        return now
    }
}
