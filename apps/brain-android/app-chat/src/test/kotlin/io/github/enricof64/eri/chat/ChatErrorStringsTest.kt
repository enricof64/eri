// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.shared.net.ChatErrorKind
import io.github.enricof64.eri.shared.net.ChatErrorWhat
import java.io.File
import kotlin.test.Test
import kotlin.test.assertTrue

/**
 * Every kind of chat failure and every action has its sentence in English and Italian in the shared Compose resources
 * (the one copy Android and iOS read): an exhaustive `when` covers the code, this covers the XML. The network is a
 * «VPN» to the user, never a product name.
 */
class ChatErrorStringsTest {
    private fun root(rel: String): File = listOf(File(rel), File("../$rel"), File("apps/brain-android/$rel")).firstOrNull { it.isDirectory }
        ?: error("$rel not found from ${File(".").absolutePath}")

    private fun names(dir: File, lang: String): Map<String, String> {
        val entry = Regex("""<string name="(\w+)"[^>]*>(.*?)</string>""", RegexOption.DOT_MATCHES_ALL)
        return File(dir, lang).listFiles { f -> f.name.startsWith("strings") && f.extension == "xml" }!!
            .flatMap { f -> entry.findAll(f.readText()).map { it.groupValues[1] to it.groupValues[2] }.toList() }.toMap()
    }

    private fun check(dir: File, kindName: (ChatErrorKind) -> String, whatName: (ChatErrorWhat) -> String, extra: List<String>) {
        for (lang in listOf("values", "values-it")) {
            val s = names(dir, lang)
            for (k in ChatErrorKind.entries) assertTrue(kindName(k) in s, "$lang: ${kindName(k)}")
            for (w in ChatErrorWhat.entries) assertTrue(whatName(w) in s, "$lang: ${whatName(w)}")
            for (n in extra) assertTrue(n in s, "$lang: $n")
            for (k in ChatErrorKind.entries) {
                val v = s.getValue(kindName(k))
                assertTrue(v.length > 20, "$lang ${k.name} too short")
                assertTrue(!v.contains("Qualcosa è andato storto", ignoreCase = true) && !v.contains("Something went wrong", ignoreCase = true), "$lang ${k.name} is generic")
                assertTrue(!v.contains("LAN o VPN"), "$lang ${k.name}")
                assertTrue(!v.contains("Tailscale", ignoreCase = true), "$lang ${k.name} names Tailscale")
            }
            assertTrue("%1\$s" in s.getValue(extra[0]) && "%2\$s" in s.getValue(extra[0]), "$lang lead needs both arguments")
            assertTrue("%1\$s" in s.getValue(extra[1]), "$lang code needs its argument")
        }
    }

    @Test fun theSharedChatHasEverySentence() {
        val res = root("core/chatui/src/commonMain/composeResources")
        check(res, { "chat_err_c_" + it.name.lowercase() }, { "chat_err_what_" + it.name.lowercase() }, listOf("chat_err_lead", "chat_err_code"))
    }
}
