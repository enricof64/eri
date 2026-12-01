// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.work

import android.content.Intent

/**
 * The «ERI Work» launcher icon (SPEC §77): an `activity-alias` of MainActivity
 * with its own label and lilac icon. Launched from it, the app turns «Modalità
 * Lavoro» on (SPEC §131: the Lavoro shell over every work space, no space
 * remembered); without any work space it is just Second Brain.
 */
object WorkLauncher {
    /** The alias's class name, as in the manifest. */
    const val ALIAS = "io.github.enricof64.eri.WorkLauncher"

    /** The main «ERI Brain» launcher entry (the activity itself), as in the manifest. */
    const val MAIN = "io.github.enricof64.eri.MainActivity"

    /** Which icon started the app: «ERI Work» turns the lens on; anything else keeps the device's lens. */
    enum class Entry { WORK, PERSONAL, NONE }

    /**
     * Which launcher icon started [intent]: «ERI Work» → [Entry.WORK], «ERI Brain»
     * → [Entry.PERSONAL]. Deep links (they carry their own `?space=`), relaunches
     * from recents and internal intents → [Entry.NONE].
     */
    fun entryOf(intent: Intent?): Entry = if (intent == null) Entry.NONE else entry(
        className = intent.component?.className,
        action = intent.action,
        launcherCategory = intent.hasCategory(Intent.CATEGORY_LAUNCHER),
        hasData = intent.data != null,
        fromHistory = intent.flags and Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY != 0,
    )

    /** Pure rule behind [entryOf]. */
    fun entry(className: String?, action: String?, launcherCategory: Boolean, hasData: Boolean, fromHistory: Boolean): Entry {
        if (hasData || fromHistory) return Entry.NONE
        return when {
            className == ALIAS && (action == null || action == Intent.ACTION_MAIN) -> Entry.WORK
            className == MAIN && action == Intent.ACTION_MAIN && launcherCategory -> Entry.PERSONAL
            else -> Entry.NONE
        }
    }
}
