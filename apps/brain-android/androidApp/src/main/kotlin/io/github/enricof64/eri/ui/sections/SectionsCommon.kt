package io.github.enricof64.eri.ui.sections

import androidx.compose.ui.res.stringResource
import io.github.enricof64.eri.ui.AppText
import io.github.enricof64.eri.R
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.components.BrainChip
import androidx.compose.foundation.border
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.ui.unit.sp
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.graphics.BitmapFactory
import android.net.Uri
import android.widget.Toast
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.BrokenImage
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.CloudOff
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material.icons.rounded.Inbox
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FilterChipDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.VerticalDivider
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.AppContainer
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.sections.SectionsRepository
import io.github.enricof64.eri.ui.components.ErrorState
import io.github.enricof64.eri.ui.components.SkeletonLine
import io.github.enricof64.eri.ui.components.shimmer
import io.github.enricof64.eri.ui.humanMessage
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.drop
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

// ── Dipendenze ──────────────────────────────────────────────────────────────

/** Il repository delle sezioni, uno per AppContainer (senza toccare il contenitore). */
private var sectionsCache: Pair<AppContainer, SectionsRepository>? = null
val AppContainer.sections: SectionsRepository
    get() = sectionsCache?.takeIf { it.first === this }?.second
        ?: SectionsRepository(profiles, http).also { sectionsCache = this to it }

// ── Stato di caricamento ────────────────────────────────────────────────────

sealed interface Load<out T> {
    data object Loading : Load<Nothing>
    data class Ok<T>(val data: T, val refreshing: Boolean = false) : Load<T>
    data class Err(val title: String, val message: String, val auth: Boolean = false) : Load<Nothing>
}

fun Throwable.toErr(title: String): Load.Err = when (this) {
    is BrainApiException -> Load.Err(if (isAuth) AppText.s(R.string.today_access_denied) else title, humanMessage(), isAuth)
    else -> Load.Err(title, message ?: this::class.simpleName ?: AppText.s(R.string.error_generic))
}

/** Messaggio breve per un'azione fallita (snackbar/toast). */
fun Throwable.short(): String = (this as? BrainApiException)?.humanMessage() ?: (message ?: AppText.s(R.string.error_generic))

/**
 * Base dei ViewModel di sezione: ricarica quando cambia il profilo attivo,
 * e offre `guard` per le azioni (errori → messaggio, non crash).
 */
abstract class SectionViewModel(protected val app: AppContainer) : ViewModel() {
    protected val repo: SectionsRepository get() = app.sections

    init {
        viewModelScope.launch {
            // a new profile: the data is another person's (SPEC §131: no active space to follow)
            app.profiles.state.map { it.active?.id }.distinctUntilChanged().drop(1).collect { onProfileChanged() }
        }
    }

    protected open fun onProfileChanged() {}

    protected fun guard(onError: (String) -> Unit, block: suspend () -> Unit) {
        viewModelScope.launch {
            try { block() } catch (e: CancellationException) { throw e } catch (e: Exception) { onError(e.short()) }
        }
    }
}

// ── Layout ──────────────────────────────────────────────────────────────────

/** Soglia oltre la quale elenco e dettaglio stanno affiancati (pieghevole aperto in orizzontale). */
val ListDetailBreakpoint: Dp = 840.dp

/**
 * Elenco + dettaglio. Largo: affiancati (elenco a sinistra, ~38%). Stretto: o
 * l'uno o l'altro, il dettaglio sopra l'elenco con il tasto Indietro.
 */
@Composable
fun ListDetail(
    hasSelection: Boolean,
    onCloseDetail: () -> Unit,
    list: @Composable (wide: Boolean) -> Unit,
    detail: @Composable (wide: Boolean) -> Unit,
    emptyDetail: @Composable () -> Unit = { EmptyHint(Icons.Rounded.Inbox, stringResource(R.string.select_item)) },
) {
    BoxWithConstraints(Modifier.fillMaxSize()) {
        if (maxWidth >= ListDetailBreakpoint) {
            Row(Modifier.fillMaxSize()) {
                Box(Modifier.weight(0.4f).fillMaxHeight()) { list(true) }
                VerticalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                Surface(color = MaterialTheme.colorScheme.surfaceContainerLowest, modifier = Modifier.weight(0.6f).fillMaxHeight()) {
                    if (hasSelection) detail(true) else emptyDetail()
                }
            }
        } else {
            androidx.activity.compose.BackHandler(enabled = hasSelection, onBack = onCloseDetail)
            AnimatedContent(hasSelection, transitionSpec = { fadeIn() togetherWith fadeOut() }, label = "ld") { sel ->
                if (sel) detail(false) else list(false)
            }
        }
    }
}

