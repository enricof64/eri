// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.share

/**
 * «Condividi con ERI» (2026-10-07): logica del foglio di condivisione, senza
 * Android. L'Activity legge l'Intent (`ACTION_SEND` / `ACTION_SEND_MULTIPLE`)
 * e passa qui nomi, tipi e dimensioni; qui si decide che cosa parte, che cosa
 * si scarta (troppo grande, troppi file) e che cosa vede ERI.
 */

/** Un elemento condiviso, come lo descrive la piattaforma (content:// + OpenableColumns). */
data class SharedItemInfo(
    val uri: String,
    val name: String?,
    val mime: String?,
    val size: Long?,
)

/** Quel che porta l'Intent di condivisione. */
data class ShareInput(
    val action: String,
    val type: String?,
    val text: String?,
    val subject: String?,
    val items: List<SharedItemInfo>,
    /** SPEC §165: the sharing app's label (Activity referrer), best effort; null = unknown. */
    val from: String? = null,
)

enum class FileKind { IMAGE, PDF, TEXT, OTHER }

data class ShareFile(
    val uri: String,
    val name: String,
    val mime: String,
    val size: Long?,
    val kind: FileKind,
)

data class Rejected(val name: String, val reason: String)

/** Esito della lettura dell'Intent: testo/link condivisi, file da mandare, file scartati. */
data class SharePayload(
    val text: String? = null,
    val url: String? = null,
    val subject: String? = null,
    val files: List<ShareFile> = emptyList(),
    val rejected: List<Rejected> = emptyList(),
    /** SPEC §165: the sharing app's label, cleaned ([ShareParser.cleanFrom]). */
    val from: String? = null,
) {
    val isEmpty: Boolean get() = text.isNullOrBlank() && files.isEmpty()
    val hasFiles: Boolean get() = files.isNotEmpty()
    val totalBytes: Long get() = files.sumOf { it.size ?: 0L }
}

/** I limiti stanno anche sul server (FILE_MAX_BYTES, FILE_MAX_COUNT): qui si avvisa prima. */
object ShareLimits {
    const val MAX_FILE_BYTES: Long = 50L * 1024 * 1024
    const val MAX_TOTAL_BYTES: Long = 50L * 1024 * 1024
    const val MAX_FILES = 5
    /** Testo condiviso che entra nel messaggio (il server accetta 8.000 caratteri in tutto). */
    const val MAX_SHARED_TEXT = 6000
}

object ShareParser {
    const val ACTION_SEND = "android.intent.action.SEND"
    const val ACTION_SEND_MULTIPLE = "android.intent.action.SEND_MULTIPLE"

    private val URL = Regex("""https?://[^\s<>"']+""", RegexOption.IGNORE_CASE)

    fun parse(input: ShareInput): SharePayload {
        if (input.action != ACTION_SEND && input.action != ACTION_SEND_MULTIPLE) return SharePayload()
        val text = input.text?.trim()?.takeIf { it.isNotEmpty() }
        val url = text?.let { URL.find(it)?.value?.trimEnd('.', ',', ')', ';') }
        val files = mutableListOf<ShareFile>()
        val rejected = mutableListOf<Rejected>()
        var total = 0L
        val seen = HashSet<String>()
        for (item in input.items) {
            if (!seen.add(item.uri)) continue
            val name = displayName(item, files.size + rejected.size + 1)
            val mime = (item.mime ?: input.type)?.lowercase()?.takeIf { '/' in it && '*' !in it }
                ?: guessMime(name)
            val size = item.size?.takeIf { it >= 0 }
            when {
                files.size >= ShareLimits.MAX_FILES ->
                    rejected += Rejected(name, "al massimo ${ShareLimits.MAX_FILES} file per volta")
                size != null && size > ShareLimits.MAX_FILE_BYTES ->
                    rejected += Rejected(name, "troppo grande (${humanSize(size)}, massimo ${humanSize(ShareLimits.MAX_FILE_BYTES)})")
                size != null && total + size > ShareLimits.MAX_TOTAL_BYTES ->
                    rejected += Rejected(name, "supera il totale di ${humanSize(ShareLimits.MAX_TOTAL_BYTES)}")
                size == 0L -> rejected += Rejected(name, "file vuoto")
                else -> {
                    files += ShareFile(item.uri, name, mime, size, kindOf(mime, name))
                    total += size ?: 0L
                }
            }
        }
        return SharePayload(
            text = text,
            url = url,
            subject = input.subject?.trim()?.takeIf { it.isNotEmpty() && it != text },
            files = files,
            rejected = rejected,
            from = cleanFrom(input.from),
        )
    }

    /** The sharing app's label for the server: one line, printable, at most [FROM_MAX] characters. */
    fun cleanFrom(raw: String?): String? =
        raw?.replace(Regex("""[\u0000-\u001f\u007f\[\]]"""), " ")?.split(Regex("\\s+"))?.filter { it.isNotEmpty() }
            ?.joinToString(" ")?.take(FROM_MAX)?.trim()?.takeIf { it.isNotEmpty() }

    const val FROM_MAX = 60

