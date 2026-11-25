package io.github.enricof64.eri.tasks.domain

import java.security.MessageDigest

/** The same 6-hex handle the server gives a task (sha1 of `list_id/id`) — what ERI calls «[a1b2c3]». */
fun taskRef(listId: String, remoteId: String): String {
    val d = MessageDigest.getInstance("SHA-1").digest("$listId/$remoteId".toByteArray())
    return d.joinToString("") { "%02x".format(it) }.take(6)
}
