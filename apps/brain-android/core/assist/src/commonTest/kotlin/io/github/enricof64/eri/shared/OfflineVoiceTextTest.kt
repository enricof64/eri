// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.voice.offline.LanguagePick
import io.github.enricof64.eri.shared.assist.voice.offline.NetworkHealth
import io.github.enricof64.eri.shared.assist.voice.offline.NetworkThresholds
import io.github.enricof64.eri.shared.assist.voice.offline.Resample
import io.github.enricof64.eri.shared.assist.voice.offline.RouteDecision
import io.github.enricof64.eri.shared.assist.voice.offline.RouteReason
import io.github.enricof64.eri.shared.assist.voice.offline.SentenceSplitter
import io.github.enricof64.eri.shared.assist.voice.offline.VoiceLang
import io.github.enricof64.eri.shared.assist.voice.offline.VoiceModePolicy
import io.github.enricof64.eri.shared.assist.voice.offline.VoicePacks
import io.github.enricof64.eri.shared.assist.voice.offline.VoicePreference
import io.github.enricof64.eri.shared.assist.voice.offline.VoiceRoute
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** P4 voce offline: frasi per il TTS, lingua, regola online/offline/privata. */
class OfflineVoiceTextTest {

    // ── Frasi per il TTS in streaming ───────────────────────────────────────

    private fun splitStreaming(text: String, chunk: Int = 3): List<String> {
        val s = SentenceSplitter()
        val out = mutableListOf<String>()
        text.chunked(chunk).forEach { out += s.push(it) }
        out += s.flush()
        return out
    }

    @Test fun splitsOnPunctuationFollowedBySpace() {
        assertEquals(
            listOf("Ciao Alice!", "Oggi hai tre impegni.", "Il primo è alle 9?", "Sì, dal dentista"),
            splitStreaming("Ciao Alice! Oggi hai tre impegni. Il primo è alle 9? Sì, dal dentista"),
        )
    }

    @Test fun noCutOnDecimalsUrlsAndAbbreviations() {
        assertEquals(
            listOf("Costa 3.5 euro su www.esempio.it, dice il sig. Rossi.", "Poi M. Dupont arriva."),
            splitStreaming("Costa 3.5 euro su www.esempio.it, dice il sig. Rossi. Poi M. Dupont arriva."),
        )
        assertEquals(listOf("Mr. Smith and Dr. Who are here.", "Fine."), splitStreaming("Mr. Smith and Dr. Who are here. Fine."))
    }

    @Test fun waitsForSpaceAfterFinalDotWhileStreaming() {
        val s = SentenceSplitter()
        assertEquals(emptyList(), s.push("Il prezzo è 3."))
        assertEquals(emptyList(), s.push("5 euro")) // era un decimale, non una fine frase
        assertEquals(listOf("Il prezzo è 3.5 euro."), s.push(". Altro") )
        assertEquals(listOf("Altro"), s.flush())
    }

    @Test fun ellipsisQuotesAndNewlines() {
        assertEquals(
            listOf("Allora…", "«Va bene!»", "punto uno", "punto due"),
            splitStreaming("Allora… «Va bene!» punto uno\npunto due"),
        )
    }

    @Test fun veryShortPiecesJoinTheNextSentence() {
        assertEquals(listOf("Sì. Ho impostato il timer."), splitStreaming("Sì. Ho impostato il timer."))
        assertEquals(listOf("Ok."), splitStreaming("Ok.")) // a fine testo esce comunque
    }

    @Test fun longFirstSentenceIsCutAtACommaToStartSpeakingSooner() {
        val text = "Domani a Parigi ci saranno diciotto gradi con nuvole sparse al mattino, poi sole nel pomeriggio e vento debole da ovest per tutto il giorno."
        val out = splitStreaming(text)
        assertEquals("Domani a Parigi ci saranno diciotto gradi con nuvole sparse al mattino,", out.first())
        assertEquals(text, out.joinToString(" "))
    }

    @Test fun longSentenceIsCutNearTheLimit() {
        val text = "Primo pezzo. " + (1..60).joinToString(" ") { "parola$it" } + "."
        val out = splitStreaming(text, chunk = 7)
        assertTrue(out.drop(1).all { it.length <= 230 }, "pezzi troppo lunghi: ${out.map { it.length }}")
        assertEquals(text, out.joinToString(" "))
    }

    // ── Lingua ──────────────────────────────────────────────────────────────

    @Test fun detectsItalianFrenchEnglish() {
        assertEquals(VoiceLang.IT, LanguagePick.detect("che tempo fa domani a Torino?"))
        assertEquals(VoiceLang.FR, LanguagePick.detect("quel temps fait-il demain à Paris ? je pars avec Bob"))
        assertEquals(VoiceLang.FR, LanguagePick.detect("c'est quoi le programme d'aujourd'hui"))
        assertEquals(VoiceLang.EN, LanguagePick.detect("what is the weather like in London today"))
        assertEquals(VoiceLang.IT, LanguagePick.detect("metti un timer di tre minuti per la pasta"))
        // le domande brevi vere delle prove sull'emulatore
        assertEquals(VoiceLang.IT, LanguagePick.detect("Quali luci sono accese?"))
        assertEquals(VoiceLang.IT, LanguagePick.detect("Mettimi un timer di tre minuti."))
        assertEquals(VoiceLang.FR, LanguagePick.detect("Quels sont mes rendez-vous demain ?"))
        assertEquals(VoiceLang.EN, LanguagePick.detect("Turn off the lights please"))
    }

