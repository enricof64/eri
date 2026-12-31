// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone

import android.app.Application
import android.content.Context
import io.github.enricof64.eri.appsettings.AppSettingsMirror
import io.github.enricof64.eri.appsettings.ThemeBinding
import io.github.enricof64.eri.phone.data.CallWatch
import io.github.enricof64.eri.phone.data.ChannelStore
import io.github.enricof64.eri.phone.recording.CallRecorderClient
import io.github.enricof64.eri.phone.data.PhoneCalls
import io.github.enricof64.eri.phone.data.PhoneProvider
import io.github.enricof64.eri.security.KeystoreSecretStorage
import io.github.enricof64.eri.security.PrefsKeyValueStorage
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.appsettings.AppSettingsFields
import io.github.enricof64.eri.shared.net.SectionsApi
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import io.github.enricof64.eri.shared.profile.ProfileDefaults
import io.github.enricof64.eri.shared.profile.SessionWatch
import io.github.enricof64.eri.shared.sections.SectionsRepository
import io.github.enricof64.eri.ui.theme.ThemeSettings
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import io.github.enricof64.eri.phone.data.SimStore
import io.github.enricof64.eri.phone.data.SpamPrefs
import io.github.enricof64.eri.phone.data.LookupCache
import io.github.enricof64.eri.phone.incall.CallNotifications
import io.github.enricof64.eri.phone.incall.SafeMode
import io.github.enricof64.eri.phone.domain.RecordingUpload
import io.github.enricof64.eri.phone.recording.RecordingState
import io.github.enricof64.eri.phone.domain.NeverRecord
import io.github.enricof64.eri.phone.domain.RecordingBacklog
import io.github.enricof64.eri.phone.domain.RecordingMeta
import java.io.File
import java.time.Instant
import java.time.ZoneId

/**
 * Hand-written dependencies, as in the other apps. The phone part (contacts,
 * call log, placing calls) works with NO profile: a dialer must never depend
 * on the server. A profile adds the ERI layer — caller card, «Chiama con»
 * synced, after-call actions.
 */
