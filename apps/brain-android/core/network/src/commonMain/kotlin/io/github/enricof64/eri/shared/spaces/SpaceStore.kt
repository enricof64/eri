package io.github.enricof64.eri.shared.spaces

import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.nav.BrainUri
import io.github.enricof64.eri.shared.profile.KeyValueStorage
import io.github.enricof64.eri.shared.profile.ProfileStore
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.serialization.Serializable
import kotlinx.serialization.builtins.MapSerializer
import kotlinx.serialization.builtins.serializer

/**
 * The pure rules of the space switcher (SPEC §56, design §7.1). Every client
 * decision about spaces goes through here, so the «flag off = exactly as
 * before» promise is one tested function, not a sprinkle of `if`s.
 */
object SpaceRules {
    const val HEADER = "X-Brain-Space"
    private val WORK_ID = Regex("^ws_[0-9A-HJKMNP-TV-Z]{26}$")
    private val PERSONAL_ID = Regex("^personal:[a-z][a-z0-9_-]{1,30}$")

    fun isWorkId(id: String?): Boolean = id != null && WORK_ID.matches(id)
    fun isPersonalId(id: String?): Boolean = id != null && PERSONAL_ID.matches(id)
    fun isValidId(id: String?): Boolean = isWorkId(id) || isPersonalId(id)

    /** The switcher is shown only when the server has spaces on AND the person has two or more. */
    fun switcherVisible(s: SpaceSnapshot): Boolean = s.enabled && s.spaces.size > 1

    /**
     * The work space the requests act in, or null = personal (no header, no
     * `hello.space_id`). Null when spaces are off, when nothing is chosen, or
     * when the stored choice is no longer one of the person's spaces.
     */
    fun activeWork(s: SpaceSnapshot): Space? {
        if (!s.enabled) return null
        val id = s.active?.takeIf(::isWorkId) ?: return null
        return s.spaces.firstOrNull { it.id == id }
    }

    /**
     * Whether a REST request to [path] carries the header. Space management and
     * the server administrator's routes act as the person (the space is in the
     * path; an administrator is not one inside a work space, SPEC §50), and so do
     * the person's own preferences (morning brief, default skill scope).
     */
    fun sendsHeader(path: String): Boolean {
        val p = path.substringBefore('?').trimEnd('/')
        if (CONNECTION_LINK.matches(p)) return false   // linking is done from the personal profile (§54.7)
        return NO_HEADER.none { p == it || p.startsWith("$it/") }
    }

    private val CONNECTION_LINK = Regex("^/v1/code/connections/[^/]+/spaces(/.*)?$")

    /**
     * Second Brain (androidApp) switches only the sections whose data the server
     * keeps per space: Memorie, Diario, Documenti, Notifiche. Oggi, Agenda,
     * Task, Contatti, the phone's Assist… are personal in Phase 1 (design §3.6:
     * no mail, home, calendar or location tools in a work space), so their
     * requests never carry the header, whatever the switcher says.
     */
    fun secondBrainSendsHeader(path: String): Boolean {
        val p = path.substringBefore('?').trimEnd('/')
        return sendsHeader(p) && SECOND_BRAIN_PATHS.any { p == it || p.startsWith("$it/") }
    }

    private val SECOND_BRAIN_PATHS = listOf(
        "/v1/app/memory-list", "/v1/app/memories", "/v1/app/memory-facets", "/v1/app/journal",
        "/v1/app/files", "/v1/app/notifications",
    )

    private val NO_HEADER = listOf(
        "/v1/app/spaces", "/v1/app/admin", "/v1/agenda/prefs", "/v1/skills/settings",
        "/v1/app/pair", "/v1/app/push", "/health",
        // /v1/me describes the person, never a space.
        "/v1/me",
        // SPEC §78: the lists of every space are the person's own view, never one space's
        "/v1/history/spaces",
    )

    /** The `space` of a deep link (`brain://chat/<id>?space=ws_…`, SPEC §54.6); null = none or malformed. */
    fun spaceOfLink(raw: String?): String? =
        raw?.let { BrainUri.parse(it) }?.query?.get("space")?.trim()?.takeIf(::isValidId)
}

/** What one profile knows of its spaces: the last list from the server and the choice on this device. */
@Serializable
data class SpaceSnapshot(
    val enabled: Boolean = false,
    val spaces: List<Space> = emptyList(),
    /** The chosen space id; null = personal. */
    val active: String? = null,
)

