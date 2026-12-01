// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.ui

import android.content.Intent
import android.graphics.BitmapFactory
import android.net.Uri
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.produceState
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.messaggi.data.ImageThumbnailLoader
import io.github.enricof64.eri.messaggi.data.LinkPreviewLoader
import io.github.enricof64.eri.messaggi.domain.LinkPreview
import io.github.enricof64.eri.ui.theme.BrainType

/**
 * The card under a message with a link: image, site, title, description. Everything comes from the
 * homeserver ([LinkPreviewLoader]); this phone never contacts the linked site. Nothing is drawn while
 * the preview loads, when the server has none, or when it has previews switched off. A tap opens the link
 * in the browser (that is the person's own action).
 */
@Composable
internal fun LinkPreviewCard(url: String, loader: LinkPreviewLoader, thumbnails: ImageThumbnailLoader, fg: Color, modifier: Modifier = Modifier) {
    val context = LocalContext.current
    val preview by produceState<LinkPreview?>(null, url) { value = loader.get(url) }
    val p = preview ?: return
    val image by produceState<ImageBitmap?>(null, p.imageMxc) {
        value = p.imageMxc?.let { mxc ->
            thumbnails.load(mxc)?.let { bytes -> runCatching { BitmapFactory.decodeByteArray(bytes, 0, bytes.size)?.asImageBitmap() }.getOrNull() }
        }
    }
    Column(
        modifier.fillMaxWidth().clip(RoundedCornerShape(14.dp)).background(fg.copy(alpha = 0.08f))
            .clickable { runCatching { context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) } },
    ) {
        image?.let { Image(it, contentDescription = null, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxWidth().height(140.dp)) }
        Column(Modifier.padding(10.dp)) {
            val site = p.siteName ?: url.substringAfter("://").substringBefore('/')
            Text(site, color = fg.copy(alpha = 0.6f), style = BrainType.meta, maxLines = 1, overflow = TextOverflow.Ellipsis)
            p.title?.let { Text(it, color = fg, style = BrainType.body.copy(fontWeight = FontWeight.SemiBold), maxLines = 2, overflow = TextOverflow.Ellipsis) }
            p.description?.let { Text(it, color = fg.copy(alpha = 0.8f), style = BrainType.meta, maxLines = 3, overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(top = 2.dp)) }
        }
    }
}