class PhoneContainer(context: Context) {
    val context: Context = context.applicationContext
    val profiles = PersistentProfileStore(PrefsKeyValueStorage(context), KeystoreSecretStorage(context))
    val session = SessionWatch(profiles) { System.currentTimeMillis() }
    val http = brainHttpClient(observer = session::observe)
    val repository = BrainRepository(profiles, http)
    val sections = SectionsRepository(profiles, http)
    /** App-wide work (uploads, settings sync): an uncaught error is logged, never a crash (p2.7). */
    val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default +
        kotlinx.coroutines.CoroutineExceptionHandler { _, e -> android.util.Log.w("EriPhone", "background coroutine failed", e) })

    val provider = PhoneProvider(context)
    /** §895: WhatsApp's missed calls, from its notifications; off until switched on. */
    val waMissed = io.github.enricof64.eri.phone.data.WaMissedStore(context)
    val calls = PhoneCalls(context, provider)
    val channels = ChannelStore(context)
    val contactsWriter = io.github.enricof64.eri.phone.data.ContactsWriter(context)
    val callWatch = CallWatch(context)
    val sims = SimStore(context)
    val spam = SpamPrefs(context)
    /** SPEC 1005/1006: «Let <name> call me», «Contact card», «Save data on calls». */
    val assistantCalls = io.github.enricof64.eri.phone.data.AssistantCallPrefs(context)
    val callConfirm = io.github.enricof64.eri.phone.data.CallConfirmPrefs(context)
    val lookups = LookupCache(context)
    val replies = io.github.enricof64.eri.phone.data.ReplyStore(context)
    val autoRecord = io.github.enricof64.eri.phone.data.RecordPrefs(context)
    val blocker = io.github.enricof64.eri.phone.data.Blocker(context)
    /** §189.32: «Dopo la chiamata» once per call. */
    val afterCalls = io.github.enricof64.eri.phone.data.AfterCallStore(context)
    /** §189.33: the whole contact for the contact page. */
    val contactReader = io.github.enricof64.eri.phone.data.ContactReader(context)
    /** The person cards kept (encrypted) for calls made offline, the owner's own number keys, and the nickname-first choice. */
    private val cardSecrets = KeystoreSecretStorage(context)
    val cardCache = io.github.enricof64.eri.phone.domain.CardCache(cardSecrets) { System.currentTimeMillis() }
    val selfKeys = io.github.enricof64.eri.phone.data.SelfKeysStore(cardSecrets)
    val neverRecord = io.github.enricof64.eri.phone.data.NeverRecordStore(cardSecrets)
    val nickPrefs = io.github.enricof64.eri.phone.data.NickPrefs(context)
    /** One-line results for whichever screen is open (keys of PhoneViewModel's messages). */
    val messages = MutableSharedFlow<String>(extraBufferCapacity = 4)
    /** §189.8, experimental: off until the person turns it on and Shizuku allows it. */
    val recorder = CallRecorderClient(context).also { calls.shell = it }
    /** §189.26: Wi-Fi calling switched off to record, always put back. */
    val wifiGuard = io.github.enricof64.eri.phone.data.WifiCallingGuard(context, recorder)
    /** §189.27: record other apps' VoIP calls, per-app choice, no overlay. */
    val voipPrefs = io.github.enricof64.eri.phone.data.VoipPrefs(context)
    /** The after-call notes waiting for the server (offline-first); nothing is read until the first use, off the main thread. */
    val noteOutbox = io.github.enricof64.eri.phone.data.NoteOutboxStore(context)

    /** SPEC §182: theme + `phone_contact_channels`, the same mirror as ERI Chat/Note/Task. */
    val appSettings = AppSettingsMirror(context, profiles, http, scope, listOf(ThemeBinding(context), channels.binding, spam.binding, replies.binding, assistantCalls.binding))

    init {
        // one uploader for the whole process: the main screen and the in-call screen both record
        scope.launch { recorder.state.collect { r -> if (r != null && r.finished) upload(r) } }
        // notes left from the after-call popup and not yet delivered (no network then, process killed): try again
        val appContext = context
        scope.launch(Dispatchers.IO) {
            noteOutbox.load()
            if (noteOutbox.pending()) io.github.enricof64.eri.phone.data.NoteUploadWorker.schedule(appContext)
        }
        // recordings left on the phone by a failed upload, and a fresh «never record» list; then again every few hours
        val ctx = context
        scope.launch(Dispatchers.IO) {
            kotlinx.coroutines.delay(20_000) // let the start-up work and the network settle
            runCatching { io.github.enricof64.eri.phone.data.RecordingBacklogSweep.run(this@PhoneContainer) }
            io.github.enricof64.eri.phone.data.RecordingBacklogWorker.schedule(ctx)
        }
        // a Wi-Fi calling switched off by ERI and not put back (crash, kill): put it back now
        scope.launch(Dispatchers.IO) {
            if (wifiGuard.pendingRestore() && io.github.enricof64.eri.phone.incall.CallsRegistry.ui.value.isEmpty()) {
                kotlinx.coroutines.delay(3_000) // Shizuku's binder arrives a moment after start
                wifiGuard.restoreAll()
            }
        }
    }

    /** A finished recording goes straight to the Brain's call import (P7b): transcript, summary, caller card. */
    private suspend fun upload(r: RecordingState) {
        if (r.discarded) { recorder.consume(deleteFile = true); return }
        // an error and next to no audio: nothing worth sending or keeping
        if (r.error != null && r.durationMs <= 3_000) { recorder.consume(deleteFile = true); messages.tryEmit("recording_failed"); return }
        // a recording that stopped with an error is still sent when it holds audio: ADTS keeps
        // everything up to the last frame (the call dropping mid-read is the common case)
        val meta = RecordingMeta(r.number, r.outgoing, r.durationMs, r.voipPackage)
        val ok = sendRecording(r.file, r.startedAtMillis, meta)
        // a failed upload keeps the file AND its details: the backlog sweep retries it (the server dedups by file name)
        if (!ok) withContext(Dispatchers.IO) {
            runCatching { File(r.file.parentFile, RecordingBacklog.metaName(r.startedAtMillis)).writeText(meta.encode()) }
        }
        recorder.consume(deleteFile = ok)
        messages.tryEmit(if (ok) "recording_sent" else "recording_failed")
    }

    /** Sends one recording file; true when the Brain took it. */
    suspend fun sendRecording(file: File, startedAtMillis: Long, meta: RecordingMeta): Boolean = runCatching {
        val api = brain() ?: error("no profile")
        val bytes = withContext(Dispatchers.IO) { file.readBytes() }
        val ts = Instant.ofEpochMilli(startedAtMillis).atZone(ZoneId.systemDefault()).toOffsetDateTime().toString()
        // a VoIP recording goes up without a number, named by its app (§189.27)
        if (meta.voipPackage != null)
            api.uploadCall(bytes, RecordingUpload.voipFilename(meta.voipPackage, startedAtMillis), RecordingUpload.MIME,
                "in", null, ts, meta.durationMs / 1000.0)
        else
            api.uploadCall(bytes, RecordingUpload.filename(meta.number, startedAtMillis), RecordingUpload.MIME,
                RecordingUpload.direction(meta.outgoing), meta.number, ts, meta.durationMs / 1000.0)
    }.isSuccess

    /** Where recordings are written (and left when an upload fails). */
    fun recordingsDir(): File = File(context.noBackupFilesDir, "recordings")

    /**
     * Refreshes the «never record» list from the server, so a cold incoming call does not use an old one. Keeps the old list
     * when the server cannot be reached. The in-call service does not call this at call start: the answer would arrive after
     * the auto-record decision, so the list is only as fresh as the last app start / background run (see the phone docs).
     */
    suspend fun refreshNeverRecord() {
        val api = brain() ?: return
        val entries = runCatching { api.callerIndex().entries }.getOrNull() ?: return
        val never = NeverRecord.keys(entries)
        if (never != neverRecord.get()) neverRecord.set(never)
    }

    /**
     * The online lookup of an unknown number (§189.12): null when off, offline, not connected,
     * or the number is a contact (the server says `contact` and nothing was searched).
     */
    suspend fun lookup(number: String): io.github.enricof64.eri.shared.model.CallerLookup? {
        if (!spam.on.value) return null
        val api = brain() ?: return null
        val r = runCatching { api.callerLookup(number, timeoutMs = 4_000) }.getOrNull() ?: return null
        lookups.put(number, r.verdict)
        return r
    }

    /** The active profile's API, or null without one (the dialer then shows no ERI layer). */
    suspend fun brain(): SectionsApi? = if (profiles.state.value.active == null) null else runCatching { sections.api() }.getOrNull()
}

