// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.conversation

import io.github.enricof64.eri.shared.history.HistoryAttachment
import kotlinx.coroutines.CancellationException

/**
 * SPEC §313: opens the stored copy of a sent attachment. [link] asks the server for the signed, absolute URL
 * (5 minutes), [open] hands it to the system (PDF, image, file viewer), [unavailable] runs on any failure
 * (404, offline, empty answer, no app to open it): never a crash. The URL lives only in this call: it is
 * never logged or kept. An attachment without a stored copy (`available` false) does nothing.
 */
suspend fun openStoredAttachment(
    a: HistoryAttachment,
    link: suspend (String) -> String,
    open: (String) -> Unit,
    unavailable: () -> Unit,
) {
    val id = a.id
    if (!a.available || id.isNullOrBlank()) return
    val url = try {
        link(id).takeIf { it.isNotBlank() }
    } catch (e: CancellationException) {
        throw e
    } catch (_: Exception) {
        null
    }
    if (url == null) { unavailable(); return }
    try { open(url) } catch (_: Exception) { unavailable() }
}
