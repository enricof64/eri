// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks

import io.github.enricof64.eri.tasks.eri.Voice
import io.github.enricof64.eri.tasks.eri.VoiceRoute
import kotlin.test.Test
import kotlin.test.assertEquals

/** SPEC 445: the orb never routes to a system (Google) recogniser. */
class TaskVoiceRouteTest {
    @Test fun onlineRecordsWithErisOwnStt() = assertEquals(VoiceRoute.TOGGLE, Voice.route(recording = false, online = true, pillAvailable = true))
    @Test fun aSecondTapStopsEvenIfTheNetworkWentAway() = assertEquals(VoiceRoute.TOGGLE, Voice.route(recording = true, online = false, pillAvailable = false))
    @Test fun offlineUsesTheBrainPill() = assertEquals(VoiceRoute.PILL, Voice.route(recording = false, online = false, pillAvailable = true))
    @Test fun offlineWithoutBrainSaysSo() = assertEquals(VoiceRoute.UNAVAILABLE, Voice.route(recording = false, online = false, pillAvailable = false))

    @Test fun noGoogleRecogniserInTheTaskApp() {
        val root = java.io.File(System.getProperty("user.dir"), "src/main")
        val hits = root.walkTopDown().filter { it.isFile && (it.extension == "kt" || it.name == "AndroidManifest.xml") }
            .filter { f -> f.readText().let { "RecognizerIntent" in it || "SpeechRecognizer" in it || "RECOGNIZE_SPEECH" in it } }
            .map { it.name }.toList()
        assertEquals(emptyList(), hits)
    }
}
