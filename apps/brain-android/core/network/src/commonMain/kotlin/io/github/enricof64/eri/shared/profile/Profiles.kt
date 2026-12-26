// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.profile

import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.builtins.ListSerializer
import kotlin.uuid.ExperimentalUuidApi
import kotlin.uuid.Uuid

/**
 * Server address used when a profile or an invite does not carry one (a bare
 * `sbmcp_` token pasted by hand, a QR without `server`). The shared code bakes in
 * no host: each app sets it once at startup, before reading the profiles, from
 * its build setting `brain.defaultServerUrl` / `BRAIN_DEFAULT_SERVER_URL`
 * (`BuildConfig.DEFAULT_SERVER_URL`). Empty = the user types the address or
 * scans a QR; an invite without a server is then refused with a clear message.
 */
object ProfileDefaults {
    var serverUrl: String = ""
}

/**
 * Un profilo = un server + un token `sbmcp_*` con il suo scope (SPEC §0).
 * Il token NON sta qui: vive solo nel [SecretStorage] (Keystore su Android).
 */
@Serializable
data class Profile(
    val id: String,
    val name: String,
    @SerialName("server_url") val serverUrl: String = ProfileDefaults.serverUrl,
    @SerialName("user_id") val userId: String? = null,
    @SerialName("display_name") val displayName: String? = null,
    /** Utenti dello scope, il primo è il principale. */
    val scope: List<String> = emptyList(),
    /** Indirizzo del server ERI Files, se diverso da quello di brain-assist (vuoto = lo si ricava da [serverUrl], vedi ERI Files). */
    @SerialName("files_url") val filesUrl: String? = null,
    /** Indirizzo pubblico della pagina di condivisione (`https://share.example`): vuoto = lo si ricava da [filesUrl] (`files.` diventa `share.`) o lo si chiede una volta. */
    @SerialName("share_url") val shareUrl: String? = null,
    /** The assistant's name the server last gave this person (`/v1/me`), cached so no screen flashes a generic one at start; not a secret. */
    @SerialName("assistant_name") val assistantName: String? = null,
    @SerialName("assistant_name_source") val assistantNameSource: String? = null,
    /**
     * True when the token was taken from ERI Brain on this phone («Use the ERI Brain profile»): it is ERI Brain's own, shared with the
     * other apps, so signing out here only forgets it locally and never revokes it on the server. Absent in profiles saved by older
     * builds = false = the token is treated as this app's own (revoked on sign-out, as before).
     */
    @SerialName("shared") val shared: Boolean = false,
) {
    val initials: String
        get() = (displayName ?: name).trim().split(' ', '-', '_')
            .filter { it.isNotEmpty() }.take(2).joinToString("") { it.first().uppercase() }.ifEmpty { "?" }

    companion object {
        @OptIn(ExperimentalUuidApi::class)
        fun newId(): String = Uuid.random().toString()
    }
}

data class ProfilesState(
    val profiles: List<Profile> = emptyList(),
    val activeId: String? = null,
    /**
     * Bumped every time a token is stored (onboarding, «Cambia token»): the
     * token itself is not in this state, but whoever registered something
     * with it (push) must know it changed. In memory only.
     */
    val tokenRevision: Int = 0,
) {
    val active: Profile? get() = profiles.firstOrNull { it.id == activeId } ?: profiles.firstOrNull()
}

interface ProfileStore {
    val state: StateFlow<ProfilesState>
    /** Inserisce o aggiorna; se `token` è nullo il token esistente resta. */
    suspend fun save(profile: Profile, token: String?)
    suspend fun remove(id: String)
    suspend fun setActive(id: String)
    suspend fun token(id: String): String?
}

/**
 * Implementazione comune: la logica dei profili è qui (e provata), la
 * piattaforma fornisce solo dove scrivere.
 */
class PersistentProfileStore(
    private val kv: KeyValueStorage,
    private val secrets: SecretStorage,
) : ProfileStore {

    private val mutex = Mutex()
    private val listSer = ListSerializer(Profile.serializer())
    private val _state = MutableStateFlow(load())
    override val state: StateFlow<ProfilesState> = _state.asStateFlow()

    private fun load(): ProfilesState {
        val raw = kv.getString(KEY_PROFILES)
        val parsed = raw?.let { runCatching { BrainJson.decodeFromString(listSer, it) } }
        // An unreadable list must not be silently overwritten by the next save (the stored tokens would be orphaned
        // with no way back): keep the first unreadable copy aside.
        if (parsed != null && parsed.isFailure && kv.getString(KEY_PROFILES_UNREADABLE) == null) kv.putString(KEY_PROFILES_UNREADABLE, raw)
        val profiles = parsed?.getOrNull().orEmpty()
        return ProfilesState(profiles, kv.getString(KEY_ACTIVE))
    }

    private fun persist(s: ProfilesState) {
        kv.putString(KEY_PROFILES, BrainJson.encodeToString(listSer, s.profiles))
        kv.putString(KEY_ACTIVE, s.activeId)
        _state.value = s
    }

    override suspend fun save(profile: Profile, token: String?) = mutex.withLock {
        if (token != null) secrets.put(tokenKey(profile.id), token)
        val cur = _state.value
        val list = if (cur.profiles.any { it.id == profile.id }) {
            cur.profiles.map { if (it.id == profile.id) profile else it }
        } else cur.profiles + profile
        persist(ProfilesState(list, cur.activeId ?: profile.id,
            cur.tokenRevision + if (token != null) 1 else 0))
    }

    override suspend fun remove(id: String) = mutex.withLock {
        secrets.remove(tokenKey(id))
        val cur = _state.value
        val list = cur.profiles.filterNot { it.id == id }
        val active = if (cur.activeId == id) list.firstOrNull()?.id else cur.activeId
        persist(ProfilesState(list, active, cur.tokenRevision))
    }

    override suspend fun setActive(id: String) = mutex.withLock {
        val cur = _state.value
        if (cur.profiles.any { it.id == id }) persist(cur.copy(activeId = id))
    }

    override suspend fun token(id: String): String? = secrets.get(tokenKey(id))

    private fun tokenKey(id: String) = "token.$id"

    private companion object {
        const val KEY_PROFILES = "profiles.v1"
        const val KEY_ACTIVE = "profiles.active"
        const val KEY_PROFILES_UNREADABLE = "profiles.v1.unreadable"
    }
}

/**
 * The assistant's name for places that are not composable (notifications, the car, widgets, services): what the server
 * last told [profileId] (the active profile when null), else [fallback]. A standalone label uses it as is; inside a
 * sentence wrap it with [io.github.enricof64.eri.shared.model.AssistantNames.isolate] (or use [assistantSentenceName]).
 */
fun ProfileStore.assistantName(profileId: String? = null, fallback: String = "ERI"): String {
    val s = state.value
    val p = if (profileId != null) s.profiles.firstOrNull { it.id == profileId } else s.active
    return io.github.enricof64.eri.shared.model.AssistantNames.resolve(null, p?.assistantName, fallback)
}

/** [assistantName] ready to be placed inside a sentence (bidi-isolated). */
fun ProfileStore.assistantSentenceName(profileId: String? = null, fallback: String = "ERI"): String =
    io.github.enricof64.eri.shared.model.AssistantNames.isolate(assistantName(profileId, fallback))
