package io.github.enricof64.eri.share

import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.OpenableColumns
import android.util.Log
import android.util.Size
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.Send
import androidx.compose.material.icons.rounded.Description
import androidx.compose.material.icons.rounded.Image
import androidx.compose.material.icons.rounded.Link
import androidx.compose.material.icons.rounded.PictureAsPdf
import androidx.compose.material3.AssistChip
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledIconButton
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.ViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.AppContainer
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.assist.AssistTextSession
import io.github.enricof64.eri.shared.model.AssistContext
import io.github.enricof64.eri.shared.model.ServerConfirm
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.share.FileKind
import io.github.enricof64.eri.shared.share.FileUpload
import io.github.enricof64.eri.shared.share.ShareChips
import io.github.enricof64.eri.shared.share.ShareFile
import io.github.enricof64.eri.shared.share.ShareInput
import io.github.enricof64.eri.shared.share.ShareLimits
import io.github.enricof64.eri.shared.share.ShareMessage
import io.github.enricof64.eri.shared.share.ShareParser
import io.github.enricof64.eri.shared.share.SharePayload
import io.github.enricof64.eri.shared.share.SharedItemInfo
import io.github.enricof64.eri.shared.share.humanSize
import io.github.enricof64.eri.ui.humanMessage
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.BrainAppTheme
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.IOException
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter

/**
 * «Condividi con ERI» (2026-10-07): bersaglio di `ACTION_SEND` /
 * `ACTION_SEND_MULTIPLE` per testo, link, immagini, PDF e file qualunque.
 *
 * Un foglio compatto sopra l'app da cui si condivide: anteprima (nome,
 * dimensione, miniatura), una frase con le scorciatoie («Aggiungilo a
 * Paperless», «Mettilo in Nextcloud…», «Ricordatelo», «Riassumilo», «Salva nel
 * diario») e la risposta di ERI qui stesso. È un turno normale di ERI (REST
 * `/v1/assist`, multipart `file`): le serrature (ordine esplicito, conferma,
 * permessi del profilo) stanno sul server. Se il server chiede conferma, il
 * foglio mostra «Sì, procedi» / «No».
 *
 * I byte si leggono solo al tocco su «Invia», mentre l'Activity è viva (il
 * permesso di lettura dell'URI vale finché c'è lei), e non si salvano mai.
 */