    /** Nome sicuro da mostrare e da mandare: solo l'ultima parte, niente separatori. */
    fun displayName(item: SharedItemInfo, index: Int): String {
        val raw = item.name?.substringAfterLast('/')?.substringAfterLast('\\')?.trim()
            ?.replace(Regex("""[\u0000-\u001f\u007f"]"""), "_")?.trim('.', ' ')
        if (!raw.isNullOrEmpty()) return raw.take(120)
        val ext = extFor(item.mime)
        return "condiviso-$index" + (ext?.let { ".$it" } ?: "")
    }

    fun kindOf(mime: String, name: String): FileKind = when {
        mime.startsWith("image/") -> FileKind.IMAGE
        mime == "application/pdf" || name.endsWith(".pdf", true) -> FileKind.PDF
        mime.startsWith("text/") || mime == "application/json" -> FileKind.TEXT
        else -> FileKind.OTHER
    }

    fun guessMime(name: String): String = when (name.substringAfterLast('.', "").lowercase()) {
        "pdf" -> "application/pdf"
        "jpg", "jpeg" -> "image/jpeg"
        "png" -> "image/png"
        "webp" -> "image/webp"
        "heic" -> "image/heic"
        "txt", "log" -> "text/plain"
        "md" -> "text/markdown"
        "csv" -> "text/csv"
        "json" -> "application/json"
        "docx" -> "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        "xlsx" -> "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        else -> "application/octet-stream"
    }

    private fun extFor(mime: String?): String? = when (mime?.lowercase()) {
        "application/pdf" -> "pdf"
        "image/jpeg" -> "jpg"
        "image/png" -> "png"
        "image/webp" -> "webp"
        "text/plain" -> "txt"
        else -> null
    }
}

/** Le scorciatoie del foglio: toccarne una scrive la frase nel campo. */
data class ShareChip(val label: String, val text: String, val needsFile: Boolean, val needsMore: Boolean = false)

object ShareChips {
    val all: List<ShareChip> = listOf(
        ShareChip("Paperless", "Aggiungilo a Paperless", needsFile = true),
        // la cartella la completa l'utente: il cursore resta in fondo
        ShareChip("Nextcloud…", "Mettilo in Nextcloud nella cartella ", needsFile = true, needsMore = true),
        ShareChip("Ricordatelo", "Ricordatelo", needsFile = false),
        ShareChip("Riassumilo", "Riassumilo", needsFile = false),
        ShareChip("Diario", "Salva nel diario", needsFile = false),
    )

    fun forPayload(p: SharePayload): List<ShareChip> = all.filter { !it.needsFile || p.hasFiles }

    /** Testo del campo dopo il tocco su [chip]: sostituisce un'altra scorciatoia, non la frase dell'utente. */
    fun apply(current: String, chip: ShareChip): String {
        val t = current.trim()
        if (t.isEmpty() || all.any { t == it.text.trim() }) return chip.text
        return "${t.trimEnd('.')}. ${chip.text}"
    }
}

object ShareMessage {
    /**
     * Il testo del turno: la frase dell'utente più quel che è stato condiviso
     * come TESTO (un link, un paragrafo). I file viaggiano a parte (multipart).
     * Vuoto con soli file = il server chiede lui che cosa farne.
     */
    fun compose(userText: String, p: SharePayload): String {
        val ask = userText.trim()
        val shared = p.text?.let { t ->
            val clipped = if (t.length > ShareLimits.MAX_SHARED_TEXT) t.take(ShareLimits.MAX_SHARED_TEXT) + "…" else t
            val head = p.subject?.let { "«$it» — " } ?: ""
            "Condiviso da un'altra app: $head$clipped"
        }
        return listOfNotNull(ask.ifEmpty { null }, shared).joinToString("\n\n")
    }

    /** SPEC §165: the turn's share mark (the server answers «what it is · cause · what I do»). */
    fun mark(p: SharePayload): io.github.enricof64.eri.shared.model.TurnShare =
        io.github.enricof64.eri.shared.model.TurnShare(from = p.from)

    /** Sotto-titolo della scheda: «2 file · 3,4 MB» o «link» o «testo». */
    fun summary(p: SharePayload): String = when {
        p.files.isNotEmpty() -> {
            val n = p.files.size
            val size = p.files.mapNotNull { it.size }.takeIf { it.size == n }?.sum()
            (if (n == 1) "1 file" else "$n file") + (size?.let { " · ${humanSize(it)}" } ?: "")
        }
        p.url != null && p.text?.trim() == p.url -> "link"
        p.text != null -> "testo"
        else -> "niente da condividere"
    }
}

fun humanSize(bytes: Long): String = when {
    bytes < 1024 -> "$bytes B"
    bytes < 1024L * 1024 -> "${(bytes + 512) / 1024} KB"
    else -> {
        val tenths = (bytes * 10 + 512L * 1024) / (1024L * 1024)
        "${tenths / 10},${tenths % 10} MB"
    }
}

/** Un file pronto per il server: byte già letti (al massimo [ShareLimits.MAX_FILE_BYTES]). */
class FileUpload(val name: String, val mime: String, val bytes: ByteArray) {
    override fun toString() = "FileUpload($name, $mime, ${bytes.size} B)"
}
