package io.github.enricof64.eri.ui.work

import android.content.Context
import android.content.Intent
import io.github.enricof64.eri.shared.spaces.SpaceRules
import io.github.enricof64.eri.shared.spaces.SpaceSnapshot

/**
 * The «ERI Work» launcher icon (SPEC §77): an `activity-alias` of MainActivity
 * with its own label and lilac icon. Launched from it, the app opens in the
 * last work space used on this device by the active profile (else the first
 * work space it has); without any work space it is just Second Brain.
 */
object WorkLauncher {
    /** The alias's class name, as in the manifest. */
    const val ALIAS = "io.github.enricof64.eri.WorkLauncher"
    private const val PREFS = "work-launcher"

    /** The main «ERI Brain» launcher entry (the activity itself), as in the manifest. */
    const val MAIN = "io.github.enricof64.eri.MainActivity"

    /** What a launch decides about the space: each launcher icon owns one; anything else keeps the current one. */
    enum class Entry { WORK, PERSONAL, NONE }

    /**
     * Which launcher icon started [intent]: «ERI Work» → [Entry.WORK], «ERI Brain»
     * → [Entry.PERSONAL] (every time, even if the last session was in a work space).
     * Deep links (they carry their own `?space=`), relaunches from recents and
     * internal intents → [Entry.NONE]: the current space stays.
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

    /** Remembers [spaceId] as the last work space of [profileId] (ids only, no data). */
    fun remember(ctx: Context, profileId: String, spaceId: String) {
        if (!SpaceRules.isWorkId(spaceId)) return
        ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putString(key(profileId), spaceId).apply()
    }

    /** The work space to open, or null (spaces off, no work space). */
    fun target(ctx: Context, profileId: String, snap: SpaceSnapshot): String? {
        val last = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString(key(profileId), null)
        return pick(last, snap)
    }

    /** Pure: the remembered space if it is still one of the person's, else their first work space. */
    fun pick(last: String?, snap: SpaceSnapshot): String? {
        if (!snap.enabled) return null
        val work = snap.spaces.filter { it.isWork }
        return work.firstOrNull { it.id == last }?.id ?: work.firstOrNull()?.id
    }

    private fun key(profileId: String) = "last." + profileId.replace(Regex("[^A-Za-z0-9_-]"), "_")
}