/**
 * Intestazione di sezione (redesign v1): titolo grande 600 30 + sottotitolo
 * t2 13.5, azioni a destra.
 */
@Composable
fun SectionHeader(title: String, subtitle: String? = null, trailing: (@Composable () -> Unit)? = null) {
    val c = BrainTheme.colors
    Row(
        Modifier.fillMaxWidth().padding(start = 20.dp, end = 12.dp, top = 6.dp, bottom = 16.dp),
        verticalAlignment = Alignment.Bottom,
    ) {
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Text(title, style = BrainType.screenTitle, color = c.t1)
            subtitle?.let { Text(it, style = BrainType.bodySmall.copy(fontSize = 13.5.sp), color = c.t2) }
        }
        trailing?.invoke()
    }
}

/** Barra del dettaglio sullo schermo stretto: Indietro + titolo + azioni. */
@Composable
fun DetailTopBar(title: String, wide: Boolean, onBack: () -> Unit, actions: @Composable () -> Unit = {}) {
    val c = BrainTheme.colors
    Row(
        Modifier.fillMaxWidth().height(52.dp).padding(horizontal = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        IconButton(onClick = onBack) {
            Icon(if (wide) Icons.Rounded.Close else Icons.AutoMirrored.Rounded.ArrowBack, contentDescription = stringResource(if (wide) R.string.action_close else R.string.nav_back), tint = c.t1)
        }
        Text(title, style = BrainType.cardTitle.copy(fontSize = 15.sp), color = c.t1, maxLines = 1, modifier = Modifier.weight(1f))
        actions()
    }
}

/** Search field (redesign v1): pill 46, s2, no border; clear button; IME «search». */
@Composable
fun SearchField(
    value: String,
    onChange: (String) -> Unit,
    placeholder: String,
    modifier: Modifier = Modifier,
    onSearch: () -> Unit = {},
) {
    val c = BrainTheme.colors
    Row(
        modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 4.dp).height(46.dp).clip(CircleShape).background(c.s2)
            .padding(start = 16.dp, end = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Icon(Icons.Rounded.Search, null, tint = c.t3, modifier = Modifier.size(20.dp))
        Box(Modifier.weight(1f), contentAlignment = Alignment.CenterStart) {
            if (value.isEmpty()) Text(placeholder, style = BrainType.body, color = c.t3, maxLines = 1)
            androidx.compose.foundation.text.BasicTextField(
                value, onChange, singleLine = true,
                textStyle = BrainType.body.copy(color = c.t1),
                cursorBrush = androidx.compose.ui.graphics.SolidColor(c.t1),
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
                keyboardActions = KeyboardActions(onSearch = { onSearch() }),
                modifier = Modifier.fillMaxWidth(),
            )
        }
        if (value.isNotEmpty()) IconButton(onClick = { onChange(""); onSearch() }) { Icon(Icons.Rounded.Close, stringResource(R.string.action_clear), tint = c.t2) }
    }
}

/** Riga di chip filtro scorrevole orizzontalmente (BrainChip: outline / filled t1). */
@Composable
fun <T> ChipRow(
    items: List<T>,
    selected: T?,
    label: (T) -> String,
    onSelect: (T?) -> Unit,
    allLabel: String? = stringResource(R.string.chip_all),
    gutter: Dp = 16.dp,
    /** Selezione multipla/calcolata (es. finestra + calendario nella stessa riga); default: `== selected`. */
    isSelected: ((T) -> Boolean)? = null,
) {
    Row(
        Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = gutter, vertical = 4.dp),
        horizontalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        if (allLabel != null) BrainChip(allLabel, selected == null, { onSelect(null) })
        items.forEach { it ->
            BrainChip(label(it), isSelected?.invoke(it) ?: (it == selected), { onSelect(if (isSelected == null && it == selected) null else it) })
        }
    }
}

@Composable
fun EmptyHint(icon: ImageVector, text: String, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    Column(modifier.fillMaxSize().padding(Space.xl), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.Center) {
        Box(Modifier.size(52.dp).clip(RoundedCornerShape(14.dp)).background(c.s2), contentAlignment = Alignment.Center) {
            Icon(icon, null, tint = c.t2)
        }
        Spacer(Modifier.height(Space.md))
        Text(text, style = BrainType.bodySmall, color = c.t2, textAlign = TextAlign.Center)
    }
}
/** Scheletro di un elenco: righe con avatar e due linee, come quelle vere. */
@Composable
fun LoadingList(rows: Int = 6) {
    Column(Modifier.fillMaxWidth().padding(horizontal = Space.gutter, vertical = Space.md), verticalArrangement = Arrangement.spacedBy(Space.lg)) {
        repeat(rows) { i ->
            Row(verticalAlignment = Alignment.CenterVertically) {
                Box(Modifier.size(36.dp).clip(CircleShape).shimmer())
                Spacer(Modifier.size(Space.md))
                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    SkeletonLine(if (i % 2 == 0) 0.75f else 0.55f)
                    SkeletonLine(if (i % 2 == 0) 0.95f else 0.8f, height = 10.dp)
                }
            }
        }
    }
}

