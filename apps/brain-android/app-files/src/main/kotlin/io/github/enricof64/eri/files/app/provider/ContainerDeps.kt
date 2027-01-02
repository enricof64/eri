// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files.app.provider

import android.content.Context
import io.github.enricof64.eri.files.IncomingFile
import io.github.enricof64.eri.files.UploadStore
import io.github.enricof64.eri.files.app.UploadWork
import io.github.enricof64.eri.files.app.filesContainer
import io.github.enricof64.eri.filesui.FilesEnv
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.map
import java.io.File

/** The app's own sessions, queue and local files, handed to the provider. Built on the first provider call, when `Application.onCreate` has run. */
internal class ContainerDeps(private val context: Context) : ProviderDeps {
    private val container get() = context.applicationContext.filesContainer

    override val authority: String = context.packageName + ".files.documents"
    override val stagingDir: File get() = File(context.filesDir, "eri-files-provider-staging")
    override val nowMs: () -> Long = { System.currentTimeMillis() }

    override fun profiles(): List<ProviderProfile> =
        container.profiles.state.value.profiles.map { ProviderProfile(it.id, it.displayName?.takeIf(String::isNotBlank) ?: it.name) }

    override fun env(profileId: String): FilesEnv? = container.providerEnv(profileId)

    override fun uploadStore(profileId: String): UploadStore? = if (profiles().any { it.id == profileId }) container.uploadStoreFor(profileId) else null

    override fun queueFile(name: String, staged: File): IncomingFile? = try {
        container.incoming.stage(name) { out -> if (!staged.renameTo(out)) staged.copyTo(out, overwrite = true) }
    } catch (e: java.io.IOException) { null }

    override fun kick(profileId: String) = UploadWork.kick(context, profileId)

    override val changes: Flow<List<String>> = container.profiles.state.map { s -> s.profiles.map { "${it.id}|${it.name}|${it.serverUrl}|${it.filesUrl}" } }
}
