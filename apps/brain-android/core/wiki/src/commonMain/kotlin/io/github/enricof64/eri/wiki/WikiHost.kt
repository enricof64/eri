// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.wiki

import io.github.enricof64.eri.shared.profile.KeyValueStorage

/**
 * What the module needs from the app that hosts it (SPEC §806.2): four narrow ports, and nothing else. The module imports no
 * Note, Work or Chat screen; ERI Note implements this for its «Wiki» section, ERI Work for a project's Wiki row, and a
 * dedicated shell could do it later.
 */
interface WikiHost {
    val identity: WikiIdentity
    val navigation: WikiNavigation
    val assistant: WikiAssistant
    val storage: WikiStorage

    /** Camera/gallery for a page's pictures; a host that has none says so and the editor hides the button. */
    val media: WikiMedia get() = NoWikiMedia
}

/** Identity and scope: who is asking, which client talks for them, and which project (if any) the section is narrowed to. */
interface WikiIdentity {
    /** The profile (server + token) this wiki belongs to; the offline cache is kept per profile. */
    val profileId: String

    /** `pr_…` when the host shows ONE project's wiki (ERI Work), null for the person's whole wiki (ERI Note). */
    val projectId: String? get() = null

    /** A client for [profileId] with its CURRENT token; throws `BrainApiException(no_profile/no_token)` when it is gone. */
    suspend fun api(): WikiApi
}

/** Navigation host: «back» and «open this link elsewhere». The host owns the toolbar slot and the system back gesture. */
interface WikiNavigation {
    /** Leave the wiki section (the host's own screen is shown again). */
    fun close()

    /** A link the wiki does not own (`https://…`, `brain://…`). Return false when the host cannot open it. */
    fun openExternal(url: String): Boolean = false

    /** The system back gesture while the wiki has somewhere to go back to (Android); iOS has the toolbar button only. */
    @androidx.compose.runtime.Composable
    fun BackHandler(enabled: Boolean, onBack: () -> Unit) {}
}

/** The assistant port: «ask ERI about this page». Null-returning hosts hide the action. */
interface WikiAssistant {
    /** Hands the person to ERI with [page] as the subject; false = no assistant here (the action is hidden). */
    fun askAboutPage(page: WikiPage): Boolean = false

    /** True when [askAboutPage] does something, so the screen can show or hide the action. */
    val available: Boolean get() = false
}

/** Storage root: where the app keeps the small offline cache (already scoped to the person's phone, never synced). */
interface WikiStorage {
    val cache: KeyValueStorage
}

/** A picture chosen on the phone, already scaled by the host (a 48 MP photo is never sent whole). */
class WikiPicked(val bytes: ByteArray, val mime: String, val name: String = "")

/** The media port: the system photo picker (gallery, and the camera where the picker offers it). Implemented by the app that hosts the wiki. */
interface WikiMedia {
    /** True when [pickImage] does something. */
    val canPickImage: Boolean get() = false

    /** Opens the picker; [onResult] gets the picture, or null when the person cancelled or it cannot be read. */
    fun pickImage(onResult: (WikiPicked?) -> Unit) { onResult(null) }
}

internal object NoWikiMedia : WikiMedia

/** A host that offers nothing optional: back closes, no assistant. */
class MinimalWikiHost(
    override val identity: WikiIdentity,
    override val storage: WikiStorage,
    private val onClose: () -> Unit,
) : WikiHost {
    override val navigation: WikiNavigation = object : WikiNavigation { override fun close() = onClose() }
    override val assistant: WikiAssistant = object : WikiAssistant {}
}
