// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat

import android.app.Application
import android.content.Context
import io.github.enricof64.eri.chat.data.ApiAgentSource
import io.github.enricof64.eri.chat.data.ApiHistorySource
import io.github.enricof64.eri.chat.data.ConversationBus
import io.github.enricof64.eri.chat.data.BlobChatCache
import io.github.enricof64.eri.chat.data.FileBlobStore
import io.github.enricof64.eri.chat.offline.FilePendingQueue
import io.github.enricof64.eri.chat.offline.LocalBrain
import io.github.enricof64.eri.chat.offline.MessengerLocalBrain
import io.github.enricof64.eri.chat.offline.PendingQueue
import io.github.enricof64.eri.chat.offline.PendingSync
import io.github.enricof64.eri.chatui.RepositoryChatBackend
import io.github.enricof64.eri.chatui.offline.ChatQueue
import io.github.enricof64.eri.chatui.offline.OfflineModel
import io.github.enricof64.eri.chatui.offline.PendingStore
import io.github.enricof64.eri.shared.model.AssistMode
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.net.NetworkReachability
import io.github.enricof64.eri.security.KeystoreSecretStorage
import io.github.enricof64.eri.security.PrefsKeyValueStorage
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.profile.AccountManager
import io.github.enricof64.eri.shared.profile.LogoutHooks
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import io.github.enricof64.eri.shared.profile.ProfileDefaults
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.profile.SessionWatch
import io.github.enricof64.eri.shared.net.SectionsApi
import io.github.enricof64.eri.shared.spaces.SpaceStore
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import io.github.enricof64.eri.shared.net.ChatErrorKinds
import io.github.enricof64.eri.shared.net.ServerUrlPolicy
import java.io.File
import java.util.Locale
import java.util.UUID

/** Hand-written dependencies: a few objects do not need a DI framework. */
class ChatContainer(private val context: Context) {
    /** This app's OWN profiles and tokens (its own Keystore key): sharing copies, never links. */
    val profiles = PersistentProfileStore(PrefsKeyValueStorage(context), KeystoreSecretStorage(context))
    /** Sees every authenticated response: a 401 to the active token shows the "change token" banner. */
    val session = SessionWatch(profiles) { System.currentTimeMillis() }
    /** The active space per profile on this device (SPEC §56): every request of a work space carries it. */
    val spaces = SpaceStore(PrefsKeyValueStorage(context), profiles)
    val http = brainHttpClient(observer = session::observe, spaces = spaces::headerFor)
    val repository = BrainRepository(profiles, http, spaces)
    /** Change token, log out, switch/remove profiles (core:network, shared with ERI Note). */
    val accounts = AccountManager(profiles, repository::verify, session, revokeToken = { server, token -> repository.authApi().logout(server, token) }) { server, code -> repository.redeemPairing(server, code).token }
    val history = ApiHistorySource(repository)

    /** Work that outlives a screen or a broadcast (push registration, notification actions). */
    val appScope = CoroutineScope(SupervisorJob() + Dispatchers.Default)

    /** Approvals API of [profileId] (the profile that received a push); null = active profile. */
    suspend fun sections(profileId: String?): SectionsApi? {
        val st = profiles.state.value
        val p = st.profiles.firstOrNull { it.id == profileId } ?: if (profileId == null) st.active else null
        p ?: return null
        val token = profiles.token(p.id) ?: return null
        return SectionsApi(p.serverUrl, token, http)
    }
    /** Custom agents (SPEC §17) of the active profile. */
    val agents = ApiAgentSource(repository)

    /** Offline copy of the conversations, one directory per profile (private storage, not backed up). */
    fun cacheFor(profileId: String) =
        BlobChatCache(FileBlobStore(File(context.noBackupFilesDir, "chat-cache/" + profileId.replace(Regex("[^A-Za-z0-9_-]"), "_"))))

    /**
     * What the server last said it offers for autonomous agents (Crew, Roster…), per profile, in private storage:
     * the drawer draws its tiles from it until the new answer arrives (no tile that comes and goes).
     */
    fun autonomyCacheFor(profileId: String): io.github.enricof64.eri.chat.data.AutonomyCache =
        io.github.enricof64.eri.chat.data.BlobAutonomyCache(FileBlobStore(File(context.noBackupFilesDir, "agents-meta/" + safe(profileId))))

    /** A work space's offline copy lives apart from the personal one (never mixed in a list). */
    fun cacheFor(profileId: String, spaceId: String?) =
        if (spaceId == null) cacheFor(profileId)
        else BlobChatCache(FileBlobStore(File(context.noBackupFilesDir, "chat-cache/" + safe(profileId) + "/spaces/" + safe(spaceId))))

    /** The family's shared "can we reach the server" rule (SPEC §16.9), the same as Second Brain's Assist. */
    val reachability = NetworkReachability(context)

    /** Second Brain's on-device model and brain cache, borrowed when offline (bound service, signature permission). */
    val localBrain: LocalBrain = MessengerLocalBrain(context.applicationContext, BuildConfig.SECOND_BRAIN_PACKAGE)

