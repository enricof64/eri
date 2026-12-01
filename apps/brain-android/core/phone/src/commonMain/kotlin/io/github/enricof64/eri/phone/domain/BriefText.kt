// SPDX-License-Identifier: AGPL-3.0-only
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

    /**
     * p2.10 (DESIGN.md §3 «Cosa sa ERI»): ONE note/summary line, distinct from [lines] — [lines]
     * already folds a "Da fare: …" line in when there is no server [CallerContact.brief], and
     * showing that same text again next to the separate to-do list below would duplicate it.
     * The server's own `brief.fact`/`brief.last` first; for an older server (no `brief`) the
     * last talk (same "date: topic" shape [lines] builds), then the description, then a note —
     * an older server must not lose the last-talk line the pre-redesign card showed.
     */
    fun summary(c: CallerContact): String? {
        c.brief?.fact?.takeIf { it.isNotBlank() }?.let { return firstSentence(it, 160) }
        c.brief?.last?.takeIf { it.isNotBlank() }?.let { return firstSentence(it, 160) }
        c.lastTalk?.let { lt ->
            val topic = firstSentence(lt.text, 140)
            val line = listOfNotNull(lt.date?.takeIf { it.isNotBlank() }, topic.takeIf { it.isNotEmpty() }).joinToString(": ")
            if (line.isNotBlank()) return line
        }
        firstSentence(c.description, 160).takeIf { it.isNotEmpty() }?.let { return it }
        return c.notes.firstNotNullOfOrNull { firstSentence(it.body, 160).takeIf { s -> s.isNotEmpty() } }
    }

    /** The «Da fare» items: the server's clean titles when it sends them, else the open tasks' own titles (+ due date). */
    fun todoLines(c: CallerContact): List<String> {
        c.brief?.tasks?.takeIf { it.isNotEmpty() }?.let { return it.map { t -> firstSentence(t, 90) }.filter { it.isNotEmpty() } }
        return c.openTasks.map { t -> firstSentence(t.title, 90) + (t.dueDate?.let { " · $it" } ?: "") }.filter { it.isNotBlank() }
    }
}
