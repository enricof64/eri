// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.model.Me
import kotlinx.coroutines.CancellationException
import io.github.enricof64.eri.shared.net.AgendaApi
import io.github.enricof64.eri.shared.net.AgentsApi
import io.github.enricof64.eri.shared.net.CrewsApi
import io.github.enricof64.eri.shared.net.FilingApi
import io.github.enricof64.eri.shared.net.SafetyApi
import io.github.enricof64.eri.shared.net.AssistSocket
import io.github.enricof64.eri.shared.net.AutomationApi
import io.github.enricof64.eri.shared.net.SkillsApi
import io.github.enricof64.eri.shared.net.BrainApi
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.CodeApi
import io.github.enricof64.eri.shared.net.HistoryApi
import io.github.enricof64.eri.shared.net.NotesApi
import io.github.enricof64.eri.shared.net.PersonPrefsApi
import io.github.enricof64.eri.shared.net.PairingRedeemed
import io.github.enricof64.eri.shared.net.ProjectFoldersApi
import io.github.enricof64.eri.shared.net.SectionsApi
import io.github.enricof64.eri.shared.net.SharedFoldersApi
import io.github.enricof64.eri.shared.net.ServerUrlPolicy
import io.github.enricof64.eri.shared.net.TranscribeApi
import io.github.enricof64.eri.shared.net.normalizeServerUrl
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.profile.ProfileStore
import io.github.enricof64.eri.shared.net.SpacesApi
import io.github.enricof64.eri.shared.spaces.SpaceList
import io.github.enricof64.eri.shared.spaces.SpaceSnapshot
import io.github.enricof64.eri.shared.spaces.SpaceStore
import io.ktor.client.HttpClient

/**
 * Lo strato che la UI usa: sa qual è il profilo attivo e costruisce il client
 * giusto per lui. Un cambio di profilo cambia server e token in un colpo solo.
 */
