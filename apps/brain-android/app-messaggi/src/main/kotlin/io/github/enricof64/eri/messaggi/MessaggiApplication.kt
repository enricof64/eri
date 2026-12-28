// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi

import android.Manifest
import android.app.Application
import android.content.Context
import android.content.pm.PackageManager
import io.github.enricof64.eri.core.push.AppNotifications
import io.github.enricof64.eri.messaggi.data.AndroidContactNameResolver
import io.github.enricof64.eri.messaggi.data.AvatarLoader
import io.github.enricof64.eri.messaggi.data.ComposerPrefs
import io.github.enricof64.eri.messaggi.data.FullImageLoader
import io.github.enricof64.eri.messaggi.data.ImageThumbnailLoader
import io.github.enricof64.eri.messaggi.data.MatrixApi
import io.github.enricof64.eri.messaggi.data.MatrixSession
import io.github.enricof64.eri.messaggi.data.MatrixSyncEngine
import io.github.enricof64.eri.messaggi.data.MediaFileCache
import io.github.enricof64.eri.messaggi.data.MessaggiDatabase
import io.github.enricof64.eri.messaggi.data.MessaggiLocalStore
import io.github.enricof64.eri.messaggi.data.PdfThumbnailLoader
import io.github.enricof64.eri.messaggi.data.PendingSmsStore
import io.github.enricof64.eri.messaggi.data.sms.ContentObserverChangeSource
import io.github.enricof64.eri.messaggi.data.sms.ContentResolverSmsReader
import io.github.enricof64.eri.messaggi.data.sms.DeviceRegion
import io.github.enricof64.eri.messaggi.data.sms.LocalSmsReadState
import io.github.enricof64.eri.messaggi.data.sms.LocalSmsRepository
import io.github.enricof64.eri.messaggi.data.sms.PrefsReadMarkStorage
import io.github.enricof64.eri.messaggi.data.sms.PhoneSmsSyncCoordinator
import io.github.enricof64.eri.messaggi.data.sms.PrefsLocalSmsSettings
import io.github.enricof64.eri.messaggi.data.sms.PrefsPhoneSmsSyncStore
import io.github.enricof64.eri.messaggi.data.sms.PrefsSmsNotifyLedger
import io.github.enricof64.eri.messaggi.data.sms.SmsPushGate
import io.github.enricof64.eri.messaggi.data.RelinkPrefs
import io.github.enricof64.eri.messaggi.data.RoomLocalPrefs
import io.github.enricof64.eri.messaggi.data.StaticMapLoader
import io.github.enricof64.eri.messaggi.domain.LaunchTarget
import io.github.enricof64.eri.messaggi.push.MessaggiNotificationChannel
import io.github.enricof64.eri.messaggi.push.MessaggiPushManager
import io.github.enricof64.eri.security.KeystoreSecretStorage
import io.github.enricof64.eri.security.PrefsKeyValueStorage
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.profile.AccountManager
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.launch

