// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.iosfiles

import io.github.enricof64.eri.files.FilesEndpoint
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.drop
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

// What the Swift host of the File Provider extension asks (apps/brain-ios/ERIFiles/FileProviderHost.swift, docs/dev/eri-files-ios-provider.md
// section 4): the login of the ACTIVE profile, so that the extension can reach the same Files server when the app is not running.
// The token leaves Kotlin only as this in-memory value; Swift stores it in the shared Keychain group, never in a file.

private val hookScope = CoroutineScope(SupervisorJob() + Dispatchers.Main)

/** The login as the JSON the Swift host reads (see [fileProviderLogin]). */
private suspend fun currentLoginJson(): String {
    val rt = FilesRuntime.shared
    val state = rt.profiles.state.value
    val answer: Map<String, String> = when {
        DevLaunchConfig.read() != null -> mapOf("state" to "unknown")
        state.profiles.isEmpty() -> mapOf("state" to "signed_out")
        else -> {
            val p = state.active
            val files = p?.let { FilesEndpoint.resolve(it) }
            val token = p?.let { runCatching { rt.profiles.token(it.id) }.getOrNull() }
            if (p == null || files == null || token.isNullOrBlank()) mapOf("state" to "unknown")
            else mapOf("state" to "signed_in", "brain_url" to p.serverUrl, "files_url" to files, "token" to token)
        }
    }
    return JsonObject(answer.mapValues { JsonPrimitive(it.value) }).toString()
}

/**
 * Calls [done] once, on the main thread, with one of:
 *  * `{"state":"signed_in","brain_url":"…","files_url":"…","token":"…"}`: the active profile (its files address resolved as the app does);
 *  * `{"state":"signed_out"}`: there is no profile at all (the host removes the ERI Files locations);
 *  * `{"state":"unknown"}`: a dev/demo launch, a profile without a usable files address or without a token: the host changes nothing.
 */
fun fileProviderLogin(done: (String) -> Unit) {
    hookScope.launch { done(currentLoginJson()) }
}

private var watching = false

/**
 * Calls [onChange] on the main thread with the same JSON as [fileProviderLogin] every time the profiles change (a sign-in, a sign-out,
 * another profile made active, a token replaced), so that the Files app locations follow at once. Not called for the state at the time of
 * the call (the host asks for that with [fileProviderLogin]). Only the first call registers.
 */
fun observeFileProviderLogin(onChange: (String) -> Unit) {
    if (watching) return
    watching = true
    hookScope.launch {
        FilesRuntime.shared.profiles.state.drop(1).collect { onChange(currentLoginJson()) }
    }
}