    /** Turns answered offline, waiting to be stored on the server (one file per profile, not backed up). */
    fun pendingFor(profileId: String): PendingQueue =
        FilePendingQueue(File(context.noBackupFilesDir, "offline-turns/" + profileId.replace(Regex("[^A-Za-z0-9_-]"), "_") + ".json"))

    /**
     * The messages written without a connection (SPEC §767, the queue of ERI Chat on iOS: SPEC §392), one queue per profile for the whole
     * process, so a rotation or a space switch never starts a second delivery loop over the same store (that would send twice). Main thread:
     * its store is not thread-safe. It waits (`hold`) while another profile or a work space is the active one, because the requests
     * it makes carry the ACTIVE profile's token and space; a message is only ever sent to the server it was written for.
     */
    fun queueFor(profileId: String): ChatQueue = synchronized(queues) {
        queues.getOrPut(profileId) {
            val store = PendingStore(PrefsKeyValueStorage(context), profileId)
            val model = OfflineModel(
                RepositoryChatBackend(repository), store, cache = null, scope = CoroutineScope(SupervisorJob() + Dispatchers.Main),
                hello = {
                    ClientMessage.Hello(
                        deviceId = deviceId, appVersion = BuildConfig.VERSION_NAME, lang = Locale.getDefault().language.ifBlank { "en" },
                        mode = AssistMode.APP, tts = false, client = io.github.enricof64.eri.chat.conversation.ConversationViewModel.CHAT_CLIENT,
                    )
                },
            )
            model.hold = { profiles.state.value.active?.id != profileId || spaces.activeWork(profileId) != null }
            ChatQueue(model, store).also { it.start() }
        }
    }
    private val queues = HashMap<String, ChatQueue>()

    private fun safe(profileId: String) = profileId.replace(Regex("[^A-Za-z0-9_-]"), "_")

    private fun waitingMessages(profileId: String): Int =
        synchronized(queues) { queues[profileId] }?.count() ?: PendingStore(PrefsKeyValueStorage(context), profileId).all().count { it.visible }

    /**
     * What "Log out" means for the chat: turns answered offline and not stored
     * on the server yet are shown first (sync, or delete them explicitly); then
     * the profile's cached conversations, queue and per-device marks go.
     */
    val logoutHooks = object : LogoutHooks {
        override val canKeepLocal = false

        // the messages written offline and not sent yet count too: logging out would throw them away (SPEC §767)
        override suspend fun unsynced(profile: Profile): Int = pendingFor(profile.id).all().size + waitingMessages(profile.id)

        override suspend fun syncNow(profile: Profile): Int {
            val queue = pendingFor(profile.id)
            // The history API talks with the ACTIVE profile's token: another profile cannot be synced from here.
            if (profiles.state.value.active?.id == profile.id) PendingSync(history, queue).sync()
            // the queue of written-offline messages tries once more and gets a short while to finish (its own backoff takes over after)
            val q = synchronized(queues) { queues[profile.id] }
            if (q != null && profiles.state.value.active?.id == profile.id) {
                withContext(Dispatchers.Main) { q.onForeground() }
                withTimeoutOrNull(WAITING_SYNC_MS) { q.model.pending.first { it.isEmpty() } }
            }
            return queue.all().size + waitingMessages(profile.id)
        }

        override suspend fun cleanup(profile: Profile, keepLocal: Boolean) = withContext(Dispatchers.IO) {
            // ERI Chat's push registration of this profile (server + distributor)
            runCatching { io.github.enricof64.eri.chat.push.ChatPushManager.forgetProfile(context, profile) }
            synchronized(buses) { buses.remove(profile.id) }
            cacheFor(profile.id).clear()
            File(context.noBackupFilesDir, "chat-cache/" + safe(profile.id)).deleteRecursively()
            spaces.forget(profile.id)
            File(context.noBackupFilesDir, "offline-turns/" + safe(profile.id) + ".json").delete()
            // never to be sent to another account: the queue of this profile is closed and its disk copy erased
            withContext(Dispatchers.Main) {
                val q = synchronized(queues) { queues.remove(profile.id) }
                if (q != null) q.clear() else PendingStore(PrefsKeyValueStorage(context), profile.id).clear()
            }
            context.deleteSharedPreferences("chat-seen-" + safe(profile.id))
            context.deleteSharedPreferences("chat-reason-" + safe(profile.id))
            context.deleteSharedPreferences("chat-space-project-" + safe(profile.id))
            context.deleteSharedPreferences(ME_PREFS + safe(profile.id))
            io.github.enricof64.eri.security.ApprovalAuth.forget(profile.id)
            // launcher / Direct Share shortcuts and widget data name the profile: gone with it
            io.github.enricof64.eri.chat.share.AgentShortcuts.clear(context)
            Unit
        }
    }

    /** One bus per profile: panel and conversation of the same profile talk through it. */
    private val buses = HashMap<String, ConversationBus>()
    fun busFor(profileId: String): ConversationBus = synchronized(buses) { buses.getOrPut(profileId) { ConversationBus() } }

