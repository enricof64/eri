// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files.app.provider

import android.os.Handler
import android.os.HandlerThread
import io.github.enricof64.eri.filesui.FilesEnv
import io.github.enricof64.eri.files.IncomingFile
import io.github.enricof64.eri.files.UploadStore
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.drop
import kotlinx.coroutines.launch
import java.io.File
import java.util.concurrent.ConcurrentHashMap

/** A signed-in profile as the roots list names it. */
internal class ProviderProfile(val id: String, val label: String)

/**
 * Everything the provider takes from the app, behind one interface: the app gives it the container's sessions; a test gives it a fake
 * backend. The provider is created BEFORE `Application.onCreate` runs, so nothing here may be touched until the first call.
 */
internal interface ProviderDeps {
    val authority: String
    /** Where a file being written is staged until its writer closes it (private storage the app's sweep does not touch). */
    val stagingDir: File
    /** The profiles that can have roots: signed in, not the demo. An empty list = no roots. */
    fun profiles(): List<ProviderProfile>
    /** The screens' environment of a profile (same session, queue and local files); null for an unknown profile or one with no files server. */
    fun env(profileId: String): FilesEnv?
    fun uploadStore(profileId: String): UploadStore?
    /** Moves [staged] into the queue's private folder and returns the reference the queue reads, or null when that failed. */
    fun queueFile(name: String, staged: File): IncomingFile?
    /** Runs the profile's upload queue now (the worker); a no-op in a test. */
    fun kick(profileId: String)
    /** A value that changes when a profile is added, removed or edited (the provider drops what it cached and tells the system). */
    val changes: Flow<List<String>>
    val nowMs: () -> Long
}

/** The provider's own state: one scope, the per-profile environments (invalidated when the profile list changes), the close-handler thread. */
internal class ProviderSessions(private val deps: ProviderDeps, private val onProfilesChanged: () -> Unit, private val onUploadsFinished: (profile: String) -> Unit) {
    val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val envs = ConcurrentHashMap<String, FilesEnv>()
    /** The queues already watched: the container keeps ONE per profile, so a rebuilt environment must not add a second watcher. */
    private val watched: MutableSet<Any> = ConcurrentHashMap.newKeySet()

    init {
        scope.launch { deps.changes.distinctUntilChanged().drop(1).collect { envs.clear(); onProfilesChanged() } }
    }

    fun profiles(): List<ProviderProfile> = deps.profiles()

    fun env(profile: String): FilesEnv? {
        envs[profile]?.let { return it }
        if (deps.profiles().none { it.id == profile }) return null
        val e = deps.env(profile) ?: return null
        if (envs.putIfAbsent(profile, e) != null) return envs[profile]
        e.uploads?.let { u -> if (watched.add(u)) scope.launch { u.finished.drop(1).collect { onUploadsFinished(profile) } } }
        return e
    }

    fun uploadStore(profile: String) = deps.uploadStore(profile)
    fun queueFile(name: String, staged: File) = deps.queueFile(name, staged)
    fun kick(profile: String) = deps.kick(profile)
    val stagingDir get() = deps.stagingDir
    val nowMs get() = deps.nowMs

    /** The thread whose looper runs the "writer closed" callbacks; they hand the work to [scope] at once. */
    val closeHandler: Handler by lazy { Handler(HandlerThread("files-provider-close").also { it.start() }.looper) }

    fun shutdown() { scope.cancel() }
}
