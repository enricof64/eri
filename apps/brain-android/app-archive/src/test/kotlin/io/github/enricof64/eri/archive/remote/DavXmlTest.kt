// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.remote

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertNull
import kotlin.test.assertTrue

class DavXmlTest {
    private val base = "https://files.example.org/dav/alice"

    private fun body(vararg responses: String) =
        ("""<?xml version="1.0"?><d:multistatus xmlns:d="DAV:">""" + responses.joinToString("") + "</d:multistatus>").toByteArray()

    private fun resp(href: String, folder: Boolean = false, size: Long = 0, date: String = "Wed, 30 Dec 2026 10:00:00 GMT", status: String = "HTTP/1.1 200 OK") =
        """<d:response><d:href>$href</d:href><d:propstat><d:prop><d:resourcetype>${if (folder) "<d:collection/>" else ""}</d:resourcetype><d:getcontentlength>$size</d:getcontentlength><d:getlastmodified>$date</d:getlastmodified></d:prop><d:status>$status</d:status></d:propstat></d:response>"""

    @Test fun encodingKeepsSlashesAndEncodesEverythingElse() {
        assertEquals("Plans/2027%20draft%20%231.txt", DavUrl.encodePath("Plans/2027 draft #1.txt"))
        assertEquals("caf%C3%A9", DavUrl.encodePath("café"))
        assertEquals("https://files.example.org/dav/alice/a%20b/", DavUrl.join("$base/", "a b", folder = true))
        assertEquals("$base/", DavUrl.join(base, "", folder = true))
    }

    @Test fun hrefBecomesAPathRelativeToTheBase() {
        assertEquals("Plans/a b.txt", DavUrl.relativeFromHref(base, "/dav/alice/Plans/a%20b.txt"))
        assertEquals("Plans", DavUrl.relativeFromHref(base, "https://files.example.org/dav/alice/Plans/"))
        assertEquals("", DavUrl.relativeFromHref(base, "/dav/alice/"))
        assertEquals("a+b", DavUrl.relativeFromHref(base, "/dav/alice/a+b"))
    }

    @Test fun anAddressOutsideThePlaceIsDropped() {
        assertNull(DavUrl.relativeFromHref(base, "/dav/bob/x"))
        assertNull(DavUrl.relativeFromHref(base, "https://other.example.org/dav/alice/x"))
        assertNull(DavUrl.relativeFromHref(base, "/dav/alice/../bob/x"))
        assertNull(DavUrl.relativeFromHref(base, "/dav/alice/%2e%2e/bob"))
        assertNull(DavUrl.relativeFromHref(base, "/dav/aliceX/x"))
    }

    @Test fun parsesFilesAndFoldersAndLeavesTheFolderItselfOut() {
        val xml = body(resp("/dav/alice/Plans/", folder = true), resp("/dav/alice/Plans/b.txt", size = 12), resp("/dav/alice/Plans/Sub/", folder = true))
        val l = DavXml.parse(xml, base, "Plans")
        assertEquals(listOf("b.txt", "Sub"), l.map { it.name })
        assertEquals(12, l.first().size)
        assertTrue(l.last().isFolder)
        assertEquals("Plans/b.txt", l.first().path)
        assertTrue(l.first().modified > 0)
    }

    @Test fun anyNamespacePrefixWorks() {
        val xml = """<?xml version="1.0"?><D:multistatus xmlns:D="DAV:"><D:response><D:href>/dav/alice/x.txt</D:href><D:propstat><D:prop><D:getcontentlength>5</D:getcontentlength></D:prop><D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response></D:multistatus>""".toByteArray()
        assertEquals(5, DavXml.parse(xml, base, "").single().size)
    }

    @Test fun aPropertyTheServerRefusedIsNotRead() {
        val xml = body(resp("/dav/alice/x.txt", size = 99, status = "HTTP/1.1 404 Not Found"))
        assertTrue(DavXml.parse(xml, base, "").isEmpty())
    }

    @Test fun deeperOrOutsideEntriesAreNotChildren() {
        val xml = body(resp("/dav/alice/", folder = true), resp("/dav/alice/a/b/deep.txt"), resp("/dav/bob/x.txt"), resp("/dav/alice/ok.txt"))
        assertEquals(listOf("ok.txt"), DavXml.parse(xml, base, "").map { it.name })
    }

    @Test fun aDocumentTypeIsRefusedBeforeParsing() {
        val evil = """<?xml version="1.0"?><!DOCTYPE m [<!ENTITY a "x">]><d:multistatus xmlns:d="DAV:"/>""".toByteArray()
        assertEquals(RemoteFailure.Kind.BAD_ANSWER, assertFailsWith<RemoteFailure> { DavXml.parse(evil, base, "") }.kind)
    }

    @Test fun notXmlOrNotAMultistatusIsABadAnswer() {
        assertEquals(RemoteFailure.Kind.BAD_ANSWER, assertFailsWith<RemoteFailure> { DavXml.parse("<html/>".toByteArray(), base, "") }.kind)
        assertEquals(RemoteFailure.Kind.BAD_ANSWER, assertFailsWith<RemoteFailure> { DavXml.parse("nope".toByteArray(), base, "") }.kind)
    }
}
