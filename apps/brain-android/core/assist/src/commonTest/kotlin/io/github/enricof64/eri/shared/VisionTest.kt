// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.vision.ExcludedApps
import io.github.enricof64.eri.shared.assist.vision.ExcludedAppsStore
import io.github.enricof64.eri.shared.assist.vision.ImageAttachment
import io.github.enricof64.eri.shared.assist.vision.ImageChoice
import io.github.enricof64.eri.shared.assist.vision.ImageSizing
import io.github.enricof64.eri.shared.assist.vision.ImageSource
import io.github.enricof64.eri.shared.assist.vision.ImageStage
import io.github.enricof64.eri.shared.assist.vision.LookIntent
import io.github.enricof64.eri.shared.assist.vision.PixelSize
import io.github.enricof64.eri.shared.assist.vision.ScreenAccess
import io.github.enricof64.eri.shared.assist.vision.ScreenFacts
import io.github.enricof64.eri.shared.assist.vision.ScreenGate
import io.github.enricof64.eri.shared.assist.vision.ScreenNode
import io.github.enricof64.eri.shared.assist.vision.ScreenText
import io.github.enricof64.eri.shared.assist.vision.VisionInputs
import io.github.enricof64.eri.shared.assist.vision.VisionPolicy
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.WsCodec
import io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class VisionTest {

    // ── «Guarda lo schermo» ─────────────────────────────────────────────────

    @Test fun lookIntentItalian() {
        listOf(
            "Guarda lo schermo",
            "guarda qui",
            "ERI, guardami questa pagina",
            "Cosa vedi?",
            "cosa vedi sullo schermo",
            "Cosa c'è sullo schermo?",
            "che cosa c’è qui",
            "Di cosa parla questa pagina?",
            "di che cosa parla questo articolo",
            "Leggi qui",
            "leggimi lo schermo per favore",
            "Cos'è questa app?",
            "riassumi questa pagina",
            "dai un'occhiata",
            "cosa c'è scritto sullo schermo",
        ).forEach { assertTrue(LookIntent.matches(it), "doveva riconoscere: «$it»") }
    }

    @Test fun lookIntentFrench() {
        listOf(
            "Regarde l'écran",
            "regarde ici",
            "Qu'est-ce que tu vois ?",
            "Qu’est-ce qu’il y a à l’écran ?",
            "De quoi parle cette page ?",
            "lis ça",
            "Lis-moi cette page",
        ).forEach { assertTrue(LookIntent.matches(it), "doveva riconoscere: «$it»") }
    }

    @Test fun lookIntentEnglish() {
        listOf(
            "Look at the screen",
            "look at this",
            "What's on my screen?",
            "what do you see",
            "What is this page about?",
            "read this",
            "Summarize this page",
        ).forEach { assertTrue(LookIntent.matches(it), "doveva riconoscere: «$it»") }
    }

    @Test fun lookIntentIgnoresOrdinaryRequests() {
        listOf(
            null, "", "   ",
            "Mettimi un timer di tre minuti",
            "Quali luci sono accese?",
            "Spegni lo schermo",
            "Cosa ho in agenda oggi?",
            "Manda a Bob che arrivo",
            "Guarda che domani piove",
            "Allume l'écran",
            "Turn on the screen",
            "Che tempo fa a Parigi?",
            "what's the weather",
        ).forEach { assertFalse(LookIntent.matches(it), "non doveva riconoscere: «$it»") }
    }

    // ── App escluse ──────────────────────────────────────────────────────────

    @Test fun excludedAppPatterns() {
        val d = ExcludedApps.DEFAULTS
        assertTrue(ExcludedApps.isExcluded("fr.creditagricole.androidapp", d))
        assertTrue(ExcludedApps.isExcluded("com.boursorama.android.clients", d))
        assertTrue(ExcludedApps.isExcluded("fr.lcl.android.customerarea", d))
        assertTrue(ExcludedApps.isExcluded("com.revolut.revolut", d))
        assertTrue(ExcludedApps.isExcluded("com.x8bit.bitwarden", d))
        assertTrue(ExcludedApps.isExcluded("com.bitwarden.authenticator", d))
        assertTrue(ExcludedApps.isExcluded("com.kunzisoft.keepass.free", d))
        assertTrue(ExcludedApps.isExcluded("keepass2android.keepass2android", d))
        assertTrue(ExcludedApps.isExcluded("com.KeePassDX.app", d), "senza distinzione di maiuscole")
        assertFalse(ExcludedApps.isExcluded("com.android.chrome", d))
        assertFalse(ExcludedApps.isExcluded("fr.lclx.app", d), "fr.lcl.* non deve prendere fr.lclx")
        assertFalse(ExcludedApps.isExcluded(null, d))
        // `pacchetto.*` vale anche per il pacchetto nudo
        assertTrue(ExcludedApps.matches("fr.lcl", "fr.lcl.*"))
        // il punto è letterale, non «un carattere qualsiasi»
        assertFalse(ExcludedApps.matches("comXrevolutXapp", "com.revolut.*"))
    }

    @Test fun excludedAppsStorePersistsEditsAndRejectsGarbage() {
        val kv = InMemoryKeyValueStorage()
        val s = ExcludedAppsStore(kv)
        assertEquals(emptyList(), s.patterns.value, "nessuna app esclusa di partenza")
        assertTrue(s.add("  com.Example.Bank.* "))
        assertFalse(s.add("com.example.bank.*"), "doppione")
        assertFalse(s.add("*"), "escluderebbe tutto")
        assertFalse(s.add("com/evil"), "caratteri non da pacchetto")
        assertTrue(s.isExcluded("com.example.bank.mobile"))
        s.remove("com.revolut.*")
        // riletto da capo: le modifiche sono salvate
        val again = ExcludedAppsStore(kv)
        assertTrue("com.example.bank.*" in again.patterns.value)
        assertFalse(again.isExcluded("com.revolut.revolut"))
        again.resetDefaults()
        assertEquals(ExcludedApps.DEFAULTS, ExcludedAppsStore(kv).patterns.value)
    }

    @Test fun excludedAppsUserEditsNotifyServerValuesDoNot() {
        // SPEC brain-assist §182: an edit here goes to the server, the server's value does not bounce back
        val kv = InMemoryKeyValueStorage()
        val s = ExcludedAppsStore(kv)
        var notified = 0
        s.onUserChange = { notified++ }
        assertFalse(s.isSet)
        s.applyServer(listOf(" FR.LCL.* ", "*", "fr.lcl.*"))
        assertEquals(listOf("fr.lcl.*"), s.patterns.value)
        assertTrue(s.isSet)
        assertEquals(0, notified)
        s.add("*keepass*")
        s.remove("fr.lcl.*")
        assertEquals(2, notified)
        assertEquals(listOf("*keepass*"), ExcludedAppsStore(kv).patterns.value)
        // an empty list from the server is a choice too: written, so the phone counts as «set»
        val fresh = ExcludedAppsStore(InMemoryKeyValueStorage())
        fresh.applyServer(emptyList())
        assertTrue(fresh.isSet)
    }

    @Test fun screenGateDecides() {
        val d = ExcludedApps.DEFAULTS
        assertEquals(ScreenAccess.ALLOWED, ScreenGate.decide(ScreenFacts("com.android.chrome"), d))
        assertEquals(ScreenAccess.EXCLUDED_APP, ScreenGate.decide(ScreenFacts("com.revolut.revolut"), d))
        // FLAG_SECURE vince su tutto, anche su un'app non esclusa
        assertEquals(ScreenAccess.SECURE_WINDOW, ScreenGate.decide(ScreenFacts("com.android.chrome", secure = true), d))
        // senza sapere quale app c'è sotto non si può controllare l'esclusione: no
        assertEquals(ScreenAccess.UNKNOWN_APP, ScreenGate.decide(ScreenFacts(null), d))
    }

    // ── Testo dello schermo ──────────────────────────────────────────────────

    @Test fun screenTextDropsPasswordsDedupesAndMasks() {
        val text = ScreenText.build(
            listOf(
                ScreenNode("Accedi"),
                ScreenNode("  Email:\n  alice@example.com "),
                ScreenNode("hunter2", password = true),
                ScreenNode("Accedi"),
                ScreenNode(""),
                ScreenNode("Carta 4970 1012 3456 7890"),
                ScreenNode("IBAN FR76 3000 6000 0112 3456 7890 189"),
                ScreenNode("Chiama il 06 39 98 00 02"),
            ),
        )
        assertEquals(
            "Accedi\nEmail: alice@example.com\nCarta [numero]\nIBAN [IBAN]\nChiama il 06 39 98 00 02",
            text,
        )
        assertFalse("hunter2" in text)
    }

    @Test fun screenTextIsCappedOnALineBoundary() {
        val nodes = (1..500).map { ScreenNode("riga numero $it con un po' di testo") }
        val text = ScreenText.build(nodes)
        assertTrue(text.length <= ScreenText.MAX_CHARS, "lunghezza ${text.length}")
        assertTrue(text.endsWith("con un po' di testo"), "taglio a metà riga: …${text.takeLast(30)}")
        // una riga sola più lunga del tetto si tronca, non sparisce
        assertEquals(10, ScreenText.build(listOf(ScreenNode("x".repeat(50))), maxChars = 10).length)
    }

    // ── Immagini ─────────────────────────────────────────────────────────────

    @Test fun imageSizing() {
        assertEquals(PixelSize(403, 896), ImageSizing.fit(1080, 2400))
        assertEquals(PixelSize(896, 672), ImageSizing.fit(4000, 3000))
        assertEquals(PixelSize(640, 480), ImageSizing.fit(640, 480), "mai ingrandire")
        assertEquals(PixelSize(1024, 768), ImageSizing.fit(4000, 3000, maxLongSide = 5000), "tetto del contratto: 1024")
        assertEquals(2, ImageSizing.sampleSize(1080, 2400))
        assertEquals(1, ImageSizing.sampleSize(1280, 960))
        assertEquals(4, ImageSizing.sampleSize(4000, 3000))
        assertEquals(2, ImageSizing.sampleSize(2000, 1500))
    }

    @Test fun screenshotMessageCarriesSourceAndBase64() {
        val img = ImageAttachment(byteArrayOf(0xFF.toByte(), 0xD8.toByte(), 0xFF.toByte()), ImageSource.CAMERA, 896, 672)
        val o = Json.parseToJsonElement(WsCodec.encode(img.toMessage("t7"))).jsonObject
        assertEquals("screenshot", o["type"]!!.jsonPrimitive.content)
        assertEquals("t7", o["turn_id"]!!.jsonPrimitive.content)
        assertEquals("image/jpeg", o["mime"]!!.jsonPrimitive.content)
        assertEquals("/9j/", o["data_b64"]!!.jsonPrimitive.content)
        assertEquals("camera", o["source"]!!.jsonPrimitive.content)
        // retro-compatibile: senza source il campo non viaggia
        assertFalse("source" in WsCodec.encode(ClientMessage.Screenshot("t", dataB64 = "x")))
    }

    @Test fun visionPolicy() {
        val screen = VisionInputs(screenAvailable = true)
        // lo screenshot non parte mai da solo
        assertEquals(ImageChoice.NONE, VisionPolicy.choose(ImageStage.VOICE_END, null, screen))
        assertEquals(ImageChoice.NONE, VisionPolicy.choose(ImageStage.TEXT, "Che tempo fa?", screen))
        // …solo se chiesto: tasto «Guarda» o frase
        assertEquals(ImageChoice.SCREEN, VisionPolicy.choose(ImageStage.VOICE_END, null, screen.copy(lookArmed = true)))
        assertEquals(ImageChoice.SCREEN, VisionPolicy.choose(ImageStage.TEXT, "di cosa parla questa pagina?", screen))
        assertEquals(ImageChoice.SCREEN, VisionPolicy.choose(ImageStage.TRANSCRIPT, "cosa vedi qui?", screen))
        assertEquals(ImageChoice.NONE, VisionPolicy.choose(ImageStage.TRANSCRIPT, "timer di 3 minuti", screen))
        // app esclusa / finestra protetta = schermo non disponibile: niente, anche se chiesto
        val blocked = VisionInputs(screenAvailable = false, lookArmed = true)
        assertEquals(ImageChoice.NONE, VisionPolicy.choose(ImageStage.TEXT, "guarda lo schermo", blocked))
        // videochiamata: il fotogramma a ogni turno, e la trascrizione non rifà il turno
        val cam = VisionInputs(cameraOn = true, screenAvailable = true)
        assertEquals(ImageChoice.CAMERA, VisionPolicy.choose(ImageStage.VOICE_END, null, cam))
        assertEquals(ImageChoice.NONE, VisionPolicy.choose(ImageStage.TRANSCRIPT, "cosa vedi?", cam))
        // l'immagine scelta dall'utente vince su tutto
        assertEquals(ImageChoice.PENDING, VisionPolicy.choose(ImageStage.TEXT, "guarda qui", cam.copy(hasPending = true)))
    }
}
