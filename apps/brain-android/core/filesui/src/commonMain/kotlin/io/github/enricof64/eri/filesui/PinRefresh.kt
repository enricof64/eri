// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import io.github.enricof64.eri.files.Entry
import io.github.enricof64.eri.files.FilesBackend
import io.github.enricof64.eri.files.PinSweep
import io.github.enricof64.eri.files.PinStore
import kotlinx.coroutines.CancellationException

/**
 * Keeps the pinned files of a folder usable offline: a pin whose file changed on the server, or whose download failed or was lost,
 * gets a fresh local copy, and only then the pin records the new revision (a failure leaves the pin as it was, so the next listing tries
 * again). Returns how many pins now hold the current revision. Never throws except on cancellation.
 */
internal suspend fun refreshPinnedCopies(pins: PinStore, local: LocalFileHost, backend: FilesBackend, space: String, listed: List<Entry>, nowMs: () -> Long): Int {
    if (local === NoLocalFiles) return 0
    var ok = 0
    for ((pin, e) in PinSweep.due(pins.all(), space, listed)) {
        try {
            local.fetch(backend, space, e.item) {}
            if (pin.etag != e.item.etag || pin.path != e.path || pin.size != e.item.size) pins.put(pin.copy(path = e.path, etag = e.item.etag, size = e.item.size))
            ok++
        } catch (c: CancellationException) {
            throw c
        } catch (_: Exception) {
            // offline or the disk is full: the pin stays as it is and is tried again with the next listing
        }
    }
    return ok
}
