package io.github.enricof64.eri.messaggi

import android.app.Application
import android.content.Context
import io.github.enricof64.eri.messaggi.data.MatrixApi
import io.github.enricof64.eri.messaggi.data.MatrixSession
import io.github.enricof64.eri.messaggi.data.MatrixSyncEngine
import io.github.enricof64.eri.security.KeystoreSecretStorage
import io.github.enricof64.eri.security.PrefsKeyValueStorage
import io.github.enricof64.eri.shared.net.brainHttpClient
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob

/** Hand-written dependencies, as in the other apps: no DI framework. */
class MessaggiContainer(context: Context) {
    val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private val http = brainHttpClient()
    private val api = MatrixApi(http)
    val session = MatrixSession(PrefsKeyValueStorage(context), KeystoreSecretStorage(context))
    val engine = MatrixSyncEngine(api, session, scope)
}

class MessaggiApplication : Application() {
    lateinit var container: MessaggiContainer
        private set

    override fun onCreate() {
        super.onCreate()
        container = MessaggiContainer(this)
    }
}

val Context.messaggiContainer: MessaggiContainer get() = (applicationContext as MessaggiApplication).container
