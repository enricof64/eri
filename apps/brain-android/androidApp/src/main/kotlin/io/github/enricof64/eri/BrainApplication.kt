// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri

import io.github.enricof64.eri.ui.AppText
import android.app.Application
import android.content.Context
import io.github.enricof64.eri.assist.local.Connectivity
import io.github.enricof64.eri.assist.local.LocalModelManager
import io.github.enricof64.eri.assist.local.OfflineQueueRunner
import io.github.enricof64.eri.assist.voice.offline.OfflineVoice
import io.github.enricof64.eri.device.androidDeviceAgent
import io.github.enricof64.eri.push.Notifier
import io.github.enricof64.eri.security.KeystoreSecretStorage
import io.github.enricof64.eri.security.PrefsKeyValueStorage
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.BrainServices
import io.github.enricof64.eri.shared.sections.SectionsRepository
import io.github.enricof64.eri.shared.assist.ToolLog
import io.github.enricof64.eri.shared.assist.local.LocalAssistant
import io.github.enricof64.eri.shared.assist.local.LocalFirst
import io.github.enricof64.eri.shared.assist.local.LocalOfflineBrain
import io.github.enricof64.eri.shared.assist.local.OfflineQueue
import io.github.enricof64.eri.shared.assist.vision.ExcludedAppsStore
import io.github.enricof64.eri.shared.device.DeviceAgent
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import io.github.enricof64.eri.shared.profile.ProfileDefaults
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.launch

/** Contenitore delle dipendenze, a mano: tre oggetti non valgono un framework di DI. */
class AppContainer(context: Context) : BrainServices {
    init {
        // Log degli strumenti (tool · fonte · risultati · ms) in logcat:
        // `adb logcat -s BrainTools` quando ERI risponde male.
        ToolLog.sink = { android.util.Log.i(ToolLog.TAG, it) }
    }