class PhoneApplication : Application() {
    lateinit var container: PhoneContainer
        private set

    /** Null when it could not be built (G1): calls still work, the rest shows a safe screen. */
    var containerOrNull: PhoneContainer? = null
        private set

    override fun onCreate() {
        super.onCreate()
        // first: count crashes during calls, so a crash loop never prevents answering (G1)
        SafeMode.install(this)
        runCatching { CallNotifications.channels(this) }
        runCatching { io.github.enricof64.eri.phone.push.PhoneNotifier.createChannels(this) }
        ProfileDefaults.serverUrl = BuildConfig.DEFAULT_SERVER_URL
        try {
            val c = PhoneContainer(this)
            container = c
            containerOrNull = c
            ThemeSettings.onUserChange = { c.appSettings.changed(AppSettingsFields.THEME) }
            c.channels.onUserChange = { c.appSettings.changed(AppSettingsFields.PHONE_CONTACT_CHANNELS) }
            c.spam.onUserChange = { c.appSettings.changed(AppSettingsFields.PHONE_SPAM_LOOKUP) }
            c.replies.onUserChange = { c.appSettings.changed(AppSettingsFields.PHONE_REPLY_TEMPLATES) }
            c.assistantCalls.onUserChange = { field -> c.appSettings.changed(field) }
            // the assistant's incoming calls: this app's own UnifiedPush registration (a no-op until the person turned «Let <name> call me» on)
            runCatching { io.github.enricof64.eri.phone.push.PhonePushManager.registerAll(this) }
            // §189.27: start/stop the VoIP monitor per the person's choice
            io.github.enricof64.eri.phone.incall.VoipMonitorService.sync(this)
            // blocked numbers saved in a raw spelling also get their canonical E.164 row (additive, idempotent)
            c.scope.launch(Dispatchers.IO) { runCatching { c.blocker.migrate() } }
        } catch (t: Throwable) {
            android.util.Log.e("EriPhone", "container failed: safe mode", t)
            SafeMode.containerError = t
        }
    }
}

val Context.phoneContainer: PhoneContainer get() = (applicationContext as PhoneApplication).container

/** The container if it was built (G1): the in-call path uses only this. */
val Context.phoneContainerOrNull: PhoneContainer? get() = (applicationContext as? PhoneApplication)?.containerOrNull
