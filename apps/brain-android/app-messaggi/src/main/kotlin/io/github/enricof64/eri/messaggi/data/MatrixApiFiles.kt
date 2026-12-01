// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data

import java.io.File

/** Streams an `mxc://` file straight to [dest] (what `MatrixApi.downloadMediaStreaming` does, into a file): the file
 * is created only once the server answered 2xx, and closed when the body ends or fails. */
suspend fun MatrixApi.downloadMediaToFile(homeserverUrl: String, token: String, mxcServer: String, mediaId: String, dest: File) {
    downloadMediaStreaming(homeserverUrl, token, mxcServer, mediaId) {
        val out = dest.outputStream()
        object : DownloadSink {
            override fun write(buffer: ByteArray, length: Int) = out.write(buffer, 0, length)

            override fun close() = out.close()
        }
    }
}