    override val profiles = PersistentProfileStore(PrefsKeyValueStorage(context), KeystoreSecretStorage(context))
    /**
     * SPEC §56: the spaces of each profile. SPEC §131: Second Brain has no active space
     * and the client adds no `X-Brain-Space` by itself: each work call names its space
     * (Progetti's [io.github.enricof64.eri.shared.net.WorkApi], the work memory
     * and journal view), every other request is personal.
     */
    override val spaces = io.github.enricof64.eri.shared.spaces.SpaceStore(PrefsKeyValueStorage(context), profiles)
    override val http = brainHttpClient()
    override val repository = BrainRepository(profiles, http, spaces)
    /** The pocket pack (SPEC 898): the person's own data kept on the phone for Memorie, Contatti and Agenda; null while the feature is off. */
    val offlinePack = io.github.enricof64.eri.offlinepack.offlinePackHost(context, repository)
    /** The sections' client, one per container. */
    override val sections = SectionsRepository(profiles, http)
    /** The tasks of Task (SPEC 605): one local copy and sync per profile, ERI Task's engine. */
    val tasks = io.github.enricof64.eri.ui.sections.BrainTasks(context, this)
    val deviceAgent: DeviceAgent = androidDeviceAgent(context)
    /** P3: app di cui l'Assist non manda mai testo dello schermo né screenshot (resta sul telefono). */
    val excludedApps = ExcludedAppsStore(PrefsKeyValueStorage(context))
    /** Lavoro che deve sopravvivere a uno schermo o a un servizio (es. registrare un endpoint push). */
    override val appScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    // ── P4 «Locale»: routing a 4 livelli, modello sul telefono, coda offline (SPEC §4.B) ──
    val connectivity = Connectivity(context)
    /** Download grandi (modello locale, pacchetti voce): servizio in primo piano, ripresa, tentativi. */
    val downloads = io.github.enricof64.eri.download.DownloadCenter(context, appScope)
    val localModels = LocalModelManager(context, PrefsKeyValueStorage(context), appScope, downloads)
    val offlineQueue = OfflineQueue(PrefsKeyValueStorage(context))
    /** Ultime previsioni (telefono o home del server): il meteo offline senza internet. */
    val weatherCache = io.github.enricof64.eri.assist.local.WeatherCache(context)
    /**
     * Strumenti SOLO del telefono per quando il server non c'è (meteo, ora, batteria/rete,
     * prossima sveglia): non si annunciano al server, il blocco strumenti del `hello` non cambia.
     */
    val phoneInfo: DeviceAgent = io.github.enricof64.eri.assist.local.phoneInfoAgent(context, connectivity, weatherCache)
    val localFirst = LocalFirst(
        assistant = LocalAssistant(
            agent = deviceAgent,
            model = localModels.model,
            localTime = { java.time.OffsetDateTime.now().withNano(0).toString() },
            info = phoneInfo,
        ),
        online = connectivity::online,
        // Privata = quella della scheda del modello O quella della voce offline di P4b (stesso significato).
        privateMode = {
            localModels.state.value.privateMode ||
                offlineVoice.settings.value.preference == io.github.enricof64.eri.shared.assist.voice.offline.VoicePreference.PRIVATE
        },
        queue = offlineQueue,
        profileId = { profiles.state.value.active?.id },
        now = { java.time.OffsetDateTime.now().withNano(0).toString() },
        log = { android.util.Log.i("BrainLocal", it) },
        offlineCause = connectivity::offlineCause,
        routeLog = { android.util.Log.i(io.github.enricof64.eri.shared.assist.local.TierRouter.LOG_TAG, it) },
    )
    /** SPEC §16.9: the on-device brain cache lent (with the model) to ERI Chat offline. */
    val brainCache = io.github.enricof64.eri.localbrain.BrainCacheStore(context, this)
    /** P4b: voce offline (STT/TTS/parola di attivazione sul telefono, pacchetti dei modelli, connect ibrido). */
    /** Voice recognition («è la voce del proprietario?»): flag, model, the owner's own profile, test-session recorder. Off by default. */
    val speakerVoice = io.github.enricof64.eri.assist.voice.speaker.SpeakerVoice(
        context, appScope, downloads,
        wifiOnly = { offlineVoice.settings.value.wifiOnly },
        userKey = { profiles.state.value.active?.let { it.userId ?: it.id } ?: "local" },
    )
    /** SPEC §850.6: the voice profile is one per person, kept on their server and cached on each device. */
    val speakerSync = io.github.enricof64.eri.assist.voice.speaker.SpeakerProfileSync(
        speakerVoice, appScope, context.getSharedPreferences("voice_speaker", Context.MODE_PRIVATE),
        api = {
            profiles.state.value.active?.let { p -> profiles.token(p.id)?.let { t -> io.github.enricof64.eri.shared.net.SectionsApi(p.serverUrl, t, http) } }
        },
    ).also { sync ->
        speakerVoice.onChanged = { p, replace -> sync.pushAsync(p, replace) }
        speakerVoice.onDeleted = { sync.deleteEverywhereAsync() }
        // app start and every login / profile switch: bring the server's profile here
        appScope.launch {
            profiles.state.map { it.active?.id }.distinctUntilChanged().collect { sync.pull() }
        }
    }
    val offlineVoice = OfflineVoice(context, appScope, downloads).also { ov ->
        // the person's assistant name (cached from /v1/me): the custom wake word is made from it
        ov.assistantName = { profiles.state.value.active?.assistantName }
        // the wake-word half of the person's voice-profile document (docs/dev/voice-profile.md)
        ov.wakeRemote = io.github.enricof64.eri.assist.voice.wake.ServerWakeWordRemote {
            profiles.state.value.active?.let { p -> profiles.token(p.id)?.let { t -> io.github.enricof64.eri.shared.net.SectionsApi(p.serverUrl, t, http) } }
        }
        // P4a ↔ P4b: sul telefono rispondono le regole e il modello locale, non più l'eco.
        ov.brain = LocalOfflineBrain(
            agent = { deviceAgent },
            model = localModels.model,
            queue = offlineQueue,
            profileId = { profiles.state.value.active?.id },
            now = { java.time.OffsetDateTime.now().withNano(0).toString() },
            log = { android.util.Log.i("BrainLocal", it) },
            routeLog = { android.util.Log.i(io.github.enricof64.eri.shared.assist.local.TierRouter.LOG_TAG, it) },
            info = { phoneInfo },
        )
    }

    /**
     * SPEC brain-assist §182: the person's app settings (wake phrase, earcons, calls Wi-Fi,
     * screen privacy) synced with the server, where the web edits them first.
     */
    val appSettings: io.github.enricof64.eri.appsettings.AppSettingsSync by lazy {
        io.github.enricof64.eri.appsettings.AppSettingsSync(context, this)
    }

