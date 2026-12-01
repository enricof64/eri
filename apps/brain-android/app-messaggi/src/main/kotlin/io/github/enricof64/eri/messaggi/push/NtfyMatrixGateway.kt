// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.push

import java.net.URI

/**
 * Derives the Matrix push-gateway `notify` URL from the UnifiedPush endpoint the distributor
 * handed this instance — rather than a build-time setting (no personal hostname baked into this
 * source, and nothing to configure: this "just works" with whatever ntfy-compatible instance the
 * distributor on the phone happens to use).
 *
 * ntfy serves its own Matrix push-gateway endpoint (`/_matrix/push/v1/notify`) on the SAME host
 * as the UnifiedPush endpoints it hands out — that is exactly what makes ntfy usable as a Matrix
 * pusher's gateway in the first place (SPEC: this is a property of ntfy specifically, not of
 * UnifiedPush in general — a distributor whose gateway lives elsewhere, e.g. a dedicated Matrix
 * Sygnal instance, would need a different derivation; not needed here since ntfy is the only
 * distributor this phone uses).
 */
object NtfyMatrixGateway {
    private const val NOTIFY_PATH = "/_matrix/push/v1/notify"

    /** `null` for an endpoint this isn't (http/https with an authority) — the caller then skips
     * registering a pusher for it rather than guessing. */
    fun from(endpoint: String): String? {
        val uri = runCatching { URI(endpoint) }.getOrNull() ?: return null
        val scheme = uri.scheme?.lowercase() ?: return null
        if (scheme != "http" && scheme != "https") return null
        val authority = uri.rawAuthority?.takeIf { it.isNotBlank() } ?: return null
        return "$scheme://$authority$NOTIFY_PATH"
    }
}
