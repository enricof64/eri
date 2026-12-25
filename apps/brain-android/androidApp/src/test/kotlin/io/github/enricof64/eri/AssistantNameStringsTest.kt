// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri

import java.io.File
import kotlin.test.Test
import kotlin.test.assertTrue

/**
 * The assistant has a per-person name (`/v1/me` → `assistant_name`); ERI stays the name of the platform and of its modules.
 *
 * - Speaker voice («Ask ERI», «ERI is listening») takes the name as a positional `%1$s` argument. This is a RATCHET:
 *   `src/test/resources/assistant-name-baseline.txt` lists the `path:key` strings of the English catalogs that still say a bare
 *   «ERI» (module names such as «ERI Brain» / «ERI Code» do not count). A new string must not add to it; a converted one must
 *   leave it (the file only shrinks). A string that is really the platform may say so on its own line: `<!-- eri-ok: reason -->`
 *   right above it.
 * - A translation must carry the same placeholders as the English string, or one language shows a raw `%1$s`.
 */
class AssistantNameStringsTest {
    private val root: File = listOf(File(".."), File("."), File("apps/brain-android")).map { it.canonicalFile }
        .firstOrNull { File(it, "settings.gradle.kts").isFile } ?: error("brain-android root not found from ${File(".").absolutePath}")
    private val baselineFile = File("src/test/resources/assistant-name-baseline.txt")

    private val products = "Brain|Code|Chat|Mail|Finance|Files|Note|Notes|Task|Tasks|Agenda|Share|Messaggi|Archive|Phone|Auto|Care|News|CLI|Search|Team|Cloud"
    private val bare = Regex("""(?<![\w@/.])ERI(?!\w)(?! (?:$products)\b)(?!-)""")
    private val entry = Regex("""(<!--[^>]*?-->\s*)?<string name="(\w+)"([^>]*)>(.*?)</string>""", RegexOption.DOT_MATCHES_ALL)
    private val placeholder = Regex("""%(\d+)\$[sd]""")

    private fun catalogs(): List<File> = root.walkTopDown()
        .onEnter { it.name != "build" && it.name != "third_party" && it.name != ".gradle" && it.name != "node_modules" }
        .filter { it.isFile && it.extension == "xml" && it.parentFile.name.let { n -> n == "values" || n == "values-it" || n == "values-fr" } }
        .filter { "/res/values" in it.path.replace(File.separatorChar, '/') || "/composeResources/values" in it.path.replace(File.separatorChar, '/') }
        .toList()

    private fun rel(f: File) = f.relativeTo(root).path.replace(File.separatorChar, '/')

    private fun offenders(): Set<String> {
        val out = sortedSetOf<String>()
        for (f in catalogs().filter { it.parentFile.name == "values" }) {
            for (m in entry.findAll(f.readText())) {
                if ("translatable=\"false\"" in m.groupValues[3] || "eri-ok" in m.groupValues[1]) continue
                if (bare.containsMatchIn(m.groupValues[4])) out += rel(f) + ":" + m.groupValues[2]
            }
        }
        return out
    }

    private fun baseline(): Set<String> = baselineFile.readLines().filter { it.isNotBlank() && !it.startsWith("#") }.toSet()

    @Test fun noNewSpeakerVoiceStringSaysERI() {
        val fresh = offenders() - baseline()
        assertTrue(
            fresh.isEmpty(),
            "A string speaks as «ERI»: use the assistant's name (positional %1\$s, passed from assistantLabel() / ProfileStore.assistantSentenceName()), " +
                "or mark it `<!-- eri-ok: reason -->` if it really is the platform:\n" + fresh.joinToString("\n"),
        )
    }

    @Test fun baselineOnlyShrinks() {
        val stale = baseline() - offenders()
        assertTrue(stale.isEmpty(), "Converted: delete these lines from src/test/resources/assistant-name-baseline.txt:\n" + stale.joinToString("\n"))
    }

    @Test fun translationsKeepTheEnglishPlaceholders() {
        val bad = mutableListOf<String>()
        for (en in catalogs().filter { it.parentFile.name == "values" }) {
            val en0 = entry.findAll(en.readText()).associate { it.groupValues[2] to placeholder.findAll(it.groupValues[4]).map { p -> p.value }.toSortedSet() }
            for (lang in listOf("values-it", "values-fr")) {
                val tr = File(File(en.parentFile.parentFile, lang), en.name).takeIf { it.isFile } ?: continue
                for (m in entry.findAll(tr.readText())) {
                    val want = en0[m.groupValues[2]] ?: continue
                    val got = placeholder.findAll(m.groupValues[4]).map { p -> p.value }.toSortedSet()
                    if (want != got) bad += "${rel(tr)}:${m.groupValues[2]} has $got, English has $want"
                }
            }
        }
        assertTrue(bad.isEmpty(), "Placeholders differ from English:\n" + bad.joinToString("\n"))
    }
}