    init {
        val f = io.github.enricof64.eri.shared.appsettings.AppSettingsFields
        excludedApps.onUserChange = { appSettings.changed(f.SCREEN_EXCLUDED_APPS) }
        offlineVoice.onWakePhraseChanged = { appSettings.changed(f.WAKE_PHRASE) }
        // start and every login / profile switch: follow the server's wake-word profile and keyword lines
        appScope.launch {
            profiles.state.map { it.active?.let { a -> a.id to a.assistantName } }.distinctUntilChanged().collect { offlineVoice.customWake.pull() }
        }
        offlineVoice.customWake.startPolling()
        offlineVoice.onVoicePrefChanged = { field -> appSettings.changed(field) }
        io.github.enricof64.eri.ui.theme.ThemeSettings.onUserChange = { appSettings.changed(f.THEME) }
    }

    /**
     * ERI Chat offline (SPEC §16.9): se la domanda è informativa (meteo, agenda, batteria…)
     * la si legge dal telefono e la si passa al modello come fatto. null = niente da aggiungere.
     */
    suspend fun phoneFacts(question: String): String? = io.github.enricof64.eri.shared.assist.local.LocalInfoRunner(
        run = { tool, args ->
            val a = if (phoneInfo.tools.any { it.name == tool }) phoneInfo else deviceAgent
            a.execute(
                io.github.enricof64.eri.shared.model.DeviceAction(id = "chat-facts", name = tool, args = args, risk = io.github.enricof64.eri.shared.model.Risk.LOW),
                prompt = null, source = "local:chat",
            )
        },
        localTime = { java.time.OffsetDateTime.now().withNano(0).toString() },
    ).answer(question)
}

// open: the Android reference screenshot tests (src/testDebug/.../parity) subclass it to initialise WorkManager before onCreate.
open class BrainApplication : Application() {
    override fun attachBaseContext(base: Context) {
        super.attachBaseContext(base)
        io.github.enricof64.eri.ui.AppText.install(this)
    }

    lateinit var container: AppContainer
        private set

    override fun onCreate() {
        super.onCreate()
        // Before anything reads the profiles: this deployment's default server (build setting).
        // approval sentences follow the app language (the shared model has no resources)
        io.github.enricof64.eri.shared.model.ApprovalLogic.languageProvider = { java.util.Locale.getDefault().language }
        ProfileDefaults.serverUrl = BuildConfig.DEFAULT_SERVER_URL
        container = AppContainer(this)
        Notifier.createChannels(this)
        // read in the app = out of the drawer (the launcher badge counts the drawer)
        io.github.enricof64.eri.inbox.Inbox.watchResolved(this, container)
        io.github.enricof64.eri.push.BrainFocus.onAssistShown = { Notifier.clearConversation(this, io.github.enricof64.eri.shared.push.NotificationGate.ASSIST_KEY) }
        // P7: canale «Chiamate» e lavoro periodico (acceso solo se l'utente ha attivato qualcosa)
        io.github.enricof64.eri.calls.CallerCard.createChannel(this)
        io.github.enricof64.eri.calls.CallsWork.ensure(this)
        io.github.enricof64.eri.assist.voice.offline.WakeWordLiveness.ensureScheduled(this)
        // SPEC §176 «Luoghi e tempi»: richieste di posizione e sincronizzazione dei luoghi (solo se acceso)
        io.github.enricof64.eri.places.PlacesCore.ensure(this)
        // ERI Agenda: invio del calendario di lavoro per il briefing (solo se acceso)
        io.github.enricof64.eri.agenda.AgendaWork.ensure(this)
        // ERI News: periodic refresh (30 min) e aggiornamenti al widget
        io.github.enricof64.eri.news.NewsWork.ensure(this)
        // ERI Brain widget: the Briefing every 15 min (no-op at night), redrawn only on change
        io.github.enricof64.eri.news.BriefingWork.ensure(this)
        OfflineQueueRunner.start(this, container)
        container.brainCache.start()
    }

    override fun onTrimMemory(level: Int) {
        super.onTrimMemory(level)
        if (::container.isInitialized) container.localModels.onTrimMemory(level)
    }
}

val Context.container: AppContainer get() = (applicationContext as BrainApplication).container

/** The container when this really is ERI Brain's application (a unit test or a preview runs with a plain one). */
val Context.containerOrNull: AppContainer? get() = (applicationContext as? BrainApplication)?.container
