// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.sections

import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.SectionsApi
import io.github.enricof64.eri.shared.profile.ProfileStore
import io.ktor.client.HttpClient
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

/**
 * Accesso alle sezioni per il profilo ATTIVO: come [io.github.enricof64.eri.shared.BrainRepository],
 * un cambio di profilo cambia server e token in un colpo solo.
 */
class SectionsRepository(
    private val profiles: ProfileStore,
    private val http: HttpClient,
) {
    /** The client of EXACTLY [profileId], never the active one by accident (see BrainRepository.apiFor). */
    suspend fun apiFor(profileId: String): SectionsApi {
        val p = profiles.state.value.profiles.firstOrNull { it.id == profileId }
            ?: throw BrainApiException(0, "no_profile", "The profile no longer exists")
        val token = profiles.token(p.id)
            ?: throw BrainApiException(401, "no_token", "The profile «${p.name}» has no token")
        return SectionsApi(p.serverUrl, token, http)
    }

    /** [space] = the work space a view reads explicitly (SPEC §131); null = personal. */
    suspend fun api(space: String? = null): SectionsApi {
        val p = profiles.state.value.active
            ?: throw BrainApiException(0, "no_profile", "Nessun profilo configurato")
        val token = profiles.token(p.id)
            ?: throw BrainApiException(401, "no_token", "The profile «${p.name}» has no token")
        return SectionsApi(p.serverUrl, token, http, space)
    }

    /** The person page's door for the ACTIVE profile (`/v1/app/people/...`); the profile may change between two calls. */
    suspend fun people(): io.github.enricof64.eri.shared.net.PeopleApi {
        val p = profiles.state.value.active
            ?: throw BrainApiException(0, "no_profile", "No profile")
        val token = profiles.token(p.id)
            ?: throw BrainApiException(401, "no_token", "The profile «${p.name}» has no token")
        return io.github.enricof64.eri.shared.net.PeopleApi(p.serverUrl, token, http)
    }

    /** Gli utenti leggibili dal profilo attivo (il primo è il principale). */
    fun scopeUsers(): List<String> {
        val p = profiles.state.value.active ?: return emptyList()
        return p.scope.ifEmpty { listOfNotNull(p.userId) }
    }

    /** Cache delle miniature in memoria (LRU per conteggio): le liste di foto scorrono spesso. */
    private val thumbs = LinkedHashMap<String, ByteArray>()
    private val thumbsLock = Mutex()

    suspend fun thumbnail(id: String, preview: Boolean = false): ByteArray {
        val key = (profiles.state.value.activeId ?: "") + "/" + id + if (preview) "/p" else ""
        thumbsLock.withLock {
            thumbs.remove(key)?.let { thumbs[key] = it; return it }   // in fondo = usata di recente
        }
        val bytes = api().photoThumb(id, preview)
        thumbsLock.withLock {
            thumbs[key] = bytes
            while (thumbs.size > THUMB_CACHE) thumbs.remove(thumbs.keys.first())
        }
        return bytes
    }

    private companion object {
        const val THUMB_CACHE = 300
    }
}