class ShareActivity : ComponentActivity() {

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val input = readIntent(intent)
        setContent {
            BrainAppTheme(systemBars = false) {
                val vm = viewModel { ShareViewModel(container, applicationContext, input) }
                ShareSheet(vm, onClose = { finish() })
            }
        }
    }

    private fun readIntent(intent: Intent?): ShareInput {
        val action = intent?.action ?: ""
        val uris = buildList {
            if (action == Intent.ACTION_SEND) intent?.streamExtra()?.let(::add)
            if (action == Intent.ACTION_SEND_MULTIPLE) intent?.streamExtras()?.let(::addAll)
            // alcune app mettono i file solo nel ClipData
            if (isEmpty()) intent?.clipData?.let { c -> for (i in 0 until c.itemCount) c.getItemAt(i).uri?.let(::add) }
        }.filter {
            // solo content:// di ALTRE app: niente file:// (aprirebbe percorsi privati
            // dell'app, token compresi) né il nostro FileProvider
            it.scheme == "content" && it.authority?.startsWith(packageName) != true
        }
        val items = uris.map { describe(it) }
        return ShareInput(
            action = action,
            type = intent?.type,
            text = intent?.getCharSequenceExtra(Intent.EXTRA_TEXT)?.toString(),
            subject = intent?.getStringExtra(Intent.EXTRA_SUBJECT),
            items = items,
            from = referrerLabel(),
        )
    }

    /** SPEC §165: the label of the app that shared (Activity referrer), best effort; never our own. */
    private fun referrerLabel(): String? = runCatching {
        val pkg = referrer?.takeIf { it.scheme == "android-app" }?.host
        if (pkg.isNullOrEmpty() || pkg == packageName) null
        else {
            val info = if (Build.VERSION.SDK_INT >= 33) packageManager.getApplicationInfo(pkg, PackageManager.ApplicationInfoFlags.of(0))
            else @Suppress("DEPRECATION") packageManager.getApplicationInfo(pkg, 0)
            packageManager.getApplicationLabel(info).toString()
        }
    }.getOrNull()

    private fun describe(uri: Uri): SharedItemInfo {
        var name: String? = null
        var size: Long? = null
        runCatching {
            contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE), null, null, null)?.use { c ->
                if (c.moveToFirst()) {
                    c.getColumnIndex(OpenableColumns.DISPLAY_NAME).takeIf { it >= 0 && !c.isNull(it) }?.let { name = c.getString(it) }
                    c.getColumnIndex(OpenableColumns.SIZE).takeIf { it >= 0 && !c.isNull(it) }?.let { size = c.getLong(it) }
                }
            }
        }.onFailure { Log.w(TAG, "metadati non leggibili: ${it.javaClass.simpleName}") }
        return SharedItemInfo(uri.toString(), name ?: uri.lastPathSegment, runCatching { contentResolver.getType(uri) }.getOrNull(), size)
    }

    @Suppress("DEPRECATION")
    private fun Intent.streamExtra(): Uri? =
        if (Build.VERSION.SDK_INT >= 33) getParcelableExtra(Intent.EXTRA_STREAM, Uri::class.java)
        else getParcelableExtra(Intent.EXTRA_STREAM) as? Uri

    @Suppress("DEPRECATION")
    private fun Intent.streamExtras(): List<Uri>? =
        if (Build.VERSION.SDK_INT >= 33) getParcelableArrayListExtra(Intent.EXTRA_STREAM, Uri::class.java)
        else getParcelableArrayListExtra<Uri>(Intent.EXTRA_STREAM)

    companion object {
        const val TAG = "BrainShare"
    }
}

/** Un messaggio nel foglio: la frase dell'utente o la risposta di ERI. */
data class ShareLine(val fromUser: Boolean, val text: String, val isError: Boolean = false)

data class ShareUi(
    val payload: SharePayload,
    val profileName: String?,
    val thumbs: Map<String, Bitmap> = emptyMap(),
    val lines: List<ShareLine> = emptyList(),
    val sending: Boolean = false,
    val confirm: ServerConfirm? = null,
    /** Il primo turno (quello coi file) è partito: dopo si conversa solo a testo. */
    val sent: Boolean = false,
)

