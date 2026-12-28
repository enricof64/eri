// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.devices

import io.ktor.client.HttpClient
import io.ktor.client.request.setBody
import io.ktor.http.ContentType
import io.ktor.http.HttpMethod
import io.ktor.http.contentType

/** One IPP attribute: a name and its values (text, numbers as text, booleans as "true"/"false"); collections are dropped. */
class IppAttr(val name: String, val tag: Int, val values: List<String>)

class IppResponse(val statusCode: Int, val groups: List<Pair<Int, List<IppAttr>>>) {
    val ok: Boolean get() = statusCode < 0x0100
    fun attrs(group: Int): List<IppAttr> = groups.filter { it.first == group }.flatMap { it.second }
    fun printer(): List<IppAttr> = attrs(IppCodec.G_PRINTER)
    fun job(): List<IppAttr> = attrs(IppCodec.G_JOB)
    fun values(name: String): List<String> = groups.flatMap { it.second }.firstOrNull { it.name == name }?.values.orEmpty()
}

/** IPP binary encoding (RFC 8010) and the few operations ERI Files uses. */
object IppCodec {
    const val OP_PRINT_JOB = 0x0002
    const val OP_GET_JOB_ATTRIBUTES = 0x0009
    const val OP_GET_PRINTER_ATTRIBUTES = 0x000B

    const val G_OPERATION = 0x01
    const val G_JOB = 0x02
    const val G_END = 0x03
    const val G_PRINTER = 0x04

    private const val T_INTEGER = 0x21
    private const val T_BOOLEAN = 0x22
    private const val T_ENUM = 0x23
    private const val T_TEXT = 0x41
    private const val T_NAME = 0x42
    private const val T_KEYWORD = 0x44
    private const val T_URI = 0x45
    private const val T_CHARSET = 0x47
    private const val T_LANG = 0x48
    private const val T_MIME = 0x49
    private const val T_BEG_COLLECTION = 0x34
    private const val T_END_COLLECTION = 0x37

    /** Builds a request: [operation], then the operation group, then [job] attributes when given, then the end tag and [document]. */
    fun request(
        operation: Int,
        requestId: Int,
        printerUri: String,
        operationAttrs: List<Triple<Int, String, String>> = emptyList(),
        jobAttrs: List<Triple<Int, String, Any>> = emptyList(),
        document: ByteArray? = null,
    ): ByteArray {
        val o = ByteBuilder()
        o.u16(0x0200); o.u16(operation); o.u32(requestId)
        o.u8(G_OPERATION)
        o.attr(T_CHARSET, "attributes-charset", "utf-8")
        o.attr(T_LANG, "attributes-natural-language", "en")
        o.attr(T_URI, "printer-uri", printerUri)
        for ((t, n, v) in operationAttrs) o.attr(t, n, v)
        if (jobAttrs.isNotEmpty()) {
            o.u8(G_JOB)
            for ((t, n, v) in jobAttrs) when (v) {
                is Int -> o.intAttr(t, n, v)
                is Boolean -> o.boolAttr(n, v)
                else -> o.attr(t, n, v.toString())
            }
        }
        o.u8(G_END)
        if (document != null) o.bytes(document)
        return o.toByteArray()
    }

    fun keyword(name: String, v: String) = Triple(T_KEYWORD, name, v as Any)
    fun integer(name: String, v: Int) = Triple(T_INTEGER, name, v as Any)
    fun opName(name: String, v: String) = Triple(T_NAME, name, v)
    fun opMime(name: String, v: String) = Triple(T_MIME, name, v)
    fun opKeyword(name: String, v: String) = Triple(T_KEYWORD, name, v)
    fun opInt(name: String, v: Int) = Triple(T_INTEGER, name, v)

