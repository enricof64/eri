// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.device

/**
 * Privacy di ciò che il telefono manda al server (notifiche oggi, schermo in
 * P3): app sensibili escluse del tutto, codici numerici mascherati.
 */
object SensitiveApps {
    /** Pacchetti noti (prefisso): banche IT/FR, pagamenti, gestori di password, autenticatori. */
    val PACKAGE_PREFIXES: List<String> = listOf(
        // autenticatori e password
        "com.google.android.apps.authenticator", "com.azure.authenticator", "com.authy.", "org.fedorahosted.freeotp",
        "com.beemdevelopment.aegis", "com.x8bit.bitwarden", "com.onepassword.", "com.agilebits.", "com.lastpass.",
        "com.dashlane", "keepass", "com.kunzisoft.keepass", "proton.android.pass", "com.samsung.android.samsungpass",
        // pagamenti
        "com.paypal.", "com.revolut.", "de.number26.", "com.n26.", "com.satispay.", "com.lydia.", "com.wise.", "com.transferwise.",
        "com.google.android.apps.walletnfcrel", "com.samsung.android.spay",
        // banche (IT/FR)
        "com.intesasanpaolo.", "it.intesasanpaolo.", "com.unicredit.", "eu.unicredit.", "it.bnl.", "it.bancobpm.", "it.poste.",
        "posteitaliane.", "com.latuabancaperandroid", "it.mps.", "it.fineco.", "com.fineco.", "com.mediolanum.", "it.ingdirect.",
        "com.ing.", "fr.creditagricole.", "fr.lcl.", "com.boursorama.", "fr.banquepopulaire.", "fr.caisse", "com.caisseepargne.",
        "net.bnpparibas.", "com.bnpp.", "fr.bnpp.", "mobi.societegenerale.", "com.fortuneo.", "fr.hellobank.", "com.hellobank.",
        "fr.labanquepostale.", "com.cic.", "fr.creditmutuel.", "com.shinemobile",
    )

    /** Parole che, nel pacchetto o nel nome dell'app, la rendono sensibile. */
    private val KEYWORDS = listOf(
        "bank", "banca", "banque", "banco", "authenticator", "authy", "otp", "2fa", "password", "keepass", "bitwarden",
        "1password", "wallet", "paypal",
    )

    fun isSensitive(packageName: String, appLabel: String? = null): Boolean {
        val p = packageName.lowercase()
        if (PACKAGE_PREFIXES.any { p.startsWith(it) || p.contains(".$it") }) return true
        val label = appLabel?.let { NameText.normalize(it) } ?: ""
        return KEYWORDS.any { k -> p.contains(k) || label.split(' ').any { it == k || it.startsWith(k) } }
    }
}

object Redaction {
    const val MASK = "••••"

    // 4–8 cifre di fila, non attaccate ad altre cifre, né a +.,/ (importi, date,
    // numeri di telefono) né a «cifra:»/«cifra-» (orari, date con i trattini).
    // «G-123456» e «codice:5521» sì.
    private val CODE = Regex("(?<![\\d+.,/]|\\d[:-])\\d{4,8}(?!\\d)(?![:.,/-]\\d)")
    // «123 456», «1234-5678»: i codici scritti in due blocchi.
    private val SPLIT_CODE = Regex("(?<![\\d+.,/]|\\d[ :-])\\d{3,4}[ -]\\d{3,4}(?!\\d)(?![ :.,/-]\\d)")

    /** Maschera i codici da 4 a 8 cifre (OTP, PIN, codici di verifica). */
    fun redactCodes(text: String): String = CODE.replace(SPLIT_CODE.replace(text, MASK), MASK)
}
