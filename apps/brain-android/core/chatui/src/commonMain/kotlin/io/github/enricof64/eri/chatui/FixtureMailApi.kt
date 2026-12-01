// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui

import io.github.enricof64.eri.shared.mail.MailCardApi
import io.github.enricof64.eri.shared.mail.MailCardView
import io.github.enricof64.eri.shared.mail.MailCheckBody
import io.github.enricof64.eri.shared.mail.MailFromOption
import io.github.enricof64.eri.shared.mail.MailRewriteBody
import io.github.enricof64.eri.shared.mail.MailRewriteResult
import io.github.enricof64.eri.shared.mail.MailSendBody
import io.github.enricof64.eri.shared.mail.MailUndoBody
import io.github.enricof64.eri.shared.mail.MailWarning

/**
 * The email card's calls against nothing but memory (development and tests): invented people, no server, nothing is ever
 * sent. [start] is the state the card is first seen in: `draft`, `sending` (a window that does not run out, for a steady
 * screenshot) or `sent`.
 */
class FixtureMailApi(private val start: String = "draft") : MailCardApi {
    private var state = start
    private var to = listOf("anna@example.org")
    private var subject = "Dinner on Saturday?"
    private var body = "Hi Anna,\n\nis Saturday at 8 still good for dinner? Let me know and I will book the table.\n\nSee you,\nErin"

    private fun view(): MailCardView = MailCardView(
        id = "mc_" + "a".repeat(32), state = state, account = "personal", to = to, subject = subject, body = body, attempt = if (state == "draft") 0 else 1,
        result = if (state == "sent") "Sent from erin@example.org." else "",
        undoLeftS = if (state == "sending") 600.0 else 0.0,
        fromOptions = listOf(MailFromOption("personal", "erin@example.org", true), MailFromOption("work", "erin@work.example.net")),
        warnings = to.filter { it.endsWith("@elsewhere.example") }.map { MailWarning(it, new = true, external = true) } +
            (if (start == "draft") listOf(MailWarning("anna@example.org", new = true)) else emptyList()),
    )

    override suspend fun get(id: String): MailCardView = view()

    override suspend fun send(id: String, body: MailSendBody): MailCardView {
        if (body.mode == "draft") return view().copy(result = "Saved to Drafts.")
        to = body.fields.to; subject = body.fields.subject; this.body = body.fields.body
        state = "sending"
        return view()
    }

    override suspend fun undo(id: String, body: MailUndoBody): MailCardView { state = "undone"; return view() }

    override suspend fun rewrite(id: String, body: MailRewriteBody) = MailRewriteResult("", "Hi Anna,\n\nstill on for Saturday at 8?\n\nErin")

    override suspend fun check(id: String, body: MailCheckBody): List<MailWarning> =
        (body.to + body.cc).filter { it.endsWith("@elsewhere.example") }.map { MailWarning(it, new = true, external = true) }
}