/** Hand-written dependencies, as in the other apps: no DI framework. */
class MessaggiContainer(context: Context) {
    val appContext: Context = context.applicationContext
    val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    /** Also read by the video-call invite flow (the server's REST client, same as the Matrix one). */
    val http = brainHttpClient()
    /** Public: the push module (`MessaggiNotifier`/`MessaggiPushManager`) makes its own
     * targeted calls (one event, a room's name) instead of going through `MatrixSyncEngine`'s
     * full `/sync` — see that module's doc for why. */
    val api = MatrixApi(http)
    /** Public for the same reason as [api]: a push notification resolves a DM's contact name
     * the same way the room list does, without starting the sync engine for it. Also what the
     * "Nuovo messaggio" composer's live address-book filter reads (Obj 1) — see
     * [AndroidContactNameResolver.contactsSnapshot]. */
    val contactResolver = AndroidContactNameResolver(context)
    val session = MatrixSession(PrefsKeyValueStorage(context), KeystoreSecretStorage(context))
    /** Roadmap item 4 («Collega ERI»): the SEPARATE, optional ERI/brain-assist account link — the
     * [session]/[MatrixSession] above is this app's own, real identity and keeps working with no
     * ERI profile at all. Same mechanism as every other app in the family
     * (`core:onboarding`'s [PersistentProfileStore]/[BrainRepository], reused wholesale — see
     * `MainActivity`'s `EriOnboarding`): a fresh [PrefsKeyValueStorage]/[KeystoreSecretStorage]
     * pair, same as [session]'s own — distinct key names inside the same SharedPreferences/
     * Keystore files, no collision (see `Profiles.kt`: `profiles.v1`/`profiles.active`/`token.*`
     * vs `MatrixSession`'s `matrix_*`). A dedicated HTTP client, never [http]: that one is
     * Matrix-only and must never pick up brain-assist's auth/response-observer plumbing (or vice
     * versa) when a future PR (items 5/7) adds it. */
    /** Experimental in-app Google re-link switch (SPEC §352), off by default. */
    val relinkPrefs = RelinkPrefs(context)
    val profiles = PersistentProfileStore(PrefsKeyValueStorage(context), KeystoreSecretStorage(context))
    private val brainHttp = brainHttpClient()
    val repository = BrainRepository(profiles, brainHttp)
    /** Unlinking the ERI profile: a token of its own is revoked on the server, one taken from ERI Brain is only forgotten here (see [AccountManager.logout]). */
    val accounts = AccountManager(profiles, repository::verify, revokeToken = { server, token -> repository.authApi().logout(server, token) })
    /** Persistenza locale (cache di stanze + messaggi): mostra la cronologia subito all'avvio,
     * poi sincronizza in background — vedi `MatrixSyncEngine.start`/`MessaggiLocalStore`. */
    val localStore = MessaggiLocalStore(MessaggiDatabase(context))
    /** Swipe-actions round: the "Canali" manual override and a timed mute's own expiry — see
     * [RoomLocalPrefs]'s own doc on why these are local-only, never in [localStore]. */
    val roomPrefs = RoomLocalPrefs(context)
    val engine = MatrixSyncEngine(api, session, scope, resolveContact = contactResolver::nameFor, localStore = localStore, roomPrefs = roomPrefs)
    val avatars = AvatarLoader(api, session)
    val imageThumbnails = ImageThumbnailLoader(api, session)
    val fullImages = FullImageLoader(api, session)
    // `cacheDir`, not `filesDir`: audio/video downloaded here (P1 points 2-3) are a disposable
    // re-fetchable copy of what is already on the homeserver, not data of its own — exactly what
    // the cache directory is for, including the OS's own low-space cleanup of it.
    val mediaFiles = MediaFileCache(api, session, context.cacheDir)
    /** PDF preview thumbnails for [io.github.enricof64.eri.messaggi.ui.FileBubble] — no `api`/
     * `session` of its own, see its own doc: it only ever renders a [mediaFiles] file already on
     * disk. */
    val pdfThumbnails = PdfThumbnailLoader()
    /** Map thumbnail for [io.github.enricof64.eri.messaggi.ui.LocationBubble] (`m.location`,
     * received or sent — see [StaticMapLoader]'s own doc on why this is NOT built from [api]/
     * [session] the way every loader above it is: a public OSM-based static-map URL, no Matrix
     * auth involved at all). */
    val staticMaps = StaticMapLoader()
    val composerPrefs = ComposerPrefs(context)

    /** Link previews through the homeserver's `preview_url` (SPEC 453): the switch and the cache. */
    val linkPreviewPrefs = io.github.enricof64.eri.messaggi.data.LinkPreviewPrefs(context)
    val linkPreviews = io.github.enricof64.eri.messaggi.data.LinkPreviewLoader(api, session, java.io.File(context.cacheDir, "link-previews.json"))

    /** «Show WhatsApp statuses» (SPEC 519), off by default. */
    val statusPrefs = io.github.enricof64.eri.messaggi.data.StatusPrefs(context)