    /** SPEC brain-assist §182.5: the person's preferences of this app (theme, focus, gallery) synced with the server. */
    val appSettings = io.github.enricof64.eri.appsettings.AppSettingsMirror(
        context, profiles, http, appScope,
        listOf(io.github.enricof64.eri.appsettings.ThemeBinding(context), io.github.enricof64.eri.chat.settings.ChatUiPrefs.Binding(context)),
        report = { deviceId to deviceReport() },
    )

    /** SPEC brain-assist §188.4: what only this phone decides in ERI Chat, listed read-only on the web. */
    private fun deviceReport() = io.github.enricof64.eri.shared.appsettings.DeviceSettingsReport(
        label = "${android.os.Build.MANUFACTURER} ${android.os.Build.MODEL}".trim().take(60),
        app = "chat",
        local = mapOf(
            "push_enabled" to kotlinx.serialization.json.JsonPrimitive(io.github.enricof64.eri.chat.push.ChatPushManager.state.value.enabled),
            "notifications_allowed" to kotlinx.serialization.json.JsonPrimitive(io.github.enricof64.eri.core.push.AppNotifications.canNotify(context)),
            "location_share" to kotlinx.serialization.json.JsonPrimitive(
                profiles.state.value.active?.let { io.github.enricof64.eri.assist.location.LocationSharePrefs(context).enabled(it.id) } == true),
            "car_ready" to kotlinx.serialization.json.JsonPrimitive(
                io.github.enricof64.eri.chat.ui.CarSetup.missing(context).isEmpty() && io.github.enricof64.eri.chat.ui.CarSetup.micGranted(context)),
        ),
    )

    /** Stable per-install id for `hello.device_id`. */
    val deviceId: String = PrefsKeyValueStorage(context).let { kv ->
        kv.getString(KEY_DEVICE_ID) ?: UUID.randomUUID().toString().also { kv.putString(KEY_DEVICE_ID, it) }
    }

    private companion object {
        const val KEY_DEVICE_ID = "chat.device_id"
        const val WAITING_SYNC_MS = 20_000L
    }
}

class ChatApplication : Application() {
    lateinit var container: ChatContainer
        private set

    /**
     * Whether the active server's name resolves to a Tailscale / LAN address, for ChatErrorKinds: only then is a failed
     * connection blamed on the VPN. Looked up once per address, off the main thread; a failed lookup keeps the last answer.
     */
    private fun watchServerAddress() {
        CoroutineScope(SupervisorJob() + Dispatchers.IO).launch {
            container.profiles.state.map { it.active?.serverUrl }.distinctUntilChanged().collect { url ->
                val host = url?.let { runCatching { java.net.URI(it.trim()).host }.getOrNull() } ?: return@collect
                runCatching { java.net.InetAddress.getAllByName(host).any { a -> ServerUrlPolicy.isPrivateHost(a.hostAddress.orEmpty()) } }
                    .onSuccess { ChatErrorKinds.serverResolvesPrivate = it }
            }
        }
    }

    override fun onCreate() {
        super.onCreate()
        // Before anything reads the profiles: this deployment's default server (build setting).
        // approval sentences follow the app language (the shared model has no resources)
        io.github.enricof64.eri.shared.model.ApprovalLogic.languageProvider = { java.util.Locale.getDefault().language }
        ProfileDefaults.serverUrl = BuildConfig.DEFAULT_SERVER_URL
        container = ChatContainer(this)
        watchServerAddress()
        // debuggable builds only: `adb logcat -s EriOpen` shows the state sequence and timings of a conversation switch
        if (applicationInfo.flags and android.content.pm.ApplicationInfo.FLAG_DEBUGGABLE != 0) {
            io.github.enricof64.eri.chat.conversation.OpenTrace.sink = { android.util.Log.d("EriOpen", it) }
        }
        io.github.enricof64.eri.ui.theme.ThemeSettings.onUserChange = { container.appSettings.changed(io.github.enricof64.eri.shared.appsettings.AppSettingsFields.THEME) }
        io.github.enricof64.eri.chat.settings.ChatUiPrefs.onUserChange = { field -> container.appSettings.changed(field) }
        // channels exist before the first notification (visible in Android settings)
        io.github.enricof64.eri.chat.push.ChatNotifier.createChannels(this)
        io.github.enricof64.eri.chat.urgentcall.UrgentCallNotifier.createChannel(this)
        // a conversation back on screen: its notification goes
        io.github.enricof64.eri.chat.push.ChatFocus.focus.onOpened = { id -> io.github.enricof64.eri.chat.push.ChatNotifier.clearConversation(this, id) }
        // the connector recommends re-registering at every start (same endpoint, server upsert)
        io.github.enricof64.eri.chat.push.ChatPushManager.registerAll(this)
    }
}

val Context.chatContainer: ChatContainer get() = (applicationContext as ChatApplication).container

/** The container when this really is ERI Chat's application (a unit test or a preview runs with a plain one). */
val Context.chatContainerOrNull: ChatContainer? get() = (applicationContext as? ChatApplication)?.container
