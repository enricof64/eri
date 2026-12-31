// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.nav

/**
 * The links ERI Files answers. On Android the link of an offered share is `brain://files/invitations[?id=N]`. On iOS the `brain` scheme
 * belongs to ERI Brain (two apps registering one scheme leaves the choice to the system), so ERI Files registers its own, `eri-files`:
 * `eri-files://invitations[?id=N]` is the same link under that scheme, and both forms are accepted wherever the link arrives from.
 */
object FilesLink {
    const val SCHEME = "eri-files"

    /** The `brain://files/...` form of [url]; anything else comes back as it is. */
    fun toBrainLink(url: String): String =
        if (url.startsWith("$SCHEME://", ignoreCase = true)) "brain://files/" + url.substring(SCHEME.length + 3) else url

    /** Whether [url] opens the invitations inbox (either scheme). */
    fun isInvitations(url: String?): Boolean = url != null && BrainRoute.parse(toBrainLink(url)) is BrainRoute.FilesInvitations

    /** The link of a notification about an offer: only a numeric id travels, never a name. */
    fun invitationsLink(id: Long?): String = if (id != null && id > 0) "brain://files/invitations?id=$id" else "brain://files/invitations"
}
