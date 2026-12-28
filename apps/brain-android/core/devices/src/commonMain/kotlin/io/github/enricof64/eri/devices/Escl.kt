// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.devices

import io.ktor.client.HttpClient
import io.ktor.client.request.header
import io.ktor.client.request.setBody
import io.ktor.http.ContentType
import io.ktor.http.HttpMethod
import io.ktor.http.contentType
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.withContext

enum class ScanSource { PLATEN, FEEDER }
enum class ScanColor(val wire: String) { COLOR("RGB24"), GRAY("Grayscale8"), BLACK_WHITE("BlackAndWhite1") }
enum class ScanPaper(val widthPx300: Int, val heightPx300: Int) { A4(2480, 3508), LETTER(2550, 3300), A5(1748, 2480), FULL(0, 0) }

/** What one input of the scanner can do. Sizes are in 1/300 inch (the unit eSCL uses). */
class SourceCaps(
    val colors: List<ScanColor>,
    val dpis: List<Int>,
    val formats: List<String>,
    val minWidth: Int, val maxWidth: Int, val minHeight: Int, val maxHeight: Int,
)

class ScannerCaps(
    val makeAndModel: String?,
    val uuid: String?,
    val platen: SourceCaps?,
    val feeder: SourceCaps?,
    /** Two-sided feeding is announced as its own input; null = this scanner does not offer it. */
    val feederDuplex: SourceCaps?,
) {
    val sources: List<ScanSource> get() = listOfNotNull(platen?.let { ScanSource.PLATEN }, feeder?.let { ScanSource.FEEDER })
    fun caps(s: ScanSource): SourceCaps? = if (s == ScanSource.PLATEN) platen else feeder
    val hasDuplex: Boolean get() = feederDuplex != null
}

class ScanSettings(
    val source: ScanSource = ScanSource.PLATEN,
    val color: ScanColor = ScanColor.COLOR,
    val dpi: Int = 300,
    val paper: ScanPaper = ScanPaper.A4,
    val duplex: Boolean = false,
)

class ScannerStatus(val state: String, val adfState: String?, val jobReasons: List<String>) {
    val idle: Boolean get() = state.equals("Idle", true)
}

/** One scanned page as the device gave it (a JPEG when we asked for one). */
class ScannedPage(val bytes: ByteArray, val mime: String)

object EsclXml {
    private val standardDpis = listOf(75, 100, 150, 200, 300, 400, 600, 1200)

    fun parseCapabilities(xml: String): ScannerCaps {
        val root = try { Xml.parse(xml) } catch (e: XmlException) { throw DeviceError.Protocol("capabilities: ${e.message}") }
        if (root.name != "ScannerCapabilities") throw DeviceError.Protocol("not a ScannerCapabilities answer")
        return ScannerCaps(
            makeAndModel = root.textAt("MakeAndModel"),
            uuid = root.textAt("UUID"),
            platen = root.at("Platen/PlatenInputCaps")?.let(::source),
            feeder = root.at("Adf/AdfSimplexInputCaps")?.let(::source),
            feederDuplex = root.at("Adf/AdfDuplexInputCaps")?.let(::source),
        )
    }

    private fun source(n: XmlNode): SourceCaps {
        val profiles = n.allAt("SettingProfiles/SettingProfile")
        val colors = profiles.flatMap { it.allAt("ColorModes/ColorMode") }.mapNotNull { c ->
            ScanColor.entries.firstOrNull { it.wire.equals(c.text.trim(), true) }
        }.distinct()
        val formats = profiles.flatMap { it.allAt("DocumentFormats/DocumentFormat") + it.allAt("DocumentFormats/DocumentFormatExt") }
            .map { it.text.trim() }.filter { it.isNotEmpty() }.distinct()
        val dpis = profiles.flatMap { resolutions(it) }.distinct().sorted()
        fun num(p: String, d: Int) = n.textAt(p)?.toIntOrNull() ?: d
        return SourceCaps(colors, dpis, formats, num("MinWidth", 0), num("MaxWidth", 2550), num("MinHeight", 0), num("MaxHeight", 3508))
    }

