package io.github.enricof64.eri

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

/** Contenitore delle dipendenze, a mano: tre oggetti non valgono un framework di DI. */
class AppContainer(context: Context) {
    init {
        // Log degli strumenti (tool · fonte · risultati · ms) in logcat:
        // `adb logcat -s BrainTools` quando ERI risponde male.
        ToolLog.sink = { android.util.Log.i(ToolLog.TAG, it) }
    }

    val profiles = PersistentProfileStore(PrefsKeyValueStorage(context), KeystoreSecretStorage(context))
    /**
     * SPEC §56: the spaces of each profile. SPEC §131: Second Brain has no active space
     * and the client adds no `X-Brain-Space` by itself: each work call names its space
     * (the Lavoro shell's [io.github.enricof64.eri.shared.net.WorkApi], the work memory
     * and journal view), every other request is personal.
     */
    val spaces = io.github.enricof64.eri.shared.spaces.SpaceStore(PrefsKeyValueStorage(context), profiles)
    /** «Modalità Lavoro» per profile on this device (SPEC §131). */
    val workLens = io.github.enricof64.eri.ui.work.WorkLensStore(PrefsKeyValueStorage(context))
    val http = brainHttpClient()
    val repository = BrainRepository(profiles, http, spaces)
    val deviceAgent: DeviceAgent = androidDeviceAgent(context)
    /** P3: app di cui l'Assist non manda mai testo dello schermo né screenshot (resta sul telefono). */
    val excludedApps = ExcludedAppsStore(PrefsKeyValueStorage(context))
    /** Lavoro che deve sopravvivere a uno schermo o a un servizio (es. registrare un endpoint push). */
    val appScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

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
    val offlineVoice = OfflineVoice(context, appScope, downloads).also { ov ->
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
     * SPEC brain-assist §179: the person's app settings (wake phrase, earcons, calls Wi-Fi,
     * screen privacy) synced with the server, where the web edits them first.
     */
    val appSettings: io.github.enricof64.eri.appsettings.AppSettingsSync by lazy {
        io.github.enricof64.eri.appsettings.AppSettingsSync(context, this)
    }

    init {
        val f = io.github.enricof64.eri.shared.appsettings.AppSettingsFields
        excludedApps.onUserChange = { appSettings.changed(f.SCREEN_EXCLUDED_APPS) }
        offlineVoice.onWakePhraseChanged = { appSettings.changed(f.WAKE_PHRASE) }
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

class BrainApplication : Application() {
    lateinit var container: AppContainer
        private set

    override fun onCreate() {
        super.onCreate()
        // Before anything reads the profiles: this deployment's default server (build setting).
        ProfileDefaults.serverUrl = BuildConfig.DEFAULT_SERVER_URL
        container = AppContainer(this)
        Notifier.createChannels(this)
        // P7: canale «Chiamate» e lavoro periodico (acceso solo se l'utente ha attivato qualcosa)
        io.github.enricof64.eri.calls.CallerCard.createChannel(this)
        io.github.enricof64.eri.calls.CallsWork.ensure(this)
        // SPEC §176 «Luoghi e tempi»: richieste di posizione e sincronizzazione dei luoghi (solo se acceso)
        io.github.enricof64.eri.places.PlacesCore.ensure(this)
        // ERI Agenda: invio del calendario di lavoro per il briefing (solo se acceso)
        io.github.enricof64.eri.agenda.AgendaWork.ensure(this)
        // ERI News: periodic refresh (30 min) e aggiornamenti al widget
        io.github.enricof64.eri.news.NewsWork.ensure(this)
        // ERI Brain widget: the Briefing every 15 min (no-op at night), redrawn only on change
        io.github.enricof64.eri.news.BriefingWork.ensure(this)
        OfflineQueueRunner.start(this, container)
        // «ERI in auto» come chat nelle notifiche: saluto quando Android Auto si collega.
        io.github.enricof64.eri.car.CarChat.createChannel(this)
        watchAndroidAuto()
        container.brainCache.start()
    }

    /**
     * Android Auto collegato (proiezione) → ERI apre la sua chat nelle notifiche
     * dell'auto ([io.github.enricof64.eri.car.CarChat]). Funziona finché il processo è vivo
     * (di solito sì: il NotificationListener lo tiene su); altrimenti la chat si
     * apre da Profili → Android Auto.
     */
    private fun watchAndroidAuto() {
        val projection = androidx.car.app.connection.CarConnection.CONNECTION_TYPE_PROJECTION
        var last = androidx.car.app.connection.CarConnection.CONNECTION_TYPE_NOT_CONNECTED
        runCatching {
            androidx.car.app.connection.CarConnection(this).type.observeForever { type ->
                if (type == projection && last != projection && io.github.enricof64.eri.car.CarChat.autoGreet(this)) {
                    android.util.Log.i("BrainCar", "Android Auto collegato: apro la chat di ERI nelle notifiche")
                    io.github.enricof64.eri.car.CarChat.greet(this)
                }
                last = type
            }
        }.onFailure { android.util.Log.w("BrainCar", "stato di Android Auto non leggibile", it) }
    }

    override fun onTrimMemory(level: Int) {
        super.onTrimMemory(level)
        if (::container.isInitialized) container.localModels.onTrimMemory(level)
    }
}

val Context.container: AppContainer get() = (applicationContext as BrainApplication).container
