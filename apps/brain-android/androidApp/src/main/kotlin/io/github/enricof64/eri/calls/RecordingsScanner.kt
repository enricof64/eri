// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.calls

import android.content.Context
import android.net.Uri
import androidx.core.net.toUri
import android.provider.DocumentsContract
import android.util.Log
import io.github.enricof64.eri.shared.calls.RecordingFile
import io.github.enricof64.eri.shared.calls.RecordingName
import io.github.enricof64.eri.shared.calls.UploadLedger
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.CancellationException

/**
 * P7b — importatore delle registrazioni di ShizuCallRecorder.
 *
 * L'app NON registra: legge la cartella scelta dall'utente (SAF, permesso
 * persistente, niente MANAGE_EXTERNAL_STORAGE), riconosce i file dal nome
 * (RecordingName), li manda a `POST /v1/calls` e se li segna per nome
 * (UploadLedger). Il server deduplica comunque per nome.
 */
object RecordingsScanner {
    /** Un file appena toccato può essere ancora in scrittura. */
    private const val SETTLE_MS = 15_000L
    private const val MAX_BYTES = 200L * 1024 * 1024

    data class Outcome(
        val found: Int = 0,
        val uploaded: Int = 0,
        val skipped: Int = 0,
        val failed: Int = 0,
        /** Errore di rete/server: riprovare più tardi. */
        val retry: Boolean = false,
        val message: String,
    )

    private data class Doc(val uri: Uri, val name: String, val modified: Long, val size: Long)

    private fun list(context: Context, tree: Uri): List<Doc> {
        val children = DocumentsContract.buildChildDocumentsUriUsingTree(tree, DocumentsContract.getTreeDocumentId(tree))
        val cols = arrayOf(
            DocumentsContract.Document.COLUMN_DOCUMENT_ID, DocumentsContract.Document.COLUMN_DISPLAY_NAME,
            DocumentsContract.Document.COLUMN_LAST_MODIFIED, DocumentsContract.Document.COLUMN_SIZE,
        )
        val out = mutableListOf<Doc>()
        context.contentResolver.query(children, cols, null, null, null)?.use { c ->
            while (c.moveToNext()) {
                val id = c.getString(0) ?: continue
                out += Doc(DocumentsContract.buildDocumentUriUsingTree(tree, id), c.getString(1) ?: continue,
                    if (c.isNull(2)) 0L else c.getLong(2), if (c.isNull(3)) -1L else c.getLong(3))
            }
        }
        return out
    }

    suspend fun scan(context: Context): Outcome {
        val s = CallSettings.get(context)
        val treeStr = s.treeUri ?: return Outcome(message = "Cartella delle registrazioni non scelta")
        val tree = treeStr.toUri()
        val docs = try {
            list(context, tree)
        } catch (e: SecurityException) {
            return Outcome(message = "Permesso sulla cartella perso: sceglila di nuovo")
        } catch (e: Exception) {
            return Outcome(message = "Cartella illeggibile: ${e.message}")
        }
        val recs: List<Pair<Doc, RecordingFile>> = docs.mapNotNull { d -> RecordingName.parse(d.name)?.let { d to it } }
        recs.maxOfOrNull { it.second.epochMillis }?.let { if (it > s.newestRecordingMillis) s.newestRecordingMillis = it }
        val ledger = UploadLedger(s.ledgerStorage)
        val pending = recs.filter { !ledger.contains(it.first.name) }.sortedBy { it.second.epochMillis }
        if (pending.isEmpty()) return Outcome(found = recs.size, message = "Nessuna registrazione nuova (${recs.size} nella cartella)")
        // The profile is captured once: every upload of this scan goes to it.
        val owner = CallsCore.profile(context)
            ?: return Outcome(found = recs.size, message = "Nessun profilo scelto per le chiamate: riaccendi l'import da Profili")
        val api = CallsCore.apiFor(context, owner) ?: return Outcome(found = recs.size, retry = true, message = "Nessun profilo con token")
        val index = CallsCore.index(context, owner.id)
        val now = System.currentTimeMillis()
        var up = 0; var skip = 0; var fail = 0
        for ((doc, rec) in pending) {
            if (doc.modified > now - SETTLE_MS) { skip++; continue }   // ancora in scrittura: al prossimo giro
            if (index.isExcluded(rec.number)) {
                // contatto escluso: l'audio non lascia il telefono
                ledger.mark(doc.name); skip++
                Log.i(CallsCore.TAG, "registrazione saltata (contatto escluso): ${doc.name}")
                continue
            }
            if (doc.size > MAX_BYTES) { ledger.mark(doc.name); skip++; continue }
            try {
                val bytes = context.contentResolver.openInputStream(doc.uri)?.use { it.readBytes() }
                    ?: throw IllegalStateException("file illeggibile")
                if (bytes.isEmpty()) { skip++; continue }
                val r = api.uploadCall(bytes, doc.name, rec.mime, rec.direction.wire, rec.number, rec.timestamp)
                ledger.mark(doc.name)
                up++
                Log.i(CallsCore.TAG, "registrazione caricata: ${doc.name} → ${r.id} ${r.status}${if (r.duplicate) " (già presente)" else ""}")
            } catch (e: CancellationException) {
                throw e
            } catch (e: BrainApiException) {
                fail++
                Log.w(CallsCore.TAG, "upload fallito ${doc.name}: ${e.status} ${e.code} ${e.message}")
                when {
                    e.isNetwork || e.status >= 500 || e.status == 429 || e.isAuth ->
                        return Outcome(recs.size, up, skip, fail, retry = true, message = "Server non raggiungibile: riprovo più tardi")
                    // 4xx definitivo (formato rifiutato, troppo grande): non si ritenta all'infinito
                    else -> ledger.mark(doc.name)
                }
            } catch (e: Exception) {
                fail++
                Log.w(CallsCore.TAG, "lettura fallita ${doc.name}: ${e.message}")
            }
        }
        return Outcome(recs.size, up, skip, fail, message = buildString {
            append(if (up == 1) "1 registrazione caricata" else "$up registrazioni caricate")
            if (skip > 0) append(", $skip saltate")
            if (fail > 0) append(", $fail non riuscite")
        })
    }
}
