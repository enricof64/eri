package io.github.enricof64.eri.phone.domain

import io.github.enricof64.eri.shared.model.CallerContact

/**
 * SPEC §189.32: the caller card's lines. The server's `brief` when it sends one; for an older
 * server the same cleaning done here (no tag prefixes like «[wa-analisi 2026-09]», no
 * «Fatti dalla cronologia…» headers, no «Estratti … fusi il …» provenance), so raw Brain text
 * never reaches the call screen.
 */
object BriefText {
    private val TAG = Regex("^\\s*\\[[^\\]]{1,40}]\\s*")
    private val HEADER = Regex("^\\s*(fatti|facts|note|riassunto|summary|estratti?)\\b[^:.\\n]{0,60}[:\\n]\\s*", RegexOption.IGNORE_CASE)
    private val PROVENANCE = Regex(
        "(estratt[ioe]|fus[io]|approvat[ioe]|importat[ioe]|generat[ioe]|sincronizzat[ioe])\\b[^.]*" +
            "(\\d{4}-\\d{2}-\\d{2}|chat|cronologia|whatsapp|automatic)[^.]*\\.?", RegexOption.IGNORE_CASE)

    fun clean(text: String?): String {
        var t = (text ?: "").replace(Regex("<[^>]+>"), " ")
        repeat(3) { t = HEADER.replace(TAG.replace(t, ""), "") }
        t = PROVENANCE.replace(t, "").replace(Regex("^[\\s\\-•*·:;,]+"), "")
        return t.replace(Regex("\\s+"), " ").trim()
    }

    fun firstSentence(text: String?, limit: Int = 90): String {
        val t = clean(text)
        if (t.isEmpty()) return ""
        var s = (Regex("(.+?[.!?])(\\s|$)").find(t)?.groupValues?.get(1) ?: t).trimEnd('.')
        if (s.length > limit) s = s.take(limit - 1).substringBeforeLast(' ').trimEnd(',', ';', ':') + "…"
        return s
    }

    /** ≤3 lines: the server's, else built here from the card (dates as they come: no clock here). */
    fun lines(c: CallerContact): List<String> {
        c.brief?.lines?.takeIf { it.isNotEmpty() }?.let { return it.take(3) }
        val out = ArrayList<String>()
        c.lastTalk?.let { lt ->
            val topic = firstSentence(lt.text, 70)
            out += listOfNotNull(lt.date?.takeIf { it.isNotBlank() }, topic.takeIf { it.isNotEmpty() }).joinToString(": ")
        }
        val tasks = c.openTasks.map { firstSentence(it.title, 60) }.filter { it.isNotEmpty() }
        if (tasks.isNotEmpty()) out += "Da fare: " + tasks.take(2).joinToString("; ") + if (tasks.size > 2) " (+${tasks.size - 2})" else ""
        val fact = firstSentence(c.description).ifEmpty { c.notes.firstNotNullOfOrNull { firstSentence(it.body).takeIf { s -> s.isNotEmpty() } }.orEmpty() }
        if (fact.isNotEmpty() && out.size < 3) out += fact
        return out.filter { it.isNotBlank() }.take(3)
    }
}
