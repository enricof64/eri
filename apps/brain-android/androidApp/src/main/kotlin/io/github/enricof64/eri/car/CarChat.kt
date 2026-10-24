package io.github.enricof64.eri.car

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.app.Person
import androidx.core.app.RemoteInput
import androidx.core.content.ContextCompat
import androidx.core.content.edit
import androidx.core.content.pm.ShortcutInfoCompat
import androidx.core.content.pm.ShortcutManagerCompat
import androidx.core.graphics.drawable.IconCompat
import io.github.enricof64.eri.BuildConfig
import io.github.enricof64.eri.MainActivity
import io.github.enricof64.eri.R
import io.github.enricof64.eri.assist.voice.VoiceController
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.assist.voice.AssistVoiceSession
import io.github.enricof64.eri.shared.assist.voice.AudioPlayback
import io.github.enricof64.eri.shared.assist.voice.EnergyVad
import io.github.enricof64.eri.shared.assist.voice.VoiceEvent
import io.github.enricof64.eri.shared.model.AssistMode
import io.github.enricof64.eri.shared.model.ClientMessage
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.filterIsInstance
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.mapNotNull
import kotlinx.coroutines.flow.merge
import kotlinx.coroutines.withTimeoutOrNull
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter

/**
 * L'escamotage per parlare con ERI in Android Auto SENZA aprire la sua app e
 * senza il tasto del volante (che resta a Gemini): ERI si presenta come una
 * CHAT nelle notifiche di messaggistica.
 *
 * Android Auto mostra le notifiche MessagingStyle con l'azione «Rispondi»
 * (RemoteInput): la voce dell'auto (Gemini) legge il messaggio, l'utente
 * detta la risposta, Android Auto la consegna a [CarChatReceiver] come testo.
 * ERI la manda al server come turno scritto e risponde con un nuovo messaggio,
 * che l'auto legge. Gemini fa solo da dettatura e lettore: il cervello è ERI.
 *
 * Vale anche da sideload: «Origini sconosciute» (opzioni sviluppatore di
 * Android Auto) copre le notifiche di messaggistica, non serve installarla
 * «da Play» come per l'app a template.
 *
 * Niente strumenti del telefono qui (SMS, chiamate, navigazione): non c'è uno
 * schermo per confermarli. Per quelli c'è la car app («Parla con ERI»).
 */
object CarChat {
    const val CHANNEL = "eri_car_chat"
    private const val NOTIFICATION_ID = 0xE121
    private const val SHORTCUT_ID = "eri-car-chat"
    const val ACTION_REPLY = "io.github.enricof64.eri.car.CHAT_REPLY"
    const val ACTION_READ = "io.github.enricof64.eri.car.CHAT_READ"
    const val REPLY_KEY = "eri_car_reply"
    private const val PREFS = "car_chat"
    private const val PREF_AUTO = "greet_on_connect"
    private const val TURN_TIMEOUT_MS = 40_000L

    private val log = CarChatLog()

    /** Saluto automatico all'aggancio di Android Auto (Profili → Android Auto). Acceso di default. */
    fun autoGreet(context: Context): Boolean =
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getBoolean(PREF_AUTO, true)

    fun setAutoGreet(context: Context, on: Boolean) {
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit { putBoolean(PREF_AUTO, on) }
    }

    fun createChannel(context: Context) {
        val nm = context.getSystemService(NotificationManager::class.java) ?: return
        if (nm.getNotificationChannel(CHANNEL) != null) return
        nm.createNotificationChannel(
            NotificationChannel(CHANNEL, "ERI in auto", NotificationManager.IMPORTANCE_HIGH).apply {
                description = "La chat con ERI nelle notifiche di Android Auto: rispondi a voce per chiederle qualcosa."
            },
        )
    }

    /** Apre (o riapre) la conversazione col saluto: la si vede nelle notifiche dell'auto. */
    @Synchronized
    fun greet(context: Context) {
        log.clear()
        log.eri(CarChatLog.GREETING, System.currentTimeMillis())
        post(context, alert = true)
    }

    /** Risposta dettata in auto: mostrata subito, poi il turno col server e la risposta di ERI. */
    suspend fun onReply(context: Context, text: String) {
        synchronized(this) {
            log.user(text, System.currentTimeMillis())
            // Android Auto aspetta che la notifica cambi dopo una risposta.
            post(context, alert = false)
        }
        val answer = runCatching { ask(context, text) }
            .onFailure { Log.w(CAR_TAG, "chat in auto: turno fallito", it) }
            .getOrNull()
        synchronized(this) {
            log.eri(answer ?: "Non riesco a raggiungere il server. Riprova tra poco.", System.currentTimeMillis())
            post(context, alert = true)
        }
    }

    fun markRead(context: Context) {
        NotificationManagerCompat.from(context).cancel(NOTIFICATION_ID)
    }

    // ── Il turno col server ─────────────────────────────────────────────────

