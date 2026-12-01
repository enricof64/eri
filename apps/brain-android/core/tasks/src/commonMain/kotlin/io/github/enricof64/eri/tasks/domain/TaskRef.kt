// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.domain

import io.ktor.util.sha1

/** The same 6-hex handle the server gives a task (sha1 of `list_id/id`) — what ERI calls «[a1b2c3]». */
fun taskRef(listId: String, remoteId: String): String =
    sha1("$listId/$remoteId".encodeToByteArray()).joinToString("") { b -> (b.toInt() and 0xff).toString(16).padStart(2, '0') }.take(6)