    @Test fun shortOrAmbiguousTextFallsBackToProfile() {
        assertNull(LanguagePick.detect("ok"))
        assertNull(LanguagePick.detect("Bob"))
        assertEquals(VoiceLang.FR, LanguagePick.choose("Bob", VoiceLang.FR))
        assertEquals(VoiceLang.IT, LanguagePick.choose("", null))
        assertEquals(VoiceLang.EN, LanguagePick.choose("what time is it please", VoiceLang.IT))
    }

    @Test fun languageCodes() {
        assertEquals(VoiceLang.FR, VoiceLang.fromCode("fr-FR"))
        assertEquals(VoiceLang.IT, VoiceLang.fromCode("IT"))
        assertNull(VoiceLang.fromCode("de"))
        assertNull(VoiceLang.fromCode(null))
    }

    // ── Online / offline / privata ──────────────────────────────────────────

    private val th = NetworkThresholds(slowConnectMs = 1_500, slowStrikes = 2, cooldownMs = 60_000)

    @Test fun privateModeIsAlwaysLocal() {
        val d = VoiceModePolicy.decide(VoicePreference.PRIVATE, networkAvailable = true, NetworkHealth(th), now = 0)
        assertEquals(RouteDecision(VoiceRoute.LOCAL, RouteReason.PRIVATE_MODE), d)
        assertEquals("Modalità privata: rispondo dal telefono.", d.announcement(VoiceLang.IT))
    }

    @Test fun noNetworkIsLocalAndSaysSo() {
        val d = VoiceModePolicy.decide(VoicePreference.AUTO, networkAvailable = false, NetworkHealth(th), now = 0)
        assertEquals(RouteReason.NO_NETWORK, d.reason)
        assertEquals("Sono offline, rispondo dal telefono.", d.announcement(VoiceLang.IT))
        assertEquals("Je suis hors ligne, je réponds depuis le téléphone.", d.announcement(VoiceLang.FR))
    }

    @Test fun onlineByDefault() {
        val d = VoiceModePolicy.decide(VoicePreference.AUTO, true, NetworkHealth(th), 0)
        assertEquals(VoiceRoute.SERVER, d.route)
        assertNull(d.announcement(VoiceLang.IT))
    }

    @Test fun slowButSuccessfulConnectionsStayOnTheServer() {
        // Regola del 07/10: server raggiungibile → server. Lento non vuol dire muto.
        val h = NetworkHealth(th)
        h.onConnected(2_000, now = 0)
        h.onConnected(1_800, now = 1_000)
        assertEquals(2, h.slowConnections)
        assertEquals(RouteDecision(VoiceRoute.SERVER, RouteReason.ONLINE), VoiceModePolicy.decide(VoicePreference.AUTO, true, h, 2_000))
    }

    @Test fun aFastConnectionResetsTheSlowCount() {
        val h = NetworkHealth(th)
        h.onConnected(2_000, 0)
        h.onConnected(200, 10)
        h.onConnected(2_000, 20)
        assertEquals(1, h.slowConnections)
        assertEquals(VoiceRoute.SERVER, VoiceModePolicy.decide(VoicePreference.AUTO, true, h, 30).route)
    }

    @Test fun failuresAndTimeoutsKeepTheirReason() {
        val h = NetworkHealth(th)
        h.onConnectFailed(0)
        assertEquals(RouteReason.CONNECT_FAILED, VoiceModePolicy.decide(VoicePreference.AUTO, true, h, 1).reason)
        h.onTurnTimeout(100)
        val d = VoiceModePolicy.decide(VoicePreference.AUTO, true, h, 200)
        assertEquals(RouteReason.TURN_TIMEOUT, d.reason)
        assertEquals("La rete è lenta, rispondo dal telefono.", d.announcement(VoiceLang.IT))
    }

    // ── Varie ───────────────────────────────────────────────────────────────

    @Test fun resampleKeepsDurationAndShape() {
        val src = ShortArray(22_050) { ((it % 100) * 100).toShort() }
        val out = Resample.linear(src, 22_050, 24_000)
        assertEquals(24_000, out.size)
        assertEquals(src[0], out[0])
        assertTrue(Resample.linear(src, 24_000, 24_000) === src)
        assertEquals(32767, Resample.floatToPcm16(floatArrayOf(1.5f))[0].toInt())
    }

    @Test fun catalogIsConsistent() {
        assertEquals(VoiceLang.entries.toSet(), VoiceLang.entries.map { VoicePacks.tts(it).langs.single() }.toSet())
        VoicePacks.ALL.forEach { p ->
            assertEquals(64, p.sha256.length, p.id)
            assertTrue(p.url.endsWith("/${p.dir}.tar.bz2"), p.id)
            assertTrue(p.installedBytes > p.archiveBytes / 2, p.id)
        }
        assertEquals(VoicePacks.ALL.size, VoicePacks.ALL.map { it.id }.toSet().size)
    }
}
