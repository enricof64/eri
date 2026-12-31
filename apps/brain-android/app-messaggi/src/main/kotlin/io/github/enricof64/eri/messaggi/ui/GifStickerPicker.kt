// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi.ui

import android.graphics.BitmapFactory
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.messaggi.domain.STICKER_EMOJI
import io.github.enricof64.eri.shared.model.GifItem
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Radii
import kotlinx.coroutines.delay
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.messaggi.resources.*

/**
 * The composer's GIF / sticker sheet. Stickers are the built-in emoji pack (always there). GIFs are shown only
 * when brain-assist has GIF search switched on ([gifsAvailable]); every GIF and preview is fetched through
 * brain-assist ([loadGifs] / [loadPreview]), never from a third-party address.
 */
@Composable
internal fun GifStickerPicker(
    gifsAvailable: Boolean,
    loadGifs: suspend (String) -> List<GifItem>,
    loadPreview: suspend (String) -> ByteArray?,
    onPickGif: (GifItem) -> Unit,
    onPickSticker: (String) -> Unit,
    onDismiss: () -> Unit,
) {
    val c = BrainTheme.colors
    var tab by rememberSaveable { mutableStateOf(if (gifsAvailable) 0 else 1) }
    Dialog(onDismissRequest = onDismiss, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Column(
            Modifier.fillMaxWidth().fillMaxHeight(0.7f).padding(horizontal = 12.dp)
                .clip(RoundedCornerShape(Radii.sheet)).background(c.s1).padding(12.dp),
        ) {
            if (gifsAvailable) {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    TextButton(onClick = { tab = 0 }) { Text(stringResource(Res.string.gif_tab), color = if (tab == 0) c.t1 else c.t3) }
                    TextButton(onClick = { tab = 1 }) { Text(stringResource(Res.string.sticker_tab), color = if (tab == 1) c.t1 else c.t3) }
                }
            }
            if (tab == 0 && gifsAvailable) {
                GifTab(loadGifs, loadPreview, onPickGif)
            } else {
                LazyVerticalGrid(columns = GridCells.Fixed(4), modifier = Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    items(STICKER_EMOJI) { emoji ->
                        Box(Modifier.aspectRatio(1f).clip(RoundedCornerShape(Radii.iconTile)).clickable { onPickSticker(emoji) }, contentAlignment = Alignment.Center) {
                            Text(emoji, fontSize = GlyphSize.sticker)
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun GifTab(loadGifs: suspend (String) -> List<GifItem>, loadPreview: suspend (String) -> ByteArray?, onPick: (GifItem) -> Unit) {
    val c = BrainTheme.colors
    var query by rememberSaveable { mutableStateOf("") }
    var items by remember { mutableStateOf<List<GifItem>?>(null) }
    var failed by remember { mutableStateOf(false) }
    LaunchedEffect(query) {
        if (query.isNotEmpty()) delay(800)   // the provider key allows ~100 calls/hour (server also caches)
        items = null
        failed = false
        items = try { loadGifs(query) } catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (e: Exception) { failed = true; emptyList() }
    }
    OutlinedTextField(
        value = query, onValueChange = { query = it.take(50) }, singleLine = true,
        placeholder = { Text(stringResource(Res.string.gif_search_hint)) },
        modifier = Modifier.fillMaxWidth().padding(vertical = 6.dp),
    )
    val shown = items
    when {
        shown == null -> Box(Modifier.fillMaxWidth().padding(24.dp), contentAlignment = Alignment.Center) { CircularProgressIndicator(Modifier.size(28.dp)) }
        shown.isEmpty() -> Text(stringResource(if (failed) Res.string.gif_failed else Res.string.gif_none), color = c.t3, style = BrainType.body, modifier = Modifier.padding(12.dp))
        else -> LazyVerticalGrid(
            columns = GridCells.Fixed(3), modifier = Modifier.fillMaxWidth(),
            verticalArrangement = Arrangement.spacedBy(4.dp), horizontalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            items(shown, key = { it.url }) { gif -> GifCell(gif, loadPreview, onPick) }
        }
    }
}

@Composable
private fun GifCell(gif: GifItem, loadPreview: suspend (String) -> ByteArray?, onPick: (GifItem) -> Unit) {
    val c = BrainTheme.colors
    val bitmap by produceState<ImageBitmap?>(null, gif.previewUrl) {
        value = loadPreview(gif.previewUrl)?.let { b -> runCatching { BitmapFactory.decodeByteArray(b, 0, b.size)?.asImageBitmap() }.getOrNull() }
    }
    Box(Modifier.aspectRatio(1f).clip(RoundedCornerShape(Radii.iconTile)).background(c.s3).clickable { onPick(gif) }, contentAlignment = Alignment.Center) {
        bitmap?.let { Image(it, contentDescription = gif.title.ifBlank { null }, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxWidth().aspectRatio(1f)) }
    }
}
