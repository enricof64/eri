// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.domain

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * [OtpCodeDetector] on a synthetic corpus (Italian, English, French): every text and every code below is invented —
 * no real message, number or brand is used anywhere in this repository.
 */
class OtpCodeDetectorTest {
    private fun assertCode(expected: String, text: String) = assertEquals(expected, OtpCodeDetector.detect(text), "for: $text")
    private fun assertNone(text: String?) = assertNull(OtpCodeDetector.detect(text), "for: $text")

    // ─────────────────────────── positives ───────────────────────────

    @Test fun italianPositives() {
        assertCode("482915", "Il tuo codice di verifica è 482915. Non condividerlo con nessuno.")
        assertCode("123456", "Codice di sicurezza: 123-456")
        assertCode("123456", "123456 è il tuo codice di conferma")
        assertCode("7391", "Usa il codice 7391 per accedere")
        assertCode("56789012", "La tua password monouso è 56789012")
        assertCode("3344", "Il PIN per la tua operazione è: 3344")
        assertCode("908172", "Codice OTP: 908172 valido per 5 minuti")
        assertCode("654321", "Conferma: 654321")
        assertCode("246810", "Per confermare l'operazione inserisci il codice 246810. Se non sei stato tu chiama il 800 123 456")
        assertCode("135790", "Il codice di accesso al tuo account per l'app Esempio è 135790")
        assertCode("123456", "Codice: 123 456")
    }

    @Test fun englishPositives() {
        assertCode("839201", "Your verification code is 839201")
        assertCode("839201", "839201 is your verification code")
        assertCode("48215937", "Your one-time password: 4821-5937")
        assertCode("112233", "Use 112233 as your security code")
        assertCode("A7K9Q2", "Your OTP is A7K9Q2 (valid 10 min)")
        assertCode("123456", "G-123456 is your Example verification code.")
        assertCode("2025", "Your code is 2025")
        assertCode("0042", "Your PIN is 0042")
        assertCode("778899", "Example: 778899 is your one-time code. Do not share it.")
        assertCode("4821", "Your code 4821 expires at 14:30")
        assertCode("123456", "Code 123456 valid until 12/05/2026")
        assertCode("554433", "Your authentication code: 554433")
    }

    @Test fun frenchPositives() {
        assertCode("482915", "Votre code de vérification est 482915")
        assertCode("123456", "Code de sécurité : 123 456")
        assertCode("482915", "482915 est votre code de confirmation")
        assertCode("7391", "Votre code d'authentification est : 7391")
        assertCode("90817263", "Utilisez le code 90817263 pour valider")
        assertCode("556677", "Mot de passe à usage unique : 556677")
        assertCode("314159", "Votre code Exemple est 314159. Ne le communiquez jamais.")
    }

    @Test fun nearestToKeywordWinsWhenSeveralCandidates() {
        assertCode("654321", "Commande n° 123456 expédiée. Votre code de vérification est 654321")
        assertCode("112358", "Order #884411 — your verification code is 112358")
        assertCode("123456", "Codice: 123456, ordine 654321")
        assertCode("909090", "Ordine 123456 confermato. Il tuo codice di verifica è 909090")
        assertCode("445566", "Tel. 0612345 - codice 445566")
    }

    // ─────────────────────────── negatives: no keyword ───────────────────────────

    @Test fun noKeywordNoCode() {
        assertNone("Ci vediamo alle 18:30 in via Roma 1234")
        assertNone("Il tuo ordine 123456 è stato spedito")
        assertNone("Ecco il numero di tracking 123456789012")
        assertNone("Chiama il +39 345 123456 per info")
        assertNone("Il totale è 1234,50 €")
        assertNone("Total: $12345")
        assertNone("Pagamento di 250 EUR eseguito il 12/05/2026")
        assertNone("Tu es là ? Appelle-moi au 06 12 34 56 78")
        assertNone("Meeting moved to 2026, bring 482915 copies")
        assertNone("Pinterest 123456")
        assertNone("decoded 123456")
        assertNone("123456")
        assertNone("")
        assertNone(null)
        assertNone("   ")
    }

    // ─────────────────────────── negatives: a keyword, but another kind of number ───────────────────────────

    @Test fun otherKindsOfCodeAreNotOtp() {
        assertNone("Codice fiscale 12345678")
        assertNone("Code postal 75001")
        assertNone("Promo code 123456")
        assertNone("Codice sconto 123456")
        assertNone("Your tracking code is 123456")
        assertNone("Il tuo codice cliente è 123456")
        assertNone("Codice ordine 123456")
        assertNone("Votre code de suivi : 123456")
        assertNone("Zip code 20121")
        assertNone("Codice prenotazione 12/05/2026")
    }

    @Test fun datesTimesAmountsPhonesYearsAreNotCodes() {
        assertNone("Il codice scade il 12 novembre 2026")
        assertNone("Code valable jusqu'en 2026")
        assertNone("Il codice è valido dal 1 gennaio 2025")
        assertNone("Codice: addebito di 1250,00 €")
        assertNone("Your code is ready: total $4829")
        assertNone("Code promo appliqué : 1234 EUR de remise")
        assertNone("Il tuo codice è in arrivo. Chiama il 1234567")
        assertNone("Per assistenza (codice servizio) chiama 800123456")
        assertNone("Codice: chiama +39 345 123456")
        assertNone("Il codice di verifica sarà inviato al 3331234567")
        assertNone("Code: 14:30")
        assertNone("Code: 1.234,50")
        assertNone("Code: 2026-11-29")
        assertNone("Code: https://example.test/p/482915")
        assertNone("Your code is 482915ab")
        assertNone("Your code: 9 minutes, 120 km, 55%")
    }

    @Test fun weakKeywordsNeedTheCodeRightAfter() {
        assertNone("Conferma la prenotazione del 12345")
        assertNone("Confirm your booking 4829")
        assertNone("Verifica il pacco numero 5555")
        assertCode("4829", "Confirmation: 4829")
        assertCode("5821", "Verifica 5821")
    }

    @Test fun longTextIsNeverACodeMessage() {
        val filler = "Lorem ipsum dolor sit amet, ".repeat(30)
        assertNone("Il tuo codice è 482915. $filler")
        assertEquals("482915", OtpCodeDetector.detect("Il tuo codice è 482915."))
    }

    @Test fun codeShapeCheck() {
        assertTrue(OtpCodeDetector.isPlausibleCode("123456"))
        assertTrue(OtpCodeDetector.isPlausibleCode("A7K9Q2"))
        assertFalse(OtpCodeDetector.isPlausibleCode(null))
        assertFalse(OtpCodeDetector.isPlausibleCode(""))
        assertFalse(OtpCodeDetector.isPlausibleCode("12"))
        assertFalse(OtpCodeDetector.isPlausibleCode("123456789"))
        assertFalse(OtpCodeDetector.isPlausibleCode("12 34 56"))
        assertFalse(OtpCodeDetector.isPlausibleCode("abc<script>"))
    }
}