/**
 * The active space, per device and per profile (design §7.1: «Persistence: per
 * device and per profile»). Each app keeps its own, like its profiles.
 *
 * [headerFor] is what the HTTP client asks on every request: it maps the
 * request's bearer token back to its profile (memoised; tokens never leave
 * memory and are never persisted here).
 */
class SpaceStore(
    private val kv: KeyValueStorage,
    private val profiles: ProfileStore,
    private val rememberActive: Boolean = true,
) {
    private val mutex = Mutex()
    private val ser = MapSerializer(String.serializer(), SpaceSnapshot.serializer())
    private val _state = MutableStateFlow(load())
    val state: StateFlow<Map<String, SpaceSnapshot>> = _state.asStateFlow()
    private val tokenProfile = HashMap<String, String>()

    private fun load(): Map<String, SpaceSnapshot> {
        val m = kv.getString(KEY)?.let { runCatching { BrainJson.decodeFromString(ser, it) }.getOrNull() }.orEmpty()
        // ERI Chat passes rememberActive=false (SPEC §78: the space follows the open chat;
        // the app always starts personal); Second Brain keeps true.
        return if (rememberActive) m else m.mapValues { (_, v) -> v.copy(active = null) }
    }

    private fun persist(m: Map<String, SpaceSnapshot>) {
        // the choice stays in memory only: this run follows it, the next one starts personal
        val toWrite = if (rememberActive) m else m.mapValues { (_, v) -> v.copy(active = null) }
        kv.putString(KEY, BrainJson.encodeToString(ser, toWrite))
        _state.value = m
    }

    fun snapshot(profileId: String): SpaceSnapshot = _state.value[profileId] ?: SpaceSnapshot()

    /** The work space [profileId] acts in; null = personal. */
    fun activeWork(profileId: String): Space? = SpaceRules.activeWork(snapshot(profileId))

    /**
     * Stores the server's list. A stored choice that is no longer among the
     * spaces (left, removed, flag turned off) falls back to personal.
     */
    suspend fun update(profileId: String, list: SpaceList) = mutex.withLock {
        val cur = snapshot(profileId)
        val keep = cur.active?.takeIf { id -> list.enabled && list.spaces.any { it.id == id } && SpaceRules.isWorkId(id) }
        persist(_state.value + (profileId to SpaceSnapshot(list.enabled, list.spaces, keep)))
    }

    /**
     * Chooses [spaceId] for [profileId]: a personal id (or null) = personal.
     * A work id must be in the last known list; returns the space now active
     * (null = personal) or throws [IllegalArgumentException] for an unknown one.
     */
    suspend fun select(profileId: String, spaceId: String?): Space? = mutex.withLock {
        val cur = snapshot(profileId)
        val target = spaceId?.takeIf(SpaceRules::isWorkId)
        val space = target?.let { id -> cur.spaces.firstOrNull { it.id == id } }
        require(target == null || (space != null && cur.enabled)) { "space not available" }
        persist(_state.value + (profileId to cur.copy(active = target)))
        space
    }

    /** Forgets [profileId] (log out, profile removed). */
    suspend fun forget(profileId: String) = mutex.withLock {
        if (profileId in _state.value) persist(_state.value - profileId)
        tokenProfile.entries.removeAll { it.value == profileId }
    }

    /**
     * The `X-Brain-Space` value for a request with [token] to [path]; null = no
     * header. [paths] = which paths follow the space in this app.
     */
    suspend fun headerFor(token: String, path: String, paths: (String) -> Boolean = SpaceRules::sendsHeader): String? {
        if (token.isBlank() || !paths(path)) return null
        if (_state.value.values.none { SpaceRules.activeWork(it) != null }) return null   // common case: no lookup
        val pid = profileOf(token) ?: return null
        return activeWork(pid)?.id
    }

    private suspend fun profileOf(token: String): String? {
        mutex.withLock { tokenProfile[token] }?.let { return it }
        for (p in profiles.state.value.profiles) {
            if (profiles.token(p.id) == token) {
                mutex.withLock { tokenProfile[token] = p.id }
                return p.id
            }
        }
        return null
    }

    private companion object {
        const val KEY = "spaces.v1"
    }
}
