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

/**
 * Hand-written dependencies, as in the other apps. The phone part (contacts,
 * call log, placing calls) works with NO profile: a dialer must never depend
 * on the server. A profile adds the ERI layer — caller card, «Chiama con»
 * synced, after-call actions.
 */
class PhoneContainer(context: Context) {
    val profiles = PersistentProfileStore(PrefsKeyValueStorage(context), KeystoreSecretStorage(context))
    val session = SessionWatch(profiles) { System.currentTimeMillis() }
    val http = brainHttpClient(observer = session::observe)
    val repository = BrainRepository(profiles, http)
    val sections = SectionsRepository(profiles, http)
    val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)

    val provider = PhoneProvider(context)
    val calls = PhoneCalls(context, provider)
    val channels = ChannelStore(context)
    val callWatch = CallWatch(context)
    /** §188.8, experimental: off until the person turns it on and Shizuku allows it. */
    val recorder = CallRecorderClient(context)

    /** SPEC §182: theme + `phone_contact_channels`, the same mirror as ERI Chat/Note/Task. */
    val appSettings = AppSettingsMirror(context, profiles, http, scope, listOf(ThemeBinding(context), channels.binding))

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
    }
}

val Context.phoneContainer: PhoneContainer get() = (applicationContext as PhoneApplication).container