class BrainRepository(
    val profiles: ProfileStore,
    private val http: HttpClient,
    /** The active space per profile (SPEC §56); null = an app that stays personal (ERI Task, ERI Note). */
    val spaces: SpaceStore? = null,
) {
    /**
     * The client of EXACTLY [profileId] (multi-user audit, finding 20): for work
     * that belongs to one profile — a refresh, a queued request, an upload —
     * captured once at the start, so a profile switch in the middle can never
     * send it with another profile's token. No fallback to the active profile:
     * `no_profile` if it is gone.
     */
    suspend fun apiFor(profileId: String): BrainApi {
        val p = profiles.state.value.profiles.firstOrNull { it.id == profileId }
            ?: throw BrainApiException(0, "no_profile", "The profile no longer exists")
        val token = profiles.token(p.id)
            ?: throw BrainApiException(401, "no_token", "The profile «${p.name}» has no token")
        return BrainApi(p.serverUrl, token, http)
    }

    /** Il client del profilo attivo; eccezione `no_profile` se non ce n'è uno. */
    suspend fun api(): BrainApi {
        val p = profiles.state.value.active
            ?: throw BrainApiException(0, "no_profile", "Nessun profilo configurato")
        val token = profiles.token(p.id)
            ?: throw BrainApiException(401, "no_token", "The profile «${p.name}» has no token")
        return BrainApi(p.serverUrl, token, http)
    }

    /**
     * What a client that lives in another module (ERI Finance, `:core:finance`) needs to call the active profile's server: its URL, its
     * token and the shared HTTP client. The caller builds its own typed client from it; nothing here is logged ([ActiveCall.toString]).
     */
    suspend fun activeCall(): ActiveCall {
        val p = profiles.state.value.active
            ?: throw BrainApiException(0, "no_profile", "Nessun profilo configurato")
        val token = profiles.token(p.id)
            ?: throw BrainApiException(401, "no_token", "The profile «${p.name}» has no token")
        return ActiveCall(p.id, p.serverUrl, token, http)
    }

    /** ERI Agenda (SPEC §35, §177) of the active profile: the day for «Oggi»/the widget. */
    suspend fun agenda(): AgendaApi {
        val p = profiles.state.value.active
            ?: throw BrainApiException(0, "no_profile", "Nessun profilo configurato")
        val token = profiles.token(p.id)
            ?: throw BrainApiException(401, "no_token", "The profile «${p.name}» has no token")
        return AgendaApi(p.serverUrl, token, http)
    }

    /** «Needs you» (brain-assist SPEC §421) of the active profile: the one card of what is waiting for the person. */
    suspend fun needsYou(): io.github.enricof64.eri.shared.net.NeedsYouApi {
        val p = profiles.state.value.active
            ?: throw BrainApiException(0, "no_profile", "Nessun profilo configurato")
        val token = profiles.token(p.id)
            ?: throw BrainApiException(401, "no_token", "The profile «${p.name}» has no token")
        return io.github.enricof64.eri.shared.net.NeedsYouApi(p.serverUrl, token, http)
    }

    /** `GET /v1/agents/activity` of the active profile: who is doing what (null from the API = the server does not offer it). */
    suspend fun agentsActivity(): io.github.enricof64.eri.shared.net.AgentsActivityApi {
        val p = profiles.state.value.active
            ?: throw BrainApiException(0, "no_profile", "Nessun profilo configurato")
        val token = profiles.token(p.id)
            ?: throw BrainApiException(401, "no_token", "The profile «${p.name}» has no token")
        return io.github.enricof64.eri.shared.net.AgentsActivityApi(p.serverUrl, token, http)
    }

    /**
     * The sections client (memories, journal, calendar, notifications) of the active profile; additive for the iOS shell (SPEC §239).
     * [space] = the work space a view reads explicitly (SPEC §131, only the paths of `SpaceRules.secondBrainSendsHeader`); null = personal.
     */
    suspend fun sections(space: String? = null): SectionsApi {
        val p = profiles.state.value.active
            ?: throw BrainApiException(0, "no_profile", "Nessun profilo configurato")
        val token = profiles.token(p.id)
            ?: throw BrainApiException(401, "no_token", "The profile «${p.name}» has no token")
        return SectionsApi(p.serverUrl, token, http, space)
    }

    /** The person page's door (`/v1/app/people/...`) of the active profile. */
    suspend fun people(): io.github.enricof64.eri.shared.net.PeopleApi {
        val p = profiles.state.value.active
            ?: throw BrainApiException(0, "no_profile", "Nessun profilo configurato")
        val token = profiles.token(p.id)
            ?: throw BrainApiException(401, "no_token", "The profile «${p.name}» has no token")
        return io.github.enricof64.eri.shared.net.PeopleApi(p.serverUrl, token, http)
    }

    /** Conversation history (SPEC §16) of the active profile. */
    suspend fun history(): HistoryApi {
        val p = profiles.state.value.active
            ?: throw BrainApiException(0, "no_profile", "Nessun profilo configurato")
        val token = profiles.token(p.id)
            ?: throw BrainApiException(401, "no_token", "The profile «${p.name}» has no token")
        return HistoryApi(p.serverUrl, token, http)
    }

    /** Shared chat folders (SPEC §805) of the active profile. */
    suspend fun sharedFolders(): SharedFoldersApi {
        val p = profiles.state.value.active
            ?: throw BrainApiException(0, "no_profile", "Nessun profilo configurato")
        val token = profiles.token(p.id)
            ?: throw BrainApiException(401, "no_token", "The profile «${p.name}» has no token")
        return SharedFoldersApi(p.serverUrl, token, http)
    }

    /** The email composer card calls (SPEC §263) of the active profile; never in a work space (no space header). */
    suspend fun mailCards(): io.github.enricof64.eri.shared.net.MailCardsHttp {
        val p = profiles.state.value.active
            ?: throw BrainApiException(0, "no_profile", "Nessun profilo configurato")
        val token = profiles.token(p.id)
            ?: throw BrainApiException(401, "no_token", "The profile «${p.name}» has no token")
        return io.github.enricof64.eri.shared.net.MailCardsHttp(p.serverUrl, token, http)
    }

    /** The secure setup card calls (brain-assist SPEC §838) of the active profile; never in a work space (no space header). */
    suspend fun secretCards(): io.github.enricof64.eri.shared.net.SecretCardsHttp {
        val p = profiles.state.value.active
            ?: throw BrainApiException(0, "no_profile", "Nessun profilo configurato")
        val token = profiles.token(p.id)
            ?: throw BrainApiException(401, "no_token", "The profile «${p.name}» has no token")
        return io.github.enricof64.eri.shared.net.SecretCardsHttp(p.serverUrl, token, http)
    }

    /** Project folders (SPEC §21) of the active profile. */
    suspend fun projectFolders(): ProjectFoldersApi {
        val p = profiles.state.value.active
            ?: throw BrainApiException(0, "no_profile", "Nessun profilo configurato")
        val token = profiles.token(p.id)
            ?: throw BrainApiException(401, "no_token", "The profile «${p.name}» has no token")
        return ProjectFoldersApi(p.serverUrl, token, http)
    }

    /**
     * Notes of EXACTLY [profileId] (report-2 #1): a profile's notes database
     * syncs with its own server and token, never the active profile's. A
     * removed profile answers `no_profile` with status 0, so the sync stops as
     * if offline and its queue stays untouched.
     */
    suspend fun notesFor(profileId: String): NotesApi {
        val p = profiles.state.value.profiles.firstOrNull { it.id == profileId }
            ?: throw BrainApiException(0, "no_profile", "The profile no longer exists")
        val token = profiles.token(p.id)
            ?: throw BrainApiException(401, "no_token", "The profile «${p.name}» has no token")
        return NotesApi(p.serverUrl, token, http, notesPushDevice)
    }

    /**
     * Builds a client of a module that lives outside `:core:network` (e.g. the wiki's) for EXACTLY [profileId]: its server,
     * its CURRENT token and the shared HTTP client, never the active profile's. `no_profile` / `no_token` like [notesFor].
     */
    suspend fun <T> clientFor(profileId: String, build: (serverUrl: String, token: String, http: HttpClient) -> T): T {
        val p = profiles.state.value.profiles.firstOrNull { it.id == profileId }
            ?: throw BrainApiException(0, "no_profile", "The profile is gone")
        val token = profiles.token(p.id)
            ?: throw BrainApiException(401, "no_token", "The profile «${p.name}» has no token")
        return build(p.serverUrl, token, http)
    }

    /** The person's server settings (SPEC §188) of EXACTLY [profileId]: ERI Note's reminders, like [notesFor], never the active profile's. */
    suspend fun personPrefsFor(profileId: String): PersonPrefsApi {
        val p = profiles.state.value.profiles.firstOrNull { it.id == profileId }
            ?: throw BrainApiException(0, "no_profile", "The profile no longer exists")
        val token = profiles.token(p.id)
            ?: throw BrainApiException(401, "no_token", "The profile «${p.name}» has no token")
        return PersonPrefsApi(p.serverUrl, token, http)
    }

    /** ERI Note's push device id, sent with its note writes (SPEC brain-assist §188.2); null in the other apps. */
    var notesPushDevice: String? = null

    /** Notes (SPEC §24) of the active profile: the user's Nextcloud Notes through the server. */
    suspend fun notes(): NotesApi {
        val p = profiles.state.value.active
            ?: throw BrainApiException(0, "no_profile", "Nessun profilo configurato")
        val token = profiles.token(p.id)
            ?: throw BrainApiException(401, "no_token", "The profile «${p.name}» has no token")
        return NotesApi(p.serverUrl, token, http, notesPushDevice)
    }

    /** Custom agents (SPEC §17) of the active profile. */
    suspend fun agents(): AgentsApi {
        val p = profiles.state.value.active
            ?: throw BrainApiException(0, "no_profile", "Nessun profilo configurato")
        val token = profiles.token(p.id)
            ?: throw BrainApiException(401, "no_token", "The profile «${p.name}» has no token")
        return AgentsApi(p.serverUrl, token, http)
    }

    /** The person's safety settings (brain-assist SPEC §857) of the active profile. */
    suspend fun safety(): SafetyApi {
        val p = profiles.state.value.active
            ?: throw BrainApiException(0, "no_profile", "Nessun profilo configurato")
        val token = profiles.token(p.id)
            ?: throw BrainApiException(401, "no_token", "The profile «${p.name}» has no token")
        return SafetyApi(p.serverUrl, token, http)
    }

    /** The filing assistant's decision cards and weekly session (brain-assist SPEC §999.5) of the active profile. */
    suspend fun filing(): FilingApi {
        val p = profiles.state.value.active
            ?: throw BrainApiException(0, "no_profile", "Nessun profilo configurato")
        val token = profiles.token(p.id)
            ?: throw BrainApiException(401, "no_token", "The profile «${p.name}» has no token")
        return FilingApi(p.serverUrl, token, http)
    }

    /** Crews (brain-assist SPEC §854) of the active profile. */
    suspend fun crews(): CrewsApi {
        val p = profiles.state.value.active
            ?: throw BrainApiException(0, "no_profile", "Nessun profilo configurato")
        val token = profiles.token(p.id)
            ?: throw BrainApiException(401, "no_token", "The profile «${p.name}» has no token")
        return CrewsApi(p.serverUrl, token, http)
    }

    /** Connected MCP servers and scheduled tasks of the active profile. */
    suspend fun automation(): AutomationApi {
        val p = profiles.state.value.active
            ?: throw BrainApiException(0, "no_profile", "Nessun profilo configurato")
        val token = profiles.token(p.id)
            ?: throw BrainApiException(401, "no_token", "The profile «${p.name}» has no token")
        return AutomationApi(p.serverUrl, token, http)
    }

    /** ERI's skills (`/v1/skills`, SPEC §42) of the active profile: the same client Android's Studio «Skills» tab uses. */
    suspend fun skills(): SkillsApi {
        val p = profiles.state.value.active
            ?: throw BrainApiException(0, "no_profile", "Nessun profilo configurato")
        val token = profiles.token(p.id)
            ?: throw BrainApiException(401, "no_token", "The profile «${p.name}» has no token")
        return SkillsApi(p.serverUrl, token, http)
    }

    /** ERI Code (SPEC §25) of the active profile: owner only (403 `code.forbidden` otherwise). */
    suspend fun code(): CodeApi {
        val p = profiles.state.value.active
            ?: throw BrainApiException(0, "no_profile", "Nessun profilo configurato")
        val token = profiles.token(p.id)
            ?: throw BrainApiException(401, "no_token", "The profile «${p.name}» has no token")
        return CodeApi(p.serverUrl, token, http)
    }

    /** Dictation with the server's speech-to-text, for the active profile. */
    suspend fun transcribe(): TranscribeApi {
        val p = profiles.state.value.active
            ?: throw BrainApiException(0, "no_profile", "Nessun profilo configurato")
        val token = profiles.token(p.id)
            ?: throw BrainApiException(401, "no_token", "The profile «${p.name}» has no token")
        return TranscribeApi(p.serverUrl, token, http)
    }

    /**
     * [inSpace] = the connection acts in the profile's active work space
     * (`hello.space_id`, SPEC §53.1): the chat does, the side-key Assist and the
     * car stay personal (they drive the phone's own tools).
     */
    suspend fun assistSocket(inSpace: Boolean = false): AssistSocket {
        val p = profiles.state.value.active
            ?: throw BrainApiException(0, "no_profile", "Nessun profilo configurato")
        val token = profiles.token(p.id)
            ?: throw BrainApiException(401, "no_token", "The profile «${p.name}» has no token")
        val space = if (inSpace) spaces?.activeWork(p.id)?.id else null
        return AssistSocket(http, p.serverUrl, token, space)
    }

    /** Spaces (SPEC §56) of the active profile. */
    suspend fun spacesApi(): SpacesApi {
        val p = profiles.state.value.active
            ?: throw BrainApiException(0, "no_profile", "Nessun profilo configurato")
        val token = profiles.token(p.id)
            ?: throw BrainApiException(401, "no_token", "The profile «${p.name}» has no token")
        return SpacesApi(p.serverUrl, token, http)
    }

    /** The Lavoro shell's data (SPEC §77) of the active profile in the work space [spaceId]. */
    suspend fun workApi(spaceId: String): io.github.enricof64.eri.shared.net.WorkApi {
        val p = profiles.state.value.active
            ?: throw BrainApiException(0, "no_profile", "Nessun profilo configurato")
        val token = profiles.token(p.id)
            ?: throw BrainApiException(401, "no_token", "The profile «${p.name}» has no token")
        return io.github.enricof64.eri.shared.net.WorkApi(p.serverUrl, token, http, spaceId)
    }

    /**
     * Asks the server for the active profile's spaces and stores them: the
     * switcher appears only with the flag on and two or more spaces. A server
     * without the route (older image) = personal only, nothing changes.
     */
    suspend fun refreshSpaces(): SpaceSnapshot? {
        val store = spaces ?: return null
        val p = profiles.state.value.active ?: return null
        val list = try {
            spacesApi().list()
        } catch (e: BrainApiException) {
            if (e.status == 404 || e.status == 405) SpaceList() else throw e
        }
        store.update(p.id, list)
        return store.snapshot(p.id)
    }

    /**
     * Prova un server e un token senza salvarli: `GET /v1/me`. A new address
     * must pass [ServerUrlPolicy] (no `http://` outside LAN/Tailscale).
     */
    suspend fun verify(serverUrl: String, token: String): Me =
        BrainApi(ServerUrlPolicy.require(normalizeServerUrl(serverUrl)), token.trim(), http).me()

    /**
     * Exchanges the one-time code of a «Collega l'app» QR for the token
     * (`POST /v1/app/pair`, no bearer). The token never travelled in the QR.
     */
    suspend fun redeemPairing(serverUrl: String, code: String): PairingRedeemed =
        BrainApi(ServerUrlPolicy.require(normalizeServerUrl(serverUrl)), "", http).redeemPairing(code.trim())

    /**
     * «Accedi con <provider>» (SPEC §94.6): providers, provider endpoints and
     * the id_token → device token exchange. No bearer: the phone has no token yet.
     */
    fun authApi(): io.github.enricof64.eri.shared.auth.AuthApi = io.github.enricof64.eri.shared.auth.AuthApi(http)

    /**
     * Re-reads `/v1/me` for [profileId] and caches the assistant's name in the profile (session bootstrap, and after a change).
     * Returns the name now cached (null = the server has none / not reachable: callers keep their fallback). Never throws on network.
     */
    suspend fun refreshAssistantName(profileId: String? = null): String? {
        val id = profileId ?: profiles.state.value.active?.id ?: return null
        val p = profiles.state.value.profiles.firstOrNull { it.id == id } ?: return null
        val me = try { apiFor(id).me() } catch (e: CancellationException) { throw e } catch (_: Exception) { return p.assistantName }
        return applyMe(id, me)
    }

    /** `PUT /v1/me/assistant-name` (null = back to the default), then re-read and cache. 422 comes back as [BrainApiException] with the server's stable code. */
    suspend fun setAssistantName(name: String?, profileId: String? = null): String? {
        val id = profileId ?: profiles.state.value.active?.id ?: throw BrainApiException(0, "no_profile", "Nessun profilo configurato")
        val api = apiFor(id)
        api.putAssistantName(name)
        return applyMe(id, api.me())
    }

    /** Caches what a `/v1/me` answer says about the assistant's name in the profile (for callers that already read `me`). Returns the name. */
    suspend fun applyMe(profileId: String, me: Me): String? {
        val p = profiles.state.value.profiles.firstOrNull { it.id == profileId } ?: return null
        // an older server sends no name: keep what is cached (a reset to the default still comes back as a name)
        val name = io.github.enricof64.eri.shared.model.AssistantNames.acceptFromServer(me.assistantName) ?: return p.assistantName
        val src = me.assistantNameSource ?: p.assistantNameSource
        if (name != p.assistantName || src != p.assistantNameSource) {
            // a profile removed meanwhile must not come back
            if (profiles.state.value.profiles.any { it.id == p.id }) {
                profiles.save(p.copy(assistantName = name, assistantNameSource = src), null)
            }
        }
        return name
    }

    /** Salva un profilo (verificato o no) e lo rende attivo. */
    suspend fun addProfile(name: String, serverUrl: String, token: String, me: Me?, shared: Boolean = false): Profile {
        val p = Profile(
            id = Profile.newId(),
            name = name.trim().ifBlank { me?.displayName ?: me?.userId ?: "Profilo" },
            serverUrl = ServerUrlPolicy.require(normalizeServerUrl(serverUrl)),
            userId = me?.userId,
            displayName = me?.displayName,
            scope = me?.scopeUsers.orEmpty(),
            assistantName = io.github.enricof64.eri.shared.model.AssistantNames.acceptFromServer(me?.assistantName),
            assistantNameSource = me?.assistantNameSource,
            shared = shared,
        )
        profiles.save(p, token.trim())
        profiles.setActive(p.id)
        return p
    }

}

/** The active profile's server, token and HTTP client (see [BrainRepository.activeCall]); the token never shows in a log or a crash report. */
class ActiveCall(val profileId: String, val serverUrl: String, val token: String, val http: HttpClient) {
    override fun toString(): String = "ActiveCall($profileId)"
}
