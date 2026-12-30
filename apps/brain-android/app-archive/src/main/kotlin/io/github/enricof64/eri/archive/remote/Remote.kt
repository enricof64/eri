// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.remote

import io.github.enricof64.eri.archive.app.Listing
import java.io.InputStream
import java.io.OutputStream

/** Why a call to a file server failed, in kinds a screen turns into one sentence. Never carries a password or a server's own text. */
class RemoteFailure(val kind: Kind, cause: Throwable? = null) : Exception(kind.name, cause) {
    enum class Kind { AUTH, DENIED, NOT_FOUND, EXISTS, NO_SPACE, TOO_LARGE, LOCKED, MOVED, UNREACHABLE, BAD_ANSWER, OTHER }
}

/**
 * A place that lives on a server of the home network (WebDAV, SMB; spec 1000.6): one small contract, so the screen does not know which
 * protocol it speaks. Paths are relative to the place's root, `/` separators, no leading slash, "" is the root, and are plain names
 * (`BrowseRules.isPlain`). Every call is made off the main thread. A call never replaces what is there: a name that is taken is a
 * [RemoteFailure.Kind.EXISTS], and the caller chooses a number for the new one.
 */
interface RemoteSource {
    /** The children of [path]. Never throws: a failure is a `Listing.Failed`. */
    suspend fun list(path: String): Listing
    /** Reads [path] into [out]; [onProgress] is 0..1 when the size is known. Throws [RemoteFailure]. */
    suspend fun download(path: String, size: Long, out: OutputStream, onProgress: (Float) -> Unit)
    /** Creates [path] from [input] (exactly [size] bytes); an existing file is refused. Throws [RemoteFailure]. */
    suspend fun upload(path: String, size: Long, input: InputStream, onProgress: (Float) -> Unit)
    suspend fun mkdir(path: String)
    /** Removes [path] on the server. There is no trash behind it: the screen says so before. */
    suspend fun delete(path: String)
    /** Renames or moves [from] to [to]; an existing target is refused. */
    suspend fun rename(from: String, to: String)
}

/** What a saved place is. The password is NOT here: it lives in the Keystore, under the id. */
data class PlaceRecord(val id: String, val kind: Kind, val name: String, val address: String, val user: String, val share: String = "") {
    enum class Kind { WEBDAV, SMB }
}