    private fun resolutions(p: XmlNode): List<Int> {
        val out = mutableListOf<Int>()
        for (d in p.allAt("SupportedResolutions/DiscreteResolutions/DiscreteResolution")) {
            val x = d.textAt("XResolution")?.toIntOrNull(); val y = d.textAt("YResolution")?.toIntOrNull()
            if (x != null && (y == null || y == x)) out.add(x) // only square resolutions: that is what the settings ask for
        }
        val range = p.at("SupportedResolutions/ResolutionRange/XResolutionRange")
        if (range != null) {
            val lo = range.textAt("Min")?.toIntOrNull(); val hi = range.textAt("Max")?.toIntOrNull()
            if (lo != null && hi != null && lo <= hi) out.addAll(standardDpis.filter { it in lo..hi })
        }
        return out
    }

    fun parseStatus(xml: String): ScannerStatus {
        val root = try { Xml.parse(xml) } catch (e: XmlException) { throw DeviceError.Protocol("status: ${e.message}") }
        if (root.name != "ScannerStatus") throw DeviceError.Protocol("not a ScannerStatus answer")
        val reasons = root.allAt("Jobs/JobInfo/JobStateReasons/JobStateReason").map { it.text.trim() }
        return ScannerStatus(root.textAt("State") ?: "Unknown", root.textAt("AdfState"), reasons)
    }

    /** The `ScanSettings` document. Element order follows the published examples; the region is in 1/300 inch. */
    fun settingsXml(s: ScanSettings, caps: SourceCaps?): String {
        val (w, h) = if (s.paper == ScanPaper.FULL) (caps?.maxWidth ?: 2550) to (caps?.maxHeight ?: 3508)
        else minOf(s.paper.widthPx300, caps?.maxWidth ?: Int.MAX_VALUE) to minOf(s.paper.heightPx300, caps?.maxHeight ?: Int.MAX_VALUE)
        return buildString {
            append("<?xml version=\"1.0\" encoding=\"UTF-8\"?>")
            append("<scan:ScanSettings xmlns:pwg=\"http://www.pwg.org/schemas/2010/12/sm\" xmlns:scan=\"http://schemas.hp.com/imaging/escl/2011/05/03\">")
            append("<pwg:Version>2.0</pwg:Version>")
            append("<pwg:ScanRegions><pwg:ScanRegion><pwg:ContentRegionUnits>escl:ThreeHundredthsOfInches</pwg:ContentRegionUnits>")
            append("<pwg:XOffset>0</pwg:XOffset><pwg:YOffset>0</pwg:YOffset><pwg:Width>$w</pwg:Width><pwg:Height>$h</pwg:Height></pwg:ScanRegion></pwg:ScanRegions>")
            append("<pwg:InputSource>${if (s.source == ScanSource.PLATEN) "Platen" else "Feeder"}</pwg:InputSource>")
            append("<scan:ColorMode>${s.color.wire}</scan:ColorMode>")
            append("<scan:XResolution>${s.dpi}</scan:XResolution><scan:YResolution>${s.dpi}</scan:YResolution>")
            append("<pwg:DocumentFormat>image/jpeg</pwg:DocumentFormat>")
            if (s.source == ScanSource.FEEDER && s.duplex) append("<scan:Duplex>true</scan:Duplex>")
            append("</scan:ScanSettings>")
        }
    }
}

/**
 * eSCL ("AirScan"): the scanner side of the standard, over HTTP. [pollMs] and [maxWaitMs] are how a busy `NextDocument` (503, the
 * device is still scanning) is waited for; tests shorten them. Every failure is a [DeviceError].
 */