/**
 * Mostra Loading / Err / Ok in modo uniforme. Con `refreshable` il contenuto
 * si aggiorna tirando giù (`onRetry`), come in tutte le altre sezioni: va
 * lasciato false dove il contenuto ha già il suo PullToRefreshBox.
 */
@OptIn(androidx.compose.material3.ExperimentalMaterial3Api::class)
@Composable
fun <T> LoadBox(state: Load<T>, onRetry: () -> Unit, refreshable: Boolean = false, content: @Composable (T, Boolean) -> Unit) {
    when (state) {
        is Load.Loading -> LoadingList()
        is Load.Err -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
            ErrorState(
                state.title, state.message, onAction = onRetry, modifier = Modifier.widthIn(max = 480.dp),
                icon = if (state.auth) Icons.Rounded.Lock else Icons.Rounded.CloudOff,
            )
        }
        is Load.Ok -> if (refreshable) androidx.compose.material3.pulltorefresh.PullToRefreshBox(
            isRefreshing = state.refreshing, onRefresh = onRetry, modifier = Modifier.fillMaxSize(),
        ) { content(state.data, state.refreshing) } else content(state.data, state.refreshing)
    }
}

@Composable
fun ConfirmDialog(title: String, text: String, confirm: String, onConfirm: () -> Unit, onDismiss: () -> Unit, destructive: Boolean = false) {
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(title) },
        text = { Text(text) },
        confirmButton = {
            TextButton(onClick = { onConfirm(); onDismiss() }) {
                Text(confirm, color = if (destructive) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.primary)
            }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.action_cancel)) } },
    )
}

/** Piccolo badge colorato (fonte, categoria, umore). */
/** Tag (redesign v1): data-colour dot + text t2 (accents only on the dot). */
@Composable
fun Tag(text: String, color: Color = BrainTheme.colors.t3) {
    val c = BrainTheme.colors
    Row(
        Modifier.clip(CircleShape).border(1.dp, c.line, CircleShape).padding(horizontal = 8.dp, vertical = 3.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(5.dp),
    ) {
        Box(Modifier.size(6.dp).clip(CircleShape).background(color))
        Text(text, style = BrainType.label.copy(fontSize = 11.5.sp), color = c.t2, maxLines = 1)
    }
}
/** Miniatura Immich via brain-assist (con il token del profilo, cache in memoria). */
@Composable
fun RemoteThumb(repo: SectionsRepository, id: String, modifier: Modifier = Modifier, preview: Boolean = false, contentScale: ContentScale = ContentScale.Crop) {
    var bmp by remember(id, preview) { mutableStateOf<ImageBitmap?>(null) }
    var failed by remember(id, preview) { mutableStateOf(false) }
    LaunchedEffect(id, preview) {
        try {
            val bytes = repo.thumbnail(id, preview)
            bmp = withContext(Dispatchers.Default) { BitmapFactory.decodeByteArray(bytes, 0, bytes.size)?.asImageBitmap() }
            failed = bmp == null
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            failed = true
        }
    }
    Box(modifier.background(MaterialTheme.colorScheme.surfaceContainerHigh), contentAlignment = Alignment.Center) {
        val b = bmp
        when {
            b != null -> Image(b, null, contentScale = contentScale, modifier = Modifier.fillMaxSize())
            failed -> Icon(Icons.Rounded.BrokenImage, null, tint = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

fun openLink(context: Context, url: String) {
    try {
        context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    } catch (_: ActivityNotFoundException) {
        Toast.makeText(context, context.getString(R.string.no_app_for_link), Toast.LENGTH_SHORT).show()
    }
}

/** Messaggio breve (esito di un'azione) come toast, poi consumato. */
@Composable
fun SnackMessage(message: String?, consume: () -> Unit) {
    val ctx = androidx.compose.ui.platform.LocalContext.current
    LaunchedEffect(message) {
        if (message != null) {
            Toast.makeText(ctx, message, Toast.LENGTH_SHORT).show()
            consume()
        }
    }
}

/** Spaziatura in fondo alle liste (sopra la barra di navigazione o il FAB). */
val ListBottomPadding = PaddingValues(bottom = 96.dp)

