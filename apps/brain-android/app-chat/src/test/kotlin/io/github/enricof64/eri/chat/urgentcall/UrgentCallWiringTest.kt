// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.urgentcall

import java.io.File
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/**
 * What cannot be run without a phone is at least pinned in the sources: the manifest declares the call's service the way Telecom
 * needs and nothing more exported than before, both languages carry the same strings with the same placeholders, and no string
 * says a bare «ERI» (the assistant's name is `%1$s`).
 */
class UrgentCallWiringTest {
    private val main: File = listOf(File("src/main"), File("app-chat/src/main")).firstOrNull { File(it, "res").isDirectory }
        ?: error("app-chat/src/main not found from ${File(".").absolutePath}")

    private val manifest = File(main, "AndroidManifest.xml").readText()

    private fun element(tag: String, name: String): String =
        Regex("""<$tag\b[^>]*android:name="$name"[^>]*?(?:/>|>.*?</$tag>)""", RegexOption.DOT_MATCHES_ALL).find(manifest)?.value
            ?: error("$tag $name not in the manifest")

    @Test fun theConnectionServiceIsSystemBoundOnly() {
        val s = element("service", ".urgentcall.UrgentCallConnectionService")
        assertTrue("android:permission=\"android.permission.BIND_TELECOM_CONNECTION_SERVICE\"" in s)
        assertTrue("<action android:name=\"android.telecom.ConnectionService\"" in s)
    }

    @Test fun theCallScreenAndItsReceiverAreNotExported() {
        assertTrue("android:exported=\"false\"" in element("activity", ".urgentcall.UrgentCallActivity"))
        assertTrue("android:exported=\"false\"" in element("receiver", ".urgentcall.UrgentCallReceiver"))
        assertTrue("android:showWhenLocked=\"true\"" in element("activity", ".urgentcall.UrgentCallActivity"))
    }

    @Test fun theTwoPermissionsAreDeclared() {
        assertTrue("android.permission.MANAGE_OWN_CALLS" in manifest)
        assertTrue("android.permission.USE_FULL_SCREEN_INTENT" in manifest)
    }

    private fun strings(dir: String): Map<String, String> {
        val entry = Regex("""<string name="(\w+)"[^>]*>(.*?)</string>""", RegexOption.DOT_MATCHES_ALL)
        return entry.findAll(File(main, "res/$dir/strings_urgent_call.xml").readText()).associate { it.groupValues[1] to it.groupValues[2] }
    }

    @Test fun bothLanguagesCarryTheSameStringsAndPlaceholders() {
        val en = strings("values")
        val itStrings = strings("values-it")
        assertEquals(en.keys, itStrings.keys)
        val ph = Regex("""%(\d+)\$[sd]""")
        for ((k, v) in en) assertEquals(ph.findAll(v).map { m -> m.value }.toSet(), ph.findAll(itStrings.getValue(k)).map { m -> m.value }.toSet(), k)
    }

    @Test fun noStringSaysABareAssistantNameInEitherLanguage() {
        val bare = Regex("""(?<![\w@/.])ERI(?!\w)""")
        for (dir in listOf("values", "values-it")) for ((k, v) in strings(dir)) assertTrue(!bare.containsMatchIn(v), "$dir/$k names ERI: use the %1\$s argument")
    }

    @Test fun theCallIsNeverHandledAsAnOrdinaryNotification() {
        val service = File(main, "kotlin/io/github/enricof64/eri/chat/push/ChatPushService.kt").readText()
        assertTrue("onUrgentCall" in service)
        val base = listOf(File("../core/push/src/main/kotlin/io/github/enricof64/eri/core/push/AppPushService.kt"), File("core/push/src/main/kotlin/io/github/enricof64/eri/core/push/AppPushService.kt"))
            .first { it.isFile }.readText()
        // the type is routed away before the generic onPush that shows notifications
        assertTrue(base.indexOf("\"urgent_call\"") in 0 until base.indexOf("onPush(msg, instance)"))
    }
}