    fun parse(b: ByteArray): IppResponse {
        if (b.size < 9) throw DeviceError.Protocol("short IPP answer")
        var i = 2
        fun u16(): Int { if (i + 2 > b.size) throw DeviceError.Protocol("truncated IPP answer"); val v = ((b[i].toInt() and 255) shl 8) or (b[i + 1].toInt() and 255); i += 2; return v }
        val status = u16()
        i += 4 // request id
        val groups = mutableListOf<Pair<Int, MutableList<IppAttr>>>()
        var depth = 0
        var last: IppAttr? = null
        var lastList: MutableList<IppAttr>? = null
        val vals = HashMap<IppAttr, MutableList<String>>()
        var guard = 0
        while (i < b.size) {
            if (++guard > 20_000) throw DeviceError.Protocol("IPP answer too long")
            val tag = b[i].toInt() and 255
            i++
            if (tag == G_END) break
            if (tag < 0x10) { val l = mutableListOf<IppAttr>(); groups.add(tag to l); lastList = l; last = null; continue }
            val nameLen = u16()
            if (i + nameLen > b.size) throw DeviceError.Protocol("truncated IPP answer")
            val name = b.decodeToString(i, i + nameLen); i += nameLen
            val valLen = u16()
            if (i + valLen > b.size) throw DeviceError.Protocol("truncated IPP answer")
            val v = decodeValue(tag, b, i, valLen); i += valLen
            if (tag == T_BEG_COLLECTION) { depth++; continue }
            if (tag == T_END_COLLECTION) { if (depth > 0) depth--; continue }
            if (depth > 0) continue
            val list = lastList ?: throw DeviceError.Protocol("attribute before a group")
            if (nameLen == 0) { last?.let { vals[it]!!.add(v) } }
            else { val a = IppAttr(name, tag, emptyList()); list.add(a); last = a; vals[a] = mutableListOf(v) }
        }
        return IppResponse(status, groups.map { (g, l) -> g to l.map { IppAttr(it.name, it.tag, vals[it].orEmpty()) } })
    }

    private fun decodeValue(tag: Int, b: ByteArray, at: Int, len: Int): String = when (tag) {
        T_INTEGER, T_ENUM -> if (len == 4) (((b[at].toInt() and 255) shl 24) or ((b[at + 1].toInt() and 255) shl 16) or ((b[at + 2].toInt() and 255) shl 8) or (b[at + 3].toInt() and 255)).toString() else ""
        T_BOOLEAN -> if (len == 1 && b[at].toInt() != 0) "true" else "false"
        in 0x10..0x13 -> "" // out-of-band: unsupported, default, unknown, no-value
        T_BEG_COLLECTION, T_END_COLLECTION, 0x4A -> ""
        else -> if (tag in 0x40..0x4F || tag == 0x35) b.decodeToString(at, at + len) else "" // text-like; dates, ranges, resolutions are not read
    }

    private class ByteBuilder {
        private var a = ByteArray(256)
        private var n = 0
        private fun room(k: Int) { if (n + k > a.size) a = a.copyOf(maxOf(a.size * 2, n + k)) }
        fun u8(v: Int) { room(1); a[n++] = v.toByte() }
        fun u16(v: Int) { u8(v shr 8); u8(v) }
        fun u32(v: Int) { u16(v ushr 16); u16(v and 0xFFFF) }
        fun bytes(x: ByteArray) { room(x.size); x.copyInto(a, n); n += x.size }
        fun attr(tag: Int, name: String, value: String) {
            val nb = name.encodeToByteArray(); val vb = value.encodeToByteArray()
            u8(tag); u16(nb.size); bytes(nb); u16(vb.size); bytes(vb)
        }
        fun intAttr(tag: Int, name: String, value: Int) { val nb = name.encodeToByteArray(); u8(tag); u16(nb.size); bytes(nb); u16(4); u32(value) }
        fun boolAttr(name: String, value: Boolean) { val nb = name.encodeToByteArray(); u8(T_BOOLEAN); u16(nb.size); bytes(nb); u16(1); u8(if (value) 1 else 0) }
        fun toByteArray() = a.copyOf(n)
    }
}

