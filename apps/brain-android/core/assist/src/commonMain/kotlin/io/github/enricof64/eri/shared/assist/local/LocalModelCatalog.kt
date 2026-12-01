// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.local

import io.github.enricof64.eri.shared.assist.offline.ModelFileSpec

/** Un modello locale proponibile nelle impostazioni («Modello sul telefono»). */
data class LocalModelOption(
    val file: ModelFileSpec,
    val title: String,
    val summary: String,
    val license: String,
    val licenseUrl: String,
    val sourceUrl: String,
    /** RAM indicativa a regime (scheda del modello, S26 Ultra), per l'avviso. */
    val ramHintMb: Int,
    val default: Boolean = false,
)

/**
 * I modelli di litert-community su Hugging Face (verificati il 2026-10-06).
 *
 * URL fissati a una REVISIONE (commit), non a `main`: lo SHA-256 vale per
 * quella revisione, e un aggiornamento del repository non deve far fallire la
 * verifica sui telefoni già in giro. Per aggiornare: nuova revisione, nuovo
 * SHA-256 (campo `lfs.oid` di `GET /api/models/<repo>/tree/<rev>`), nuova dimensione.
 *
 * Si usa la variante generica `.litertlm` (CPU e GPU), non quelle per NPU
 * specifiche (Tensor G5/G6, Snapdragon 8 Elite sm8750): il telefono di prova non è fra
 * quelle con un file dedicato, e la generica gira ovunque.
 *
 * Licenza: Gemma 4 è pubblicata con licenza **Apache-2.0** (scheda di
 * google/gemma-4-E2B-it: `license: apache-2.0`, `license_link`
 * https://ai.google.dev/gemma/docs/gemma_4_license; repository non «gated»),
 * non con i vecchi «Gemma Terms of Use»; la nota si mostra comunque prima del
 * download, come chiede il SPEC.
 */
object LocalModelCatalog {
    private const val E2B_REV = "b3ca0d2f076785a8f4b2219ddbd2bdb99954eae1"
    private const val E4B_REV = "2eee7ac325f20eb8c9ac1d0e972f7c84663062da"

    val GEMMA4_E2B = LocalModelOption(
        file = ModelFileSpec(
            id = "gemma-4-e2b",
            url = "https://huggingface.co/litert-community/gemma-4-E2B-it-litert-lm/resolve/$E2B_REV/gemma-4-E2B-it.litertlm",
            sha256 = "181938105e0eefd105961417e8da75903eacda102c4fce9ce90f50b97139a63c",
            sizeBytes = 2_588_147_712,
            fileName = "gemma-4-E2B-it.litertlm",
        ),
        title = "Gemma 4 E2B",
        summary = "Veloce e leggero: comandi del telefono e risposte brevi. Consigliato.",
        license = "Apache-2.0",
        licenseUrl = "https://ai.google.dev/gemma/docs/gemma_4_license",
        sourceUrl = "https://huggingface.co/litert-community/gemma-4-E2B-it-litert-lm",
        ramHintMb = 1_750,
        default = true,
    )

    val GEMMA4_E4B = LocalModelOption(
        file = ModelFileSpec(
            id = "gemma-4-e4b",
            url = "https://huggingface.co/litert-community/gemma-4-E4B-it-litert-lm/resolve/$E4B_REV/gemma-4-E4B-it.litertlm",
            sha256 = "0b2a8980ce155fd97673d8e820b4d29d9c7d99b8fa6806f425d969b145bd52e0",
            sizeBytes = 3_659_530_240,
            fileName = "gemma-4-E4B-it.litertlm",
        ),
        title = "Gemma 4 E4B",
        summary = "Più capace, più lento e più pesante (circa il doppio della RAM).",
        license = "Apache-2.0",
        licenseUrl = "https://ai.google.dev/gemma/docs/gemma_4_license",
        sourceUrl = "https://huggingface.co/litert-community/gemma-4-E4B-it-litert-lm",
        ramHintMb = 3_200,
    )

    val ALL: List<LocalModelOption> = listOf(GEMMA4_E2B, GEMMA4_E4B)

    fun byId(id: String?): LocalModelOption? = ALL.firstOrNull { it.file.id == id }

    /** Testo dell'avviso di licenza mostrato prima del download. */
    fun licenseNotice(o: LocalModelOption): String =
        "${o.title} è un modello di Google distribuito da litert-community su Hugging Face con licenza ${o.license}. " +
            "Scaricandolo accetti i termini della licenza (${o.licenseUrl}). " +
            "Il file (${o.file.sizeBytes / 1_000_000} MB) resta solo su questo telefono e il modello gira senza rete: " +
            "nessun testo che gli dai esce dal telefono."
}
