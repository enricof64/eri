// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.ui

import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.domain.fileDisplayName

/**
 * Feature request ("quando clicco sul nome dovrebbe darmi tipo tutti i media... un po' come il
 * caso oggi esattamente con WhatsApp"): the three per-chat sections WhatsApp's own "Media, link e
 * documenti" screen shows, computed from [ChatMessage]s this app already has in memory for the
 * room — never a new server-side query. Plain/pure (no Compose, no `android.*`), same
 * "Robolectric-free unit test" reasoning [fileKindFor]'s own doc already gives for living in this
 * `ui` package despite being pure: it is one classification step away from [FileBubble]'s real
 * icon logic, which DOES need Compose, so keeping both in the same file/package is what lets this
 * one reuse [fileKindFor] directly instead of a second, divergent copy.
 *
 * Scope, honestly: this only ever sees whatever [ChatMessage]s are ALREADY loaded/backfilled for
 * the room at the moment [ChatMediaGalleryDialog] opens — exactly the same list
 * [ConversationScreen] itself renders, via [io.github.enricof64.eri.messaggi.domain.RoomAccumulator.messagesFor].
 * A photo sent before the owner ever scrolled/backfilled that far back simply does not appear in any
 * of the three lists below. A real "search the whole room history on the server" version is a
 * bigger feature (a new sync/search call, pagination of its own) and is explicitly out of scope
 * for this round — not a bug, just this version's known limit (see the PR description).
 */

/** [ChatMessage.msgtype] `"m.image"`/`"m.video"` with a real [ChatMessage.mediaUrl] — the exact
 * same gate [ImageBubble]/[VideoBubble] already use before they even try to render a thumbnail
 * (an event with no `mxc://` url has nothing a grid cell could show either). Newest first, same
 * convention WhatsApp's own Media tab uses. */
fun sharedMediaMessages(messages: List<ChatMessage>): List<ChatMessage> =
    messages.filter { (it.msgtype == "m.image" || it.msgtype == "m.video") && it.mediaUrl != null }
        .sortedByDescending { it.timestampMillis }

/** The exact same PDF check [FileBubble] already uses for its own preview/icon ([fileKindFor]) —
 * never reinvented here, so a filename/mimetype combo that counts as a PDF bubble in the
 * conversation is the same combo that lands it in "Documenti" here. A non-PDF `m.file`
 * (Word/Excel/zip/generic) is deliberately excluded: the feature request asked for "documenti
 * PDF", not every attachment kind. */
fun sharedDocumentMessages(messages: List<ChatMessage>): List<ChatMessage> =
    messages.filter {
        it.msgtype == "m.file" && it.mediaUrl != null &&
            fileKindFor(it.mediaMimeType, it.fileDisplayName.orEmpty()) == FileKind.PDF
    }.sortedByDescending { it.timestampMillis }

/** One URL found inside an `m.text` body, with just enough context (the surrounding message,
 * who sent it, when) for the "Link" list to read like WhatsApp's own — a bare list of URLs with
 * no sender/date would be far less useful. [eventId] is NOT [ChatMessage.eventId] alone: a single
 * message can carry more than one URL, so the match's own start offset is appended to keep each
 * [SharedLink] a distinct, stable `LazyColumn` key. */
data class SharedLink(
    val url: String,
    val messageBody: String,
    val senderName: String,
    val timestampMillis: Long,
    val eventId: String,
)

/** A deliberately simple `http(s)://` regex (SPEC: "un regex semplice, non una libreria di
 * parsing URL pesante") — not `android.util.Patterns.WEB_URL`, which would pull `android.*` into
 * what is otherwise a plain-JVM-testable function, the same reasoning [fileKindFor]'s own doc
 * gives. */
private val URL_REGEX = Regex("https?://\\S+", RegexOption.IGNORE_CASE)

/** Stripped off the END of every match only (SPEC's "semplice" regex above has no way to tell a
 * URL apart from the sentence punctuation glued right after it — Italian prose routinely reads
 * "...vedi https://example.org/pagina." with the final period swallowed by `\S+`). Never stripped
 * from the middle/start: a real URL path can legitimately end in one of these characters, this
 * only trims what is almost certainly just prose punctuation at the tail. */
private const val TRAILING_PUNCTUATION = ".,;:!?)]}>'\""

/** Every URL mentioned across every `m.text` message currently loaded for the room, newest first
 * — see this file's own top-of-file doc for the "loaded messages only" scope limit. */
fun extractSharedLinks(messages: List<ChatMessage>): List<SharedLink> =
    messages.filter { it.msgtype == "m.text" }
        .flatMap { msg ->
            URL_REGEX.findAll(msg.body).map { match ->
                SharedLink(
                    url = match.value.trimEnd(*TRAILING_PUNCTUATION.toCharArray()),
                    messageBody = msg.body,
                    senderName = msg.senderName,
                    timestampMillis = msg.timestampMillis,
                    eventId = "${msg.eventId}-${match.range.first}",
                )
            }
        }
        .sortedByDescending { it.timestampMillis }