    /** Un turno scritto sul WebSocket dell'Assist, senza microfono né audio (tts=false). */
    private suspend fun ask(context: Context, text: String): String? {
        val app = context.applicationContext.container
        @OptIn(kotlinx.coroutines.ExperimentalCoroutinesApi::class)
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default.limitedParallelism(1))
        val session = AssistVoiceSession(
            scope = scope,
            connect = { hello -> app.repository.assistSocket().connect(hello) },
            hello = ClientMessage.Hello(
                deviceId = VoiceController.deviceId(context),
                appVersion = BuildConfig.VERSION_NAME,
                mode = AssistMode.CAR,
                tts = false,
            ),
            capture = null,
            vad = EnergyVad(),
            playback = SilentPlayback,
            agent = null,
            log = { Log.i(CAR_TAG, "chat: $it") },
            contextProvider = {
                ClientMessage.Context(
                    localTime = OffsetDateTime.now().format(DateTimeFormatter.ISO_OFFSET_DATE_TIME),
                    timezone = ZoneId.systemDefault().id,
                    mode = "car",
                )
            },
        )
        return try {
            withTimeoutOrNull(TURN_TIMEOUT_MS) {
                // Ci si iscrive PRIMA di mandare il testo: l'evento non va perso.
                val outcome = merge(
                    // "" = niente risposta utile (errore, annullato): il chiamante scrive l'errore.
                    session.events.filterIsInstance<VoiceEvent.TurnCompleted>().map { e ->
                        if (e.error != null || e.cancelled) "" else e.answer
                    },
                    session.state.mapNotNull { s -> s.error?.takeIf { !s.turnActive }?.let { "" } },
                )
                kotlinx.coroutines.coroutineScope {
                    val first = async(start = kotlinx.coroutines.CoroutineStart.UNDISPATCHED) { outcome.first() }
                    session.sendText(text)
                    first.await().ifBlank { null }
                }
            }
        } finally {
            session.close { scope.cancel() }
        }
    }

    private object SilentPlayback : AudioPlayback {
        override fun start(sampleRate: Int) {}
        override fun write(pcm: ByteArray) {}
        override suspend fun drain() {}
        override fun stop() {}
    }

    // ── La notifica ─────────────────────────────────────────────────────────

    private fun post(context: Context, alert: Boolean) {
        if (ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            Log.w(CAR_TAG, "chat in auto: notifiche non permesse")
            return
        }
        createChannel(context)
        val icon = IconCompat.createWithResource(context, R.mipmap.ic_launcher)
        val eri = Person.Builder().setName("ERI").setKey("eri").setIcon(icon).setBot(true).build()
        val me = Person.Builder().setName("Tu").setKey("me").build()
        pushShortcut(context, eri, icon)

        val style = NotificationCompat.MessagingStyle(me).setConversationTitle("ERI")
        for (m in log.messages) style.addMessage(m.text, m.atMillis, if (m.fromEri) eri else me)

        val reply = NotificationCompat.Action.Builder(
            io.github.enricof64.eri.core.designsystem.R.drawable.ic_stat_eri_orb, "Rispondi",
            PendingIntent.getBroadcast(
                context, 1,
                Intent(context, CarChatReceiver::class.java).setAction(ACTION_REPLY),
                // MUTABLE: Android Auto ci scrive dentro il testo dettato (RemoteInput).
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_MUTABLE,
            ),
        )
            .setSemanticAction(NotificationCompat.Action.SEMANTIC_ACTION_REPLY)
            .setShowsUserInterface(false)
            .addRemoteInput(RemoteInput.Builder(REPLY_KEY).setLabel("Chiedi a ERI").build())
            .build()
        val read = NotificationCompat.Action.Builder(
            io.github.enricof64.eri.core.designsystem.R.drawable.ic_stat_eri_orb, "Segna come letto",
            PendingIntent.getBroadcast(
                context, 2,
                Intent(context, CarChatReceiver::class.java).setAction(ACTION_READ),
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
            ),
        )
            .setSemanticAction(NotificationCompat.Action.SEMANTIC_ACTION_MARK_AS_READ)
            .setShowsUserInterface(false)
            .build()

        val open = PendingIntent.getActivity(
            context, 3, Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        val n = NotificationCompat.Builder(context, CHANNEL)
            .setSmallIcon(io.github.enricof64.eri.core.designsystem.R.drawable.ic_stat_eri_orb)
            .setStyle(style)
            .setCategory(NotificationCompat.CATEGORY_MESSAGE)
            .setShortcutId(SHORTCUT_ID)
            .setContentIntent(open)
            .addAction(reply)
            .addInvisibleAction(read)
            .setOnlyAlertOnce(!alert)
            .setSilent(!alert)
            .setAutoCancel(false)
            .build()
        runCatching { NotificationManagerCompat.from(context).notify(NOTIFICATION_ID, n) }
            .onFailure { Log.w(CAR_TAG, "chat in auto: notifica non pubblicata", it) }
    }

    /** Scorciatoia di conversazione (Android 11+): la notifica finisce tra le «Conversazioni». */
    private fun pushShortcut(context: Context, eri: Person, icon: IconCompat) {
        runCatching {
            ShortcutManagerCompat.pushDynamicShortcut(
                context,
                ShortcutInfoCompat.Builder(context, SHORTCUT_ID)
                    .setShortLabel("ERI")
                    .setLongLived(true)
                    .setPerson(eri)
                    .setIcon(icon)
                    .setIntent(Intent(context, MainActivity::class.java).setAction(Intent.ACTION_MAIN))
                    .build(),
            )
        }.onFailure { Log.w(CAR_TAG, "chat in auto: scorciatoia non creata", it) }
    }
}