class PrinterInfo(
    val name: String?,
    val state: String,
    val reasons: List<String>,
    val formats: List<String>,
    val sides: List<String>,
    val colorModes: List<String>,
) {
    val acceptsPdf: Boolean get() = "application/pdf" in formats
    val acceptsJpeg: Boolean get() = "image/jpeg" in formats
    val duplex: Boolean get() = sides.any { it.startsWith("two-sided") }
    /** The error the state and reasons stand for, or null. */
    fun problem(): DeviceError? {
        val r = reasons.joinToString(" ")
        return when {
            r.contains("media-jam") -> DeviceError.PaperJam()
            r.contains("media-empty") || r.contains("media-needed") -> DeviceError.OutOfPaper()
            r.contains("cover-open") || r.contains("door-open") -> DeviceError.CoverOpen()
            state == "stopped" -> DeviceError.Stopped()
            else -> null
        }
    }
}

class PrintOptions(val copies: Int = 1, val duplex: Boolean = false, val color: Boolean = true)

class PrintResult(val jobId: Int?, val state: String?)

/** IPP printing: status and capabilities of the printer, and direct printing of a PDF or JPEG it says it accepts. */
class IppClient(http: HttpClient, private val dev: NetDevice) {
    private val h = DeviceHttp(http, dev)
    private var rid = 1

    private suspend fun post(body: ByteArray, maxBytes: Int = 256 * 1024): IppResponse {
        val r = h.call(HttpMethod.Post, dev.root.trim('/'), maxBytes) { contentType(ContentType.parse("application/ipp")); setBody(body) }
        if (r.status != 200) throw DeviceError.Refused(r.status)
        return IppCodec.parse(r.bytes)
    }

    suspend fun info(): PrinterInfo {
        val wanted = listOf("printer-name", "printer-state", "printer-state-reasons", "document-format-supported", "sides-supported", "print-color-mode-supported")
        // `requested-attributes` is multi-valued: the further values carry an empty name (RFC 8010 3.1.5)
        val b = IppCodec.request(
            IppCodec.OP_GET_PRINTER_ATTRIBUTES, rid++, dev.ippUri,
            wanted.mapIndexed { n, w -> IppCodec.opKeyword(if (n == 0) "requested-attributes" else "", w) },
        )
        val r = post(b)
        if (!r.ok) throw mapStatus(r.statusCode)
        val state = when (r.values("printer-state").firstOrNull()) { "3" -> "idle"; "4" -> "processing"; "5" -> "stopped"; else -> "unknown" }
        return PrinterInfo(
            r.values("printer-name").firstOrNull(), state,
            r.values("printer-state-reasons").filter { it != "none" },
            r.values("document-format-supported"), r.values("sides-supported"), r.values("print-color-mode-supported"),
        )
    }

    /** Sends [document] ([format] is a MIME type the printer lists); returns the job id the printer gave. */
    suspend fun print(document: ByteArray, format: String, jobName: String, o: PrintOptions = PrintOptions()): PrintResult {
        val jobAttrs = buildList<Triple<Int, String, Any>> {
            add(IppCodec.integer("copies", o.copies.coerceIn(1, 99)))
            add(IppCodec.keyword("sides", if (o.duplex) "two-sided-long-edge" else "one-sided"))
            add(IppCodec.keyword("print-color-mode", if (o.color) "color" else "monochrome"))
        }
        val body = IppCodec.request(
            IppCodec.OP_PRINT_JOB, rid++, dev.ippUri,
            listOf(IppCodec.opName("requesting-user-name", "eri-files"), IppCodec.opName("job-name", jobName.take(100)), IppCodec.opMime("document-format", format)),
            jobAttrs, document,
        )
        val r = post(body)
        if (!r.ok) throw mapStatus(r.statusCode)
        return PrintResult(r.values("job-id").firstOrNull()?.toIntOrNull(), r.values("job-state").firstOrNull())
    }

    private fun mapStatus(code: Int): DeviceError = when (code) {
        0x0507 -> DeviceError.Busy() // server-error-busy
        0x0504, 0x0505 -> DeviceError.Stopped() // service-unavailable, device-error
        0x040A, 0x040B, 0x0415 -> DeviceError.NotSupported("this file type") // document-format not supported / attributes
        0x0401, 0x0402 -> DeviceError.NeedsPassword()
        else -> DeviceError.Refused(code)
    }
}
