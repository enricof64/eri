// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.AssistTextSession
import io.github.enricof64.eri.shared.model.AssistRequest
import io.github.enricof64.eri.shared.net.BrainApi
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.share.FileKind
import io.github.enricof64.eri.shared.share.FileUpload
import io.github.enricof64.eri.shared.share.ShareChips
import io.github.enricof64.eri.shared.share.ShareInput
import io.github.enricof64.eri.shared.share.ShareLimits
import io.github.enricof64.eri.shared.share.ShareMessage
import io.github.enricof64.eri.shared.share.ShareParser
import io.github.enricof64.eri.shared.share.SharedItemInfo
import io.github.enricof64.eri.shared.share.humanSize
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.engine.mock.toByteArray
import io.ktor.http.HttpHeaders
import io.ktor.http.headersOf
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** «Condividi con ERI»: lettura dell'Intent di condivisione, limiti, scorciatoie, multipart. */
class ShareTest {

    private fun item(name: String?, mime: String?, size: Long?, uri: String = "content://x/$name") =
        SharedItemInfo(uri, name, mime, size)

    @Test fun textAndUrlShare() {
        val p = ShareParser.parse(
            ShareInput(ShareParser.ACTION_SEND, "text/plain", "Guarda qui https://example.com/a?b=1.", "Articolo", emptyList()),
        )
        assertEquals("https://example.com/a?b=1", p.url)
        assertTrue(p.files.isEmpty() && !p.isEmpty)
        assertEquals("Articolo", p.subject)
        val msg = ShareMessage.compose("Riassumilo", p)
        assertTrue(msg.startsWith("Riassumilo\n\nCondiviso da un'altra app: «Articolo» — Guarda qui"), msg)
    }

    @Test fun singlePdfShare() {
        val p = ShareParser.parse(
            ShareInput(ShareParser.ACTION_SEND, "application/pdf", null, null, listOf(item("Bolletta Acme.pdf", null, 230_000))),
        )
        val f = p.files.single()
        assertEquals("Bolletta Acme.pdf", f.name)
        assertEquals("application/pdf", f.mime)
        assertEquals(FileKind.PDF, f.kind)
        assertEquals("1 file · 225 KB", ShareMessage.summary(p))
        // solo file, nessuna frase: il testo resta vuoto (il server chiede che cosa farne)
        assertEquals("", ShareMessage.compose("  ", p))
    }

    @Test fun multipleWithCapsAndDuplicates() {
        val big = ShareLimits.MAX_FILE_BYTES + 1
        val items = listOf(
            item("a.jpg", "image/jpeg", 1_000),
            item("a.jpg", "image/jpeg", 1_000),                 // stesso uri: una volta sola
            item("enorme.mp4", "video/mp4", big),
            item("vuoto.txt", "text/plain", 0),
            item(null, "image/png", 10, uri = "content://x/senza-nome"),
            item("b.txt", null, 10), item("c.csv", null, 10), item("d.md", null, 10), item("e.txt", null, 10),
        )
        val p = ShareParser.parse(ShareInput(ShareParser.ACTION_SEND_MULTIPLE, "*/*", null, null, items))
        assertEquals(listOf("a.jpg", "condiviso-4.png", "b.txt", "c.csv", "d.md"), p.files.map { it.name })
        assertEquals(FileKind.IMAGE, p.files[1].kind)
        assertEquals("text/csv", p.files[3].mime)                 // dal nome, il tipo dell'Intent era */*
        val reasons = p.rejected.associate { it.name to it.reason }
        assertTrue(reasons.getValue("enorme.mp4").startsWith("troppo grande"))
        assertEquals("file vuoto", reasons["vuoto.txt"])
        assertTrue(reasons.getValue("e.txt").contains("al massimo 5"))
    }

    @Test fun totalCap() {
        val half = ShareLimits.MAX_TOTAL_BYTES / 2 + 1
        val p = ShareParser.parse(
            ShareInput(ShareParser.ACTION_SEND_MULTIPLE, "*/*", null, null,
                listOf(item("a.pdf", null, half), item("b.pdf", null, half))),
        )
        assertEquals(listOf("a.pdf"), p.files.map { it.name })
        assertTrue(p.rejected.single().reason.startsWith("supera il totale"))
    }

    @Test fun namesAreSanitised() {
        assertEquals("passwd", ShareParser.displayName(item("../../etc/passwd", null, 1), 1))
        assertEquals("a_b.txt", ShareParser.displayName(item("a\"b.txt", null, 1), 1))
        assertEquals("condiviso-3.pdf", ShareParser.displayName(item("  ", "application/pdf", 1), 3))
    }

