// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.remote

import org.w3c.dom.Element
import org.w3c.dom.Node
import java.io.ByteArrayInputStream
import java.net.URLDecoder
import java.text.SimpleDateFormat
import java.util.Locale
import javax.xml.parsers.DocumentBuilderFactory

/** One line of a WebDAV listing, already relative to the place's root. [name] is the last segment, decoded. */
data class DavEntry(val name: String, val path: String, val isFolder: Boolean, val size: Long, val modified: Long)

/**
 * The words of WebDAV that the app needs: addresses of resources (percent-encoding per segment, never a raw `..`), and the `207`
 * answer of a `PROPFIND`. The server is not trusted: a document with a DOCTYPE or an entity is refused before it is parsed (no
 * external entities, no expansion bombs), and a link that points outside the place is dropped.
 */
object DavUrl {
    private const val UNRESERVED = "-._~"

    /** Each segment percent-encoded as UTF-8; the `/` between segments stays. */
    fun encodePath(rel: String): String = rel.split('/').joinToString("/") { seg ->
        buildString {
            for (b in seg.toByteArray(Charsets.UTF_8)) {
                val c = (b.toInt() and 0xFF).toChar()
                if (c.isLetterOrDigit() && c.code < 128 || c in UNRESERVED) append(c) else append('%').append("%02X".format(b.toInt() and 0xFF))
            }
        }
    }

    /** The address of [rel] under [base] (no trailing slash on [base]). A folder gets a trailing slash when [folder]. */
    fun join(base: String, rel: String, folder: Boolean = false): String {
        val b = base.trimEnd('/')
        if (rel.isEmpty()) return if (folder) "$b/" else b
        return b + "/" + encodePath(rel) + if (folder) "/" else ""
    }

    private fun decode(s: String): String = URLDecoder.decode(s.replace("+", "%2B"), "UTF-8")

    /**
     * The path of [href] relative to [baseUrl]'s own path, decoded, without a trailing slash; null when [href] is not under the base
     * (another host, or a path outside it). [href] may be a full address or an absolute path.
     */
    fun relativeFromHref(baseUrl: String, href: String): String? {
        val basePath = pathOf(baseUrl).trimEnd('/')
        val hrefHost = if (href.contains("://")) href.substringAfter("://").substringBefore('/') else null
        val baseHost = baseUrl.substringAfter("://").substringBefore('/')
        if (hrefHost != null && !hrefHost.equals(baseHost, ignoreCase = true)) return null
        val p = runCatching { decode(pathOf(href)) }.getOrNull()?.trimEnd('/') ?: return null
        val b = runCatching { decode(basePath) }.getOrNull() ?: return null
        if (p != b && !p.startsWith("$b/")) return null
        val rel = p.removePrefix(b).trimStart('/')
        // a decoded `..` or an empty part could climb out of the place: refuse it here, whatever the server wrote
        if (rel.isNotEmpty() && !isPlainRel(rel)) return null
        return rel
    }

    private fun pathOf(u: String): String {
        val noScheme = if (u.contains("://")) "/" + u.substringAfter("://").substringAfter('/', "") else u
        return noScheme.substringBefore('?').substringBefore('#')
    }

    private fun isPlainRel(rel: String) = rel.split('/').none { it.isEmpty() || it == "." || it == ".." || '\\' in it || '\u0000' in it }
}

object DavXml {
    /** The body of the `PROPFIND` the app sends: the three properties it shows. */
    const val PROPFIND_BODY = """<?xml version="1.0" encoding="utf-8"?><d:propfind xmlns:d="DAV:"><d:prop><d:resourcetype/><d:getcontentlength/><d:getlastmodified/></d:prop></d:propfind>"""

    private const val MAX_BYTES = 16 * 1024 * 1024

    /**
     * The children of the folder at [folderRel] from a `207` body, [baseUrl] being the root of the place. The folder itself is left out.
     * Throws [RemoteFailure] (BAD_ANSWER) when the body is not what it should be.
     */
    fun parse(xml: ByteArray, baseUrl: String, folderRel: String): List<DavEntry> {
        if (xml.size > MAX_BYTES) throw RemoteFailure(RemoteFailure.Kind.BAD_ANSWER)
        val head = String(xml, 0, minOf(xml.size, MAX_BYTES), Charsets.ISO_8859_1)
        // a document type declaration is how an entity is defined: no honest server sends one
        if (head.contains("<!DOCTYPE", ignoreCase = true) || head.contains("<!ENTITY", ignoreCase = true)) throw RemoteFailure(RemoteFailure.Kind.BAD_ANSWER)
        val doc = try {
            DocumentBuilderFactory.newInstance().apply {
                isNamespaceAware = true
                isExpandEntityReferences = false
                // not every parser knows these (Android's does not): the check above is what protects, these are belt and braces
                listOf("http://apache.org/xml/features/disallow-doctype-decl" to true, "http://xml.org/sax/features/external-general-entities" to false, "http://xml.org/sax/features/external-parameter-entities" to false)
                    .forEach { (k, v) -> runCatching { setFeature(k, v) } }
            }.newDocumentBuilder().parse(ByteArrayInputStream(xml))
        } catch (e: Exception) {
            throw RemoteFailure(RemoteFailure.Kind.BAD_ANSWER, e)
        }
        val out = ArrayList<DavEntry>()
        val responses = doc.documentElement.childElements().filter { it.localName == "response" }
        if (doc.documentElement.localName != "multistatus") throw RemoteFailure(RemoteFailure.Kind.BAD_ANSWER)
        for (r in responses) {
            val href = r.childElements().firstOrNull { it.localName == "href" }?.textContent?.trim() ?: continue
            val rel = DavUrl.relativeFromHref(baseUrl, href) ?: continue
            if (rel == folderRel.trim('/')) continue
            // a child is exactly one level below the folder asked for
            if (rel.substringBeforeLast('/', "") != folderRel.trim('/')) continue
            val prop = r.childElements().filter { it.localName == "propstat" }
                .firstOrNull { ps -> ps.childElements().firstOrNull { it.localName == "status" }?.textContent.orEmpty().contains(" 200") }
                ?.childElements()?.firstOrNull { it.localName == "prop" } ?: continue
            val isFolder = prop.childElements().firstOrNull { it.localName == "resourcetype" }?.childElements()?.any { it.localName == "collection" } == true
            val size = prop.childElements().firstOrNull { it.localName == "getcontentlength" }?.textContent?.trim()?.toLongOrNull() ?: 0L
            val modified = prop.childElements().firstOrNull { it.localName == "getlastmodified" }?.textContent?.trim()?.let(::date) ?: 0L
            out += DavEntry(rel.substringAfterLast('/'), rel, isFolder, if (isFolder) 0 else size, modified)
        }
        return out
    }

    private fun date(s: String): Long = runCatching { SimpleDateFormat("EEE, dd MMM yyyy HH:mm:ss zzz", Locale.US).parse(s)?.time }.getOrNull() ?: 0L

    private fun Element.childElements(): List<Element> {
        val l = ArrayList<Element>()
        var n: Node? = firstChild
        while (n != null) { if (n.nodeType == Node.ELEMENT_NODE) l += n as Element; n = n.nextSibling }
        return l
    }
}
