package io.github.enricof64.eri.messaggi

import android.app.Application
import android.content.Context
import io.github.enricof64.eri.messaggi.data.AndroidContactNameResolver
import io.github.enricof64.eri.messaggi.data.AvatarLoader
import io.github.enricof64.eri.messaggi.data.FullImageLoader
import io.github.enricof64.eri.messaggi.data.ImageThumbnailLoader
import io.github.enricof64.eri.messaggi.data.MatrixApi
import io.github.enricof64.eri.messaggi.data.MatrixSession
import io.github.enricof64.eri.messaggi.data.MatrixSyncEngine
import io.github.enricof64.eri.messaggi.data.MediaFileCache
import io.github.enricof64.eri.security.KeystoreSecretStorage
import io.github.enricof64.eri.security.PrefsKeyValueStorage
import io.github.enricof64.eri.shared.net.brainHttpClient
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch

/** Hand-written dependencies, as in the other apps: no DI framework. */
class MessaggiContainer(context: Context) {
    val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private val http = brainHttpClient()
    private val api = MatrixApi(http)
    private val contacts = AndroidContactNameResolver(context)
    val session = MatrixSession(PrefsKeyValueStorage(context), KeystoreSecretStorage(context))
    val engine = MatrixSyncEngine(api, session, scope, resolveContact = contacts::nameFor)
    val avatars = AvatarLoader(api, session)
    val imageThumbnails = ImageThumbnailLoader(api, session)
    val fullImages = FullImageLoader(api, session)
    // `cacheDir`, not `filesDir`: audio/video downloaded here (P1 points 2-3) are a disposable
    // re-fetchable copy of what is already on the homeserver, not data of its own — exactly what
    // the cache directory is for, including the OS's own low-space cleanup of it.
    val mediaFiles = MediaFileCache(api, session, context.cacheDir)

    /** Runs the contacts query ahead of time, off `Dispatchers.Default`/off `MatrixSyncEngine`'s
     * own lock (see [AndroidContactNameResolver]'s doc) — called once at startup (covers
     * "permission already granted from a previous run") and again right after the runtime
     * permission prompt resolves (see `MainActivity`). A no-op if the permission isn't granted. */
    fun preloadContacts() {
        scope.launch(Dispatchers.IO) { contacts.preload() }
    }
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
