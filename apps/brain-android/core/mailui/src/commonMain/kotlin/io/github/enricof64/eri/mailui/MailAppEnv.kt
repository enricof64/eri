// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import io.github.enricof64.eri.mail.MailCache
import io.github.enricof64.eri.shared.BrainRepository
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.emptyFlow

/** What the platform side gives the shared screens (the same shape as ERI Finance's `FinanceAppEnv`). */
class MailAppEnv(
    /** The profiles (server address + token) and the HTTP client: the same login machinery as the other ERI apps. */
    val repository: BrainRepository,
    /** The encrypted offline copy of one profile: SQLite sealed with a key from the platform's secure store (the host opens it). Memory is a valid answer. */
    val cacheFor: (profileId: String) -> MailCache,
    val nowMs: () -> Long,
    /** Minutes east of UTC at this moment, for the times in the lists. */
    val utcOffsetMinutes: () -> Int = { 0 },
    /** The app lock: the gate draws nothing but the lock screen while it is locked. */
    val appLock: AppLockController = AppLockController.off(),
    /** A profile was signed out: the host deletes its saved mail (the file, the key). */
    val onSignedOut: (profileId: String) -> Unit = {},
    /** Android's back button while [enabled]; iOS has none (the screens draw their own Back). */
    val backHandler: @Composable (enabled: Boolean, onBack: () -> Unit) -> Unit = { _, _ -> },
    /** Each element means «look at the server now» (the app came to the foreground, the network came back): the outbox goes out and the list refreshes. */
    val refreshSignal: Flow<Unit> = emptyFlow(),
    /** DEBUG SEAM: runs before the UI (seeds a profile from the launch arguments); never in release builds. */
    val devPrepare: suspend () -> Unit = {},
    /** Start in the demo (a launch argument for screenshots and the store review); the person can leave it. */
    val startInDemo: Boolean = false,
    /** Alerts for new mail and the periodic check (Android only): drawn in Settings when not null. */
    val alerts: MailAlerts? = null,
    /** Signing out: runs first, while the token is still there (the host drops its push registration on the server). */
    val beforeSignOut: suspend (profileId: String) -> Unit = {},
    /** ERI Brain's package on this phone, to offer "Use the ERI Brain profile" (the same-key share, Android only); null = no such button. */
    val sharingPackage: String? = null,
    /** «Allow screenshots» (a local setting): null = the host has none and the row is not drawn (iOS). */
    val screenshots: io.github.enricof64.eri.ui.privacy.ScreenshotPolicy? = null,
    /** Draws the server's already sanitised HTML of a message with NO network and NO script (Android: a locked WebView); null = the screens show the plain text only. */
    val htmlView: (@Composable (html: String, modifier: Modifier) -> Unit)? = null,
    /** Opens or shares a downloaded attachment through the system (Android); null = the attachment rows only list the files. */
    val files: MailFiles? = null,
    /** The phone's own address book for recipient suggestions (Android); null = the screens suggest from the server's contacts only. */
    val phoneContacts: PhoneContacts? = null,
    /** The system's file chooser for attachments (Android); null = the composer has no «Attach a file» button. */
    val filePicker: MailFilePicker? = null,
    /** The phone's language as a tag («it», «en-GB»): the target of «Translate» and the reference for «looks written in...». Blank = no translate bar. */
    val phoneLanguage: () -> String = { "" },
)

/** Opens the system's file chooser; [onPicked] gets what the person chose (nothing when they backed out). The bytes are read only when a file goes up. */
interface MailFilePicker {
    fun pick(onPicked: (List<io.github.enricof64.eri.mail.OutgoingFile>) -> Unit)
}

/** The phone's contacts, read only to suggest a recipient while typing: nothing is uploaded, stored or changed. */
interface PhoneContacts {
    /** Reading contacts is allowed right now. */
    fun granted(): Boolean
    /** Asks the system for the permission; [onResult] gets the answer. */
    fun request(onResult: (Boolean) -> Unit)
    /** Contacts whose name or address contains [q], with at least one e-mail address. */
    suspend fun search(q: String): List<io.github.enricof64.eri.mail.ContactSuggestion>
}

/** What the platform does with the bytes of an attachment the server already scanned. Both return false when no app can take the file. */
interface MailFiles {
    fun open(name: String, mime: String, bytes: ByteArray): Boolean
    fun share(name: String, mime: String, bytes: ByteArray): Boolean
}
