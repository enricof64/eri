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
import io.github.enricof64.eri.phone.domain.RecordingUpload
import io.github.enricof64.eri.phone.recording.RecordingState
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
    val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)

    val provider = PhoneProvider(context)
    val calls = PhoneCalls(context, provider)
    val channels = ChannelStore(context)
    val contactsWriter = io.github.enricof64.eri.phone.data.ContactsWriter(context)
    val callWatch = CallWatch(context)
    val sims = SimStore(context)
    val spam = SpamPrefs(context)
    val lookups = LookupCache(context)
    val replies = io.github.enricof64.eri.phone.data.ReplyStore(context)
    val autoRecord = io.github.enricof64.eri.phone.data.RecordPrefs(context)
    val blocker = io.github.enricof64.eri.phone.data.Blocker(context)
    /** One-line results for whichever screen is open (keys of PhoneViewModel's messages). */
    val messages = MutableSharedFlow<String>(extraBufferCapacity = 4)
    /** §189.8, experimental: off until the person turns it on and Shizuku allows it. */
    val recorder = CallRecorderClient(context).also { calls.shell = it }

    /** SPEC §182: theme + `phone_contact_channels`, the same mirror as ERI Chat/Note/Task. */
    val appSettings = AppSettingsMirror(context, profiles, http, scope, listOf(ThemeBinding(context), channels.binding, spam.binding, replies.binding))

    init {
        // one uploader for the whole process: the main screen and the in-call screen both record
        scope.launch { recorder.state.collect { r -> if (r != null && r.finished) upload(r) } }
    }

    /** A finished recording goes straight to the Brain's call import (P7b): transcript, summary, caller card. */
    private suspend fun upload(r: RecordingState) {
        val ok = r.error == null && runCatching {
            val api = brain() ?: error("no profile")
            val bytes = withContext(Dispatchers.IO) { r.file.readBytes() }
            val ts = Instant.ofEpochMilli(r.startedAtMillis).atZone(ZoneId.systemDefault()).toOffsetDateTime().toString()
            api.uploadCall(bytes, RecordingUpload.filename(r.number, r.startedAtMillis), RecordingUpload.MIME,
                RecordingUpload.direction(r.outgoing), r.number, ts, r.durationMs / 1000.0)
        }.isSuccess
        // a failed upload keeps the file for the next attempt (the server dedups by file name)
        recorder.consume(deleteFile = ok)
        messages.tryEmit(if (ok) "recording_sent" else "recording_failed")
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

    override fun onCreate() {
        super.onCreate()
        ProfileDefaults.serverUrl = BuildConfig.DEFAULT_SERVER_URL
        container = PhoneContainer(this)
        ThemeSettings.onUserChange = { container.appSettings.changed(AppSettingsFields.THEME) }
        container.channels.onUserChange = { container.appSettings.changed(AppSettingsFields.PHONE_CONTACT_CHANNELS) }
        container.spam.onUserChange = { container.appSettings.changed(AppSettingsFields.PHONE_SPAM_LOOKUP) }
        container.replies.onUserChange = { container.appSettings.changed(AppSettingsFields.PHONE_REPLY_TEMPLATES) }
        CallNotifications.channels(this)
    }
}

val Context.phoneContainer: PhoneContainer get() = (applicationContext as PhoneApplication).container
