// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.smb

import io.github.enricof64.eri.archive.app.BrowseProblem
import io.github.enricof64.eri.archive.app.BrowseRules
import io.github.enricof64.eri.archive.app.Listing
import io.github.enricof64.eri.archive.remote.RemoteFailure
import io.github.enricof64.eri.archive.remote.RemoteSource
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.InputStream
import java.io.OutputStream

/**
 * A share of a file server as a [RemoteSource] (spec 1000.6, slice A5): the screens of every file server are the ones of WebDAV, and
 * only the protocol differs. The library sits behind [SmbShareRw] (the smbj adapter lands with its own supply-chain PR, ADR 0017); this
 * class holds what does not depend on it: plain paths only, the blocking calls off the main thread, and the library's failures turned
 * into the app's few kinds. Nothing is replaced and nothing is logged beyond a kind.
 */
class SmbRemote(private val share: SmbShareRw) : RemoteSource {
    private val reader = SmbSource(share)

    override suspend fun list(path: String): Listing = withContext(Dispatchers.IO) { reader.list(path) }

    override suspend fun download(path: String, size: Long, out: OutputStream, onProgress: (Float) -> Unit) = guarded(path) {
        onProgress(0f)
        var written = 0L
        share.read(path, out) { n -> written = n; if (size > 0) onProgress((n.toDouble() / size).toFloat().coerceIn(0f, 1f)) }
        out.flush()
        // a short read is an error, never a silent short copy
        if (size > 0 && written != size) throw RemoteFailure(RemoteFailure.Kind.BAD_ANSWER)
        onProgress(1f)
    }

    override suspend fun upload(path: String, size: Long, input: InputStream, onProgress: (Float) -> Unit) = guarded(path, nonEmpty = true) {
        share.write(path, input) { n -> if (size > 0) onProgress((n.toDouble() / size).toFloat().coerceIn(0f, 1f)) }
        onProgress(1f)
    }

    override suspend fun mkdir(path: String) = guarded(path, nonEmpty = true) { share.mkdir(path) }
    override suspend fun delete(path: String) = guarded(path, nonEmpty = true) { share.delete(path) }

    override suspend fun rename(from: String, to: String) {
        if (!BrowseRules.isPlain(to) || to.isEmpty()) throw RemoteFailure(RemoteFailure.Kind.OTHER)
        guarded(from, nonEmpty = true) { share.rename(from, to) }
    }

    private suspend fun guarded(path: String, nonEmpty: Boolean = false, block: () -> Unit) {
        // a path that climbs out of the share never reaches the library
        if (!BrowseRules.isPlain(path) || (nonEmpty && path.isEmpty())) throw RemoteFailure(RemoteFailure.Kind.OTHER)
        withContext(Dispatchers.IO) {
            try {
                block()
            } catch (f: SmbFailure) {
                throw RemoteFailure(kind(f.kind), f)
            }
        }
    }

    private fun kind(k: SmbFailure.Kind) = when (k) {
        SmbFailure.Kind.NOT_FOUND, SmbFailure.Kind.NOT_A_FOLDER -> RemoteFailure.Kind.NOT_FOUND
        SmbFailure.Kind.DENIED -> RemoteFailure.Kind.DENIED
        SmbFailure.Kind.AUTH -> RemoteFailure.Kind.AUTH
        SmbFailure.Kind.EXISTS -> RemoteFailure.Kind.EXISTS
        SmbFailure.Kind.NO_SPACE -> RemoteFailure.Kind.NO_SPACE
        SmbFailure.Kind.LOCKED -> RemoteFailure.Kind.LOCKED
        SmbFailure.Kind.UNREACHABLE -> RemoteFailure.Kind.UNREACHABLE
        SmbFailure.Kind.OTHER -> RemoteFailure.Kind.OTHER
    }

    /** What the Add a place screen shows when the library says no to a first listing of the root. */
    companion object {
        fun problemOf(p: BrowseProblem): RemoteFailure.Kind = when (p) {
            BrowseProblem.AUTH -> RemoteFailure.Kind.AUTH
            BrowseProblem.DENIED -> RemoteFailure.Kind.DENIED
            BrowseProblem.NOT_FOUND, BrowseProblem.NOT_A_FOLDER, BrowseProblem.OUTSIDE -> RemoteFailure.Kind.NOT_FOUND
            BrowseProblem.UNREACHABLE -> RemoteFailure.Kind.UNREACHABLE
        }
    }
}
