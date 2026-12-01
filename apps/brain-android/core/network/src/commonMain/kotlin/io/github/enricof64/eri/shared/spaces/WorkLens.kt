// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.spaces

import io.github.enricof64.eri.shared.profile.KeyValueStorage
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update

/**
 * «Modalità Lavoro» (SPEC §131): a lens, not a place. On, Second Brain draws
 * the Lavoro shell over ALL the person's work spaces; off, the personal shell.
 * No space is ever «entered»: each project, ticket or view names its own.
 * Pure rules, unit-tested.
 */
object WorkLens {
    /** The lens of a device: its own choice, else the person's `work_mode` (set on the web), else off. */
    fun initial(stored: Boolean?, workMode: Boolean?): Boolean = stored ?: workMode ?: false

    /** The toggle exists only with spaces on and at least one work space. */
    fun available(s: SpaceSnapshot): Boolean = SpaceRules.workSpaces(s).isNotEmpty()

    /** What a deep link's `?space=` does to the lens. */
    enum class Link { KEEP, ON, UNAVAILABLE }

    /**
     * A work space the person has → the lens goes on (the target opens in its
     * space); one they do not have → refused, nothing changes; personal or none
     * → the lens stays as it is (personal sections are reachable from both shells).
     */
    fun forLink(space: String?, s: SpaceSnapshot): Link = when {
        !SpaceRules.isWorkId(space) -> Link.KEEP
        SpaceRules.workSpaces(s).any { it.id == space } -> Link.ON
        else -> Link.UNAVAILABLE
    }
}

/** Which shell Second Brain draws (SPEC §77): the personal one of today, or Lavoro. */
enum class ShellKind {
    PERSONAL, WORK;

    companion object {
        /** Lavoro only with the lens on AND at least one work space (spaces on); everything else is today's app. */
        fun of(s: SpaceSnapshot, lens: Boolean): ShellKind = if (lens && WorkLens.available(s)) WORK else PERSONAL
    }
}

/**
 * The lens per device and per profile. The device's own choice is persisted
 * (ids and a boolean only); the person's `work_mode` default is kept in memory,
 * read from the server while the device has no choice.
 */
class WorkLensStore(private val kv: KeyValueStorage) {
    private val _stored = MutableStateFlow(load())
    private val _defaults = MutableStateFlow<Map<String, Boolean>>(emptyMap())
    /** profile id → lens on; the effective value for every profile known so far. */
    private val _state = MutableStateFlow(effective())
    val state: StateFlow<Map<String, Boolean>> = _state.asStateFlow()

    fun isOn(profileId: String): Boolean = WorkLens.initial(_stored.value[profileId], _defaults.value[profileId])

    /** Whether this device chose for [profileId] (then `work_mode` no longer matters here). */
    fun hasChoice(profileId: String): Boolean = profileId in _stored.value

    /** The toggle, a deep link or a launcher icon: this device's choice from now on. */
    fun set(profileId: String, on: Boolean) {
        _stored.update { it + (profileId to on) }
        persist()
    }

    /** The person's `work_mode` (chat prefs); null = an older server, nothing known. */
    fun setDefault(profileId: String, workMode: Boolean?) {
        if (workMode == null) return
        _defaults.update { it + (profileId to workMode) }
        _state.value = effective()
    }

    fun forget(profileId: String) {
        _stored.update { it - profileId }
        _defaults.update { it - profileId }
        persist()
    }

    private fun effective(): Map<String, Boolean> =
        (_stored.value.keys + _defaults.value.keys).associateWith(::isOn)

    private fun load(): Map<String, Boolean> =
        kv.getString(KEY).orEmpty().split(',').mapNotNull { e ->
            val (id, v) = e.split('=').takeIf { it.size == 2 } ?: return@mapNotNull null
            if (id.isBlank() || v !in setOf("1", "0")) null else id to (v == "1")
        }.toMap()

    private fun persist() {
        val safe = _stored.value.filterKeys { it.isNotBlank() && it.none { c -> c == ',' || c == '=' } }
        kv.putString(KEY, safe.entries.joinToString(",") { (k, v) -> "$k=${if (v) 1 else 0}" }.ifEmpty { null })
        _state.value = effective()
    }

    private companion object {
        const val KEY = "work-lens.v1"
    }
}