class ShareViewModel(
    private val app: AppContainer,
    private val appContext: Context,
    input: ShareInput,
) : ViewModel() {
    private val payload = ShareParser.parse(input)
    private val _state = MutableStateFlow(ShareUi(payload, app.profiles.state.value.active?.name))
    val state: StateFlow<ShareUi> = _state.asStateFlow()
    private var session: AssistTextSession? = null

    init {
        viewModelScope.launch(Dispatchers.IO) {
            val thumbs = payload.files.filter { it.kind == FileKind.IMAGE || it.kind == FileKind.PDF }.mapNotNull { f ->
                runCatching { f.uri to appContext.contentResolver.loadThumbnail(Uri.parse(f.uri), Size(160, 160), null) }.getOrNull()
            }.toMap()
            if (thumbs.isNotEmpty()) _state.update { it.copy(thumbs = thumbs) }
        }
    }

    fun send(userText: String) {
        val s = _state.value
        if (s.sending) return
        if (app.profiles.state.value.active == null) {
            _state.update { it.copy(lines = it.lines + ShareLine(false, "Nessun profilo: apri ERI Brain e collega un profilo.", true)) }
            return
        }
        val first = !s.sent
        val text = if (first) ShareMessage.compose(userText, payload) else userText.trim()
        if (text.isEmpty() && !(first && payload.hasFiles)) return
        val shown = userText.trim().ifEmpty { if (first) "(condiviso senza istruzioni)" else "" }
        _state.update { it.copy(lines = it.lines + ShareLine(true, shown), sending = true, confirm = null, sent = true) }
        viewModelScope.launch {
            val line = try {
                val files = if (first) withContext(Dispatchers.IO) { readFiles(payload.files) } else emptyList()
                val sess = session ?: AssistTextSession(app.repository.api()).also { session = it }
                // SPEC §165: the first turn is the share (the server handles it, not describes it)
                val turn = sess.send(text, context(share = first), files = files)
                _state.update { it.copy(confirm = turn.confirm) }
                ShareLine(false, turn.text.ifBlank { "(risposta vuota)" })
            } catch (e: BrainApiException) {
                ShareLine(false, e.humanMessage(), isError = true)
            } catch (e: IOException) {
                ShareLine(false, "File non leggibile: ${e.message}", isError = true)
            } catch (e: Exception) {
                if (e is kotlinx.coroutines.CancellationException) throw e
                ShareLine(false, "Errore inatteso: ${e.message}", isError = true)
            }
            _state.update { it.copy(lines = it.lines + line, sending = false) }
        }
    }

    /** Legge i byte (al massimo [ShareLimits.MAX_FILE_BYTES] per file): oltre, errore chiaro. */
    private fun readFiles(files: List<ShareFile>): List<FileUpload> = files.map { f ->
        val bytes = appContext.contentResolver.openInputStream(Uri.parse(f.uri))?.use { inp ->
            val out = java.io.ByteArrayOutputStream()
            val buf = ByteArray(64 * 1024)
            var total = 0L
            while (true) {
                val n = inp.read(buf)
                if (n < 0) break
                total += n
                if (total > ShareLimits.MAX_FILE_BYTES) throw IOException("«${f.name}» supera ${humanSize(ShareLimits.MAX_FILE_BYTES)}")
                out.write(buf, 0, n)
            }
            out.toByteArray()
        } ?: throw IOException("«${f.name}» non si apre")
        FileUpload(f.name, f.mime, bytes)
    }

    private fun context(share: Boolean = false) = AssistContext(
        foregroundApp = appContext.packageName,
        localTime = OffsetDateTime.now().format(DateTimeFormatter.ISO_OFFSET_DATE_TIME),
        timezone = ZoneId.systemDefault().id,
        share = if (share) ShareMessage.mark(payload) else null,
    )
}