class EsclClient(
    http: HttpClient,
    private val dev: NetDevice,
    private val pollMs: Long = 500,
    private val maxWaitMs: Long = 90_000,
) {
    private val h = DeviceHttp(http, dev)
    private val root = dev.root.trim('/')

    suspend fun capabilities(): ScannerCaps {
        val r = h.call(HttpMethod.Get, "$root/ScannerCapabilities", 256 * 1024)
        if (r.status != 200) throw DeviceError.Refused(r.status)
        return EsclXml.parseCapabilities(r.text)
    }

    suspend fun status(): ScannerStatus {
        val r = h.call(HttpMethod.Get, "$root/ScannerStatus", 256 * 1024)
        if (r.status != 200) throw DeviceError.Refused(r.status)
        return EsclXml.parseStatus(r.text)
    }

    /** Creates the job and returns its path on the device (never a foreign address: only the path of `Location` is used). */
    suspend fun createJob(s: ScanSettings, caps: SourceCaps?): String {
        val r = h.call(HttpMethod.Post, "$root/ScanJobs", 64 * 1024) {
            contentType(ContentType.Application.Xml)
            setBody(EsclXml.settingsXml(s, caps))
        }
        when (r.status) {
            201 -> Unit
            503, 409 -> throw busyOrReason()
            400, 415, 413 -> throw DeviceError.NotSupported("these settings")
            else -> throw DeviceError.Refused(r.status)
        }
        val loc = r.header("Location") ?: throw DeviceError.Protocol("no Location in the job answer")
        return jobPath(loc)
    }

    /** `http://192.0.2.9/eSCL/ScanJobs/7` or `/eSCL/ScanJobs/7` or `ScanJobs/7` -> `eSCL/ScanJobs/7` (the host part is dropped on purpose). */
    internal fun jobPath(loc: String): String {
        var p = loc.trim()
        val schemeEnd = p.indexOf("://")
        if (schemeEnd in 1..5) { val slash = p.indexOf('/', schemeEnd + 3); p = if (slash < 0) "" else p.substring(slash) }
        p = p.substringBefore('?').trim('/')
        if (p.isEmpty() || ".." in p) throw DeviceError.Protocol("bad job location")
        // a path relative to the root ("ScanJobs/7") is completed; an absolute path is the device's own and is kept
        if (p.startsWith("ScanJobs/", ignoreCase = true)) p = "$root/$p"
        return p
    }

    private suspend fun busyOrReason(): DeviceError = try { mapStatus(status()) ?: DeviceError.Busy() } catch (e: DeviceError) { DeviceError.Busy() }

    private suspend fun statusProblem(): DeviceError? = try { mapStatus(status()) } catch (e: DeviceError) { null }

    /** The error a status stands for, or null when it shows nothing wrong. */
    fun mapStatus(st: ScannerStatus): DeviceError? {
        val a = st.adfState.orEmpty()
        val reasons = st.jobReasons.joinToString(" ")
        return when {
            a.contains("Jam", true) || reasons.contains("Jam", true) -> DeviceError.PaperJam()
            a.contains("DoorOpen", true) || a.contains("HatchOpen", true) || reasons.contains("CoverOpen", true) || reasons.contains("Cover", true) -> DeviceError.CoverOpen()
            a.contains("Empty", true) || reasons.contains("InputTrayEmpty", true) -> DeviceError.FeederEmpty()
            st.state.equals("Stopped", true) || st.state.equals("Down", true) -> DeviceError.Stopped()
            st.state.equals("Processing", true) -> DeviceError.Busy()
            else -> null
        }
    }

    /**
     * Scans with [s]: emits each page as the scanner delivers it and always deletes the job at the end (also when the collector stops or
     * an error happens), so the scanner does not stay busy. A flatbed gives one page; a feeder pages until the device says there are no more.
     * Pages already emitted stay valid when a later one fails.
     */
    fun scan(s: ScanSettings, caps: ScannerCaps?, maxPages: Int = 200): Flow<ScannedPage> = flow {
        val job = createJob(s, caps?.caps(s.source))
        try {
            var pages = 0
            while (pages < maxPages) {
                val page = nextPage(job, pages == 0, s.source) ?: break
                emit(page)
                pages++
                if (s.source == ScanSource.PLATEN) break
            }
        } finally {
            withContext(NonCancellable) { try { h.call(HttpMethod.Delete, job, 4096) } catch (e: DeviceError) { /* the job ends by itself */ } }
        }
    }

    /** The next page; null = no more. Waits while the device says 503 (scanning), up to [maxWaitMs]. */
    private suspend fun nextPage(job: String, first: Boolean, source: ScanSource): ScannedPage? {
        var waited = 0L
        while (true) {
            val r = h.call(HttpMethod.Get, "$job/NextDocument", 64 shl 20) { header("Accept", "image/jpeg, application/pdf, */*") }
            when (r.status) {
                200 -> {
                    if (r.bytes.isEmpty()) throw DeviceError.Protocol("empty page")
                    return ScannedPage(r.bytes, r.header("Content-Type")?.substringBefore(';')?.trim()?.lowercase() ?: "image/jpeg")
                }
                404 -> {
                    if (first) throw (statusProblem() ?: if (source == ScanSource.FEEDER) DeviceError.FeederEmpty() else DeviceError.Protocol("the scanner gave no page"))
                    return null
                }
                503 -> {
                    if (waited >= maxWaitMs) throw DeviceError.Timeout()
                    delay(pollMs); waited += pollMs
                }
                else -> throw DeviceError.Refused(r.status)
            }
        }
    }

    suspend fun cancel(job: String) { try { h.call(HttpMethod.Delete, job, 4096) } catch (e: DeviceError) { } }
}
