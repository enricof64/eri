// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.ui

import android.content.Intent
import android.graphics.BitmapFactory
import android.net.Uri
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.OpenInNew
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.produceState
import androidx.compose.ui.Alignment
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
import io.github.enricof64.eri.messaggi.domain.SharedLink
import io.github.enricof64.eri.messaggi.resources.*
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource

/**
 * The card for a post/reel shared in a chat (or a link the bridge already previewed), SPEC §720: thumbnail (a file the
 * homeserver already stores), a «Reel»/«Post» tag with a play mark on reels, title, caption and an explicit «Open on
 * Instagram» button. Everything comes from the event: neither the phone nor the server contacts the linked site; the
 * only network access is the person's own tap, which hands the URL to the browser/Instagram app.
 */
@Composable
internal fun SharedLinkCard(link: SharedLink, thumbnails: ImageThumbnailLoader, fg: Color, modifier: Modifier = Modifier) {
    val context = LocalContext.current
    val image by produceState<ImageBitmap?>(null, link.imageMxc) {
        value = link.imageMxc?.let { mxc ->
            thumbnails.load(mxc)?.let { bytes -> runCatching { BitmapFactory.decodeByteArray(bytes, 0, bytes.size)?.asImageBitmap() }.getOrNull() }
        }
    }
    val open = {
        runCatching { context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(link.url)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
        Unit
    }
    Column(modifier.fillMaxWidth().clip(RoundedCornerShape(14.dp)).background(fg.copy(alpha = 0.08f)).clickable(onClick = open)) {
        if (link.imageMxc != null) {
            Box(Modifier.fillMaxWidth().height(180.dp).background(fg.copy(alpha = 0.06f))) {
                image?.let { Image(it, contentDescription = null, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxWidth().height(180.dp)) }
                if (link.kind == SharedLink.Kind.REEL) {
                    Box(Modifier.align(Alignment.Center).size(44.dp).clip(CircleShape).background(Color.Black.copy(alpha = 0.55f)), contentAlignment = Alignment.Center) {
                        Icon(Icons.Rounded.PlayArrow, contentDescription = null, tint = Color.White, modifier = Modifier.size(28.dp))
                    }
                }
            }
        }
        Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            val tag = when (link.kind) {
                SharedLink.Kind.REEL -> stringResource(Res.string.shared_reel)
                SharedLink.Kind.POST -> stringResource(Res.string.shared_post)
                SharedLink.Kind.LINK -> link.siteName ?: link.url.substringAfter("://").substringBefore('/')
            }
            Text(tag, color = fg.copy(alpha = 0.6f), style = BrainType.meta, maxLines = 1, overflow = TextOverflow.Ellipsis)
            link.title?.let { Text(it, color = fg, style = BrainType.body.copy(fontWeight = FontWeight.SemiBold), maxLines = 2, overflow = TextOverflow.Ellipsis) }
            link.description?.let { Text(it, color = fg.copy(alpha = 0.8f), style = BrainType.meta, maxLines = 4, overflow = TextOverflow.Ellipsis) }
            Row(Modifier.padding(top = 6.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                Icon(Icons.Rounded.OpenInNew, contentDescription = null, tint = fg, modifier = Modifier.size(14.dp))
                Text(
                    stringResource(if (link.isInstagram) Res.string.shared_open_instagram else Res.string.shared_open_link),
                    color = fg, style = BrainType.meta.copy(fontWeight = FontWeight.SemiBold),
                )
            }
        }
    }
}