@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
private fun ShareSheet(vm: ShareViewModel, onClose: () -> Unit) {
    val s by vm.state.collectAsStateWithLifecycle()
    val sheet = rememberModalBottomSheetState(skipPartiallyExpanded = true)
    var field by remember { mutableStateOf(TextFieldValue("")) }
    val p = s.payload

    ModalBottomSheet(onDismissRequest = onClose, sheetState = sheet, containerColor = MaterialTheme.colorScheme.surfaceContainerLow) {
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).navigationBarsPadding().imePadding()
                .padding(horizontal = Space.xl).padding(bottom = Space.lg),
        ) {
            Text("Condividi con ERI", style = MaterialTheme.typography.titleLarge)
            Text(
                listOfNotNull(ShareMessage.summary(p), s.profileName?.let { "profilo $it" }).joinToString(" · "),
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Spacer(Modifier.height(Space.md))

            if (p.isEmpty) {
                Text("Niente da condividere: l'app non ha passato né testo né file leggibili.", color = BrainTheme.colors.rose)
                TextButton(onClick = onClose) { Text("Chiudi") }
                return@Column
            }
            p.files.forEach { f -> FileRow(f, s.thumbs[f.uri]) }
            p.rejected.forEach { r ->
                Text("Escluso «${r.name}»: ${r.reason}", style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.rose,
                    modifier = Modifier.padding(vertical = 2.dp))
            }
            p.text?.let { t ->
                Surface(color = MaterialTheme.colorScheme.surfaceContainer, shape = MaterialTheme.shapes.medium,
                    modifier = Modifier.fillMaxWidth().padding(vertical = Space.xs)) {
                    Row(Modifier.padding(Space.md), verticalAlignment = Alignment.Top) {
                        Icon(if (p.url != null) Icons.Rounded.Link else Icons.Rounded.Description, null, tint = BrainTheme.colors.t2)
                        Spacer(Modifier.width(Space.sm))
                        Text(t, maxLines = 4, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodyMedium)
                    }
                }
            }

            // conversazione nel foglio
            s.lines.forEach { l ->
                Text(
                    l.text,
                    color = when { l.isError -> BrainTheme.colors.rose; l.fromUser -> MaterialTheme.colorScheme.onSurfaceVariant; else -> MaterialTheme.colorScheme.onSurface },
                    style = if (l.fromUser) MaterialTheme.typography.bodySmall else MaterialTheme.typography.bodyLarge,
                    modifier = Modifier.padding(top = Space.sm),
                )
            }
            if (s.sending) LinearProgressIndicator(Modifier.fillMaxWidth().padding(top = Space.md))

            s.confirm?.let { c ->
                Spacer(Modifier.height(Space.md))
                Surface(color = BrainTheme.colors.amberContainer, shape = MaterialTheme.shapes.large, modifier = Modifier.fillMaxWidth()) {
                    Column(Modifier.padding(Space.lg)) {
                        Text(c.text.ifBlank { "Procedo?" }, style = MaterialTheme.typography.bodyMedium)
                        Spacer(Modifier.height(Space.sm))
                        Row(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                            Button(onClick = { vm.send("sì") }, enabled = !s.sending) { Text("Sì, procedi") }
                            OutlinedButton(onClick = { vm.send("no, annulla") }, enabled = !s.sending) { Text("No") }
                        }
                    }
                }
            }

            Spacer(Modifier.height(Space.md))
            if (!s.sent) {
                FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                    ShareChips.forPayload(p).forEach { chip ->
                        AssistChip(onClick = {
                            val t = ShareChips.apply(field.text, chip)
                            // riempie il campo (cursore in fondo: «Nextcloud…» aspetta la cartella);
                            // parte solo col tasto Invia
                            field = TextFieldValue(t, TextRange(t.length))
                        }, label = { Text(chip.label) })
                    }
                }
            }
            Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth().padding(top = Space.sm)) {
                OutlinedTextField(
                    value = field, onValueChange = { field = it }, modifier = Modifier.weight(1f),
                    placeholder = { Text(if (s.sent) "Rispondi a ERI…" else "Che cosa ne faccio?") },
                    maxLines = 4, enabled = !s.sending,
                )
                Spacer(Modifier.width(Space.sm))
                FilledIconButton(
                    onClick = { vm.send(field.text); field = TextFieldValue("") },
                    enabled = !s.sending && (field.text.isNotBlank() || (!s.sent && p.hasFiles)),
                ) { Icon(Icons.AutoMirrored.Rounded.Send, "Invia") }
            }
            if (s.sent && !s.sending) {
                TextButton(onClick = onClose, modifier = Modifier.align(Alignment.End)) { Text("Fatto") }
            }
        }
    }
}

@Composable
private fun FileRow(f: ShareFile, thumb: Bitmap?) {
    Row(Modifier.fillMaxWidth().padding(vertical = Space.xs), verticalAlignment = Alignment.CenterVertically) {
        Box(
            Modifier.size(44.dp).clip(RoundedCornerShape(10.dp)).background(MaterialTheme.colorScheme.surfaceContainerHigh),
            contentAlignment = Alignment.Center,
        ) {
            if (thumb != null) {
                Image(thumb.asImageBitmap(), null, contentScale = ContentScale.Crop, modifier = Modifier.size(44.dp))
            } else {
                Icon(
                    when (f.kind) { FileKind.IMAGE -> Icons.Rounded.Image; FileKind.PDF -> Icons.Rounded.PictureAsPdf; else -> Icons.Rounded.Description },
                    null, tint = BrainTheme.colors.t2,
                )
            }
        }
        Spacer(Modifier.width(Space.md))
        Column(Modifier.weight(1f)) {
            Text(f.name, maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodyMedium)
            Text(
                listOfNotNull(f.size?.let { humanSize(it) }, f.mime).joinToString(" · "),
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 1, overflow = TextOverflow.Ellipsis,
            )
        }
    }
}
