// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import io.github.enricof64.eri.shared.net.normalizeServerUrl
import io.github.enricof64.eri.shared.profile.Profile

/**
 * Where the phone reaches the ERI Files server. The profile's own `files_url` wins. Without it the address is derived from the
 * brain-assist one: a host that starts with `assist.` becomes `files.` (the same domain, the files listener behind its own
 * name); any other host is taken as it is, on the assumption of one reverse proxy that routes `/v1/files` (brain-assist is not
 * touched). The result has a scheme and no trailing slash. An address that cannot be read is null: the screen says "not
 * configured" instead of calling somewhere else.
 */
object FilesEndpoint {
    fun resolve(profile: Profile): String? = resolve(profile.serverUrl, profile.filesUrl)

    fun resolve(serverUrl: String, filesUrl: String? = null): String? {
        val own = filesUrl?.trim().orEmpty()
        if (own.isNotEmpty()) return runCatching { normalizeServerUrl(own) }.getOrNull()
        val base = runCatching { normalizeServerUrl(serverUrl) }.getOrNull() ?: return null
        val scheme = base.substringBefore("://") + "://"
        val rest = base.substringAfter("://")
        val host = rest.substringBefore('/')
        if (host.isEmpty()) return null
        if (!host.startsWith("assist.")) return base
        return scheme + "files." + host.removePrefix("assist.") + rest.removePrefix(host)
    }
}