    /** Bubble-colour preset (SPEC §411). */
    val chatColorPrefs = io.github.enricof64.eri.messaggi.data.ChatColorPrefs(context)

    /** «Read SMS from this phone»: the local, read-only mirror of the Telephony provider (OFF until
     * the person turns it on in Settings). Never persisted, never uploaded — see
     * [LocalSmsRepository]'s own doc. */
    /** Per-conversation «read up to» marks of the local SMS (hashed keys, no text). */
    val localSmsRead = LocalSmsReadState(PrefsReadMarkStorage(context))

    val localSmsSettings = PrefsLocalSmsSettings(context)
    val smsReader = ContentResolverSmsReader(context) { DeviceRegion.callingCode(appContext) }
    private fun hasReadSms() = appContext.checkSelfPermission(Manifest.permission.READ_SMS) == PackageManager.PERMISSION_GRANTED
    val localSms = LocalSmsRepository(
        scope = scope, ioDispatcher = Dispatchers.IO,
        reader = smsReader,
        changes = ContentObserverChangeSource(context),
        settings = localSmsSettings,
        hasPermission = ::hasReadSms,
    )

    /** The copy of the phone's SMS to the person's own server (SPEC §360.7): OFF until switched on. */
    val phoneSmsSyncStore = PrefsPhoneSmsSyncStore(context)
    val phoneSmsSyncCoordinator by lazy { PhoneSmsSyncCoordinator(this) }

    /** Hashes+timestamps of the notifications already raised (by this app's local notifier and by the
     * bridge push), so the same SMS never notifies twice — see `SmsNotifyPolicy`. */
    val smsNotifyLedger = PrefsSmsNotifyLedger(context)

    /** Drops the bridge's push for an SMS this phone already holds and has seen or notified. */
    val smsPushGate = SmsPushGate(localSmsSettings, ::hasReadSms, smsReader, smsNotifyLedger, localSmsRead, contactResolver::nameFor)

    /** Native-SMS bubble overlay (Obj 2) — see [PendingSmsStore]'s own doc. */
    val pendingSms = PendingSmsStore()

    /** Process-level voice-note capture (SPEC 496): the recorder, its foreground service and its
     * interruption handling live here, not in a screen, so a rotation never loses the audio. */
    val voiceCapture = io.github.enricof64.eri.messaggi.data.VoiceCaptureController(context)

    /** One-shot router target set by `MainActivity` from a launch intent's extras (Obj 3, and the
     * notifications module's own `room_id` extra) — `null` once `MessaggiApp` has consumed it.
     * Lives here (not in a ViewModel) because `MainActivity.onNewIntent` can fire before any
     * ViewModel exists for the current composition. In-memory only: a process-death relaunch
     * never re-delivers a stale target (see `MainActivity`'s `savedInstanceState == null` guard). */
    val pendingLaunch = MutableStateFlow<LaunchTarget?>(null)

    /** Runs the contacts query ahead of time, off `Dispatchers.Default`/off `MatrixSyncEngine`'s
     * own lock (see [AndroidContactNameResolver]'s doc) — called once at startup (covers
     * "permission already granted from a previous run") and again right after the runtime
     * permission prompt resolves (see `MainActivity`). A no-op if the permission isn't granted. */
    fun preloadContacts() {
        scope.launch(Dispatchers.IO) { contactResolver.preload() }
    }
}

class MessaggiApplication : Application() {
    lateinit var container: MessaggiContainer
        private set

    override fun onCreate() {
        super.onCreate()
        container = MessaggiContainer(this)
        io.github.enricof64.eri.messaggi.ui.SuggestionDismissed.init(this)
        AppNotifications.createChannels(this, listOf(MessaggiNotificationChannel.definition()))
        // Already signed in from a previous run: re-arm the Matrix pusher without waiting for
        // the next sign-in (a no-op without a saved UnifiedPush distributor — see
        // MessaggiPushManager's doc).
        MessaggiPushManager.registerAll(this)
    }
}

val Context.messaggiContainer: MessaggiContainer get() = (applicationContext as MessaggiApplication).container