    @Test fun otherActionsIgnored() {
        val p = ShareParser.parse(ShareInput("android.intent.action.VIEW", "text/plain", "x", null, emptyList()))
        assertTrue(p.isEmpty)
    }

    @Test fun chips() {
        val withFile = ShareParser.parse(
            ShareInput(ShareParser.ACTION_SEND, "application/pdf", null, null, listOf(item("a.pdf", null, 10))),
        )
        val textOnly = ShareParser.parse(ShareInput(ShareParser.ACTION_SEND, "text/plain", "ciao", null, emptyList()))
        assertTrue(ShareChips.forPayload(withFile).any { it.text.contains("Paperless") })
        assertTrue(ShareChips.forPayload(textOnly).none { it.needsFile })
        val pl = ShareChips.all.first { it.text.contains("Paperless") }
        val nc = ShareChips.all.first { it.text.contains("Nextcloud") }
        assertEquals("Aggiungilo a Paperless", ShareChips.apply("", pl))
        // una scorciatoia sostituisce l'altra, la frase dell'utente resta
        assertEquals("Mettilo in Nextcloud nella cartella ", ShareChips.apply("Aggiungilo a Paperless", nc))
        assertEquals("È la bolletta. Aggiungilo a Paperless", ShareChips.apply("È la bolletta.", pl))
    }

    @Test fun sizes() {
        assertEquals("900 B", humanSize(900))
        assertEquals("2 KB", humanSize(2048))
        assertEquals("1,5 MB", humanSize(1536L * 1024))
    }

    @Test fun multipartTurnCarriesFilesAndConfirmComesBack() = runTest {
        var body = ""
        val engine = MockEngine { req ->
            body = req.body.toByteArray().decodeToString()
            respond(
                """{"session_id":"s1","text":"Lo carico in Paperless?","confirm":{"id":"ab12","tool":"paperless_upload","text":"Carico in Paperless «a.pdf»?"}}""",
                headers = headersOf(HttpHeaders.ContentType, "application/json"),
            )
        }
        val api = BrainApi("https://assist.example", "sbmcp_x", brainHttpClient(engine))
        val session = AssistTextSession(api)
        val turn = session.send(
            "archivialo",
            files = listOf(FileUpload("Città \"x\".pdf", "application/pdf", "%PDF-1.4 dati".encodeToByteArray())),
        )
        fun part(name: String) = Regex("name=\"?$name\"?[;\r]").containsMatchIn(body)
        assertTrue(part("file") && "filename=\"Città _x_.pdf\"" in body, body)
        assertTrue("Content-Type: application/pdf" in body && "%PDF-1.4 dati" in body)
        assertTrue(part("json") && part("text"))
        assertEquals("ab12", turn.confirm?.id)
        assertEquals("paperless_upload", turn.confirm?.tool)
        assertEquals("s1", session.sessionId)
        // turno normale: nessuna conferma
        val engine2 = MockEngine { respond("""{"session_id":"s1","text":"ok"}""", headers = headersOf(HttpHeaders.ContentType, "application/json")) }
        val r = BrainApi("https://assist.example", "sbmcp_x", brainHttpClient(engine2)).assist(AssistRequest(text = "sì"))
        assertNull(r.confirm)
    }

    // SPEC §165: the share mark on both wires
    @Test fun shareMarkTravelsOnRestAndWebSocket() {
        val p = ShareParser.parse(ShareInput(ShareParser.ACTION_SEND, "image/png", null, null,
            listOf(item("Screenshot_1.png", "image/png", 10)), from = "ntfy"))
        val rest = io.github.enricof64.eri.shared.model.BrainJson.encodeToString(AssistRequest.serializer(),
            AssistRequest(text = "", context = io.github.enricof64.eri.shared.model.AssistContext(share = ShareMessage.mark(p))))
        assertTrue("\"share\":{\"from\":\"ntfy\"}" in rest, rest)
        val ws = io.github.enricof64.eri.shared.model.BrainJson.encodeToString(io.github.enricof64.eri.shared.model.ClientMessage.serializer(),
            io.github.enricof64.eri.shared.model.ClientMessage.Text(turnId = "t", text = "", share = ShareMessage.mark(p)))
        assertTrue("\"share\":{\"from\":\"ntfy\"}" in ws, ws)
        val plain = io.github.enricof64.eri.shared.model.BrainJson.encodeToString(io.github.enricof64.eri.shared.model.ClientMessage.serializer(),
            io.github.enricof64.eri.shared.model.ClientMessage.Text(turnId = "t", text = "ciao"))
        assertTrue("share" !in plain, "a normal turn carries no mark")
    }
}
