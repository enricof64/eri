// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.assist

import io.github.enricof64.eri.ui.theme.Radii
import android.graphics.Bitmap
import io.github.enricof64.eri.R
import androidx.compose.ui.res.stringResource
import io.github.enricof64.eri.ui.theme.BrainTheme
import androidx.camera.view.PreviewView
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AddPhotoAlternate
import androidx.compose.material.icons.rounded.Cameraswitch
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Info
import androidx.compose.material.icons.rounded.PhotoCamera
import androidx.compose.material.icons.rounded.PhotoLibrary
import androidx.compose.material.icons.rounded.Videocam
import androidx.compose.material.icons.rounded.Visibility
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.IconButtonDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalResources
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.lifecycle.compose.LocalLifecycleOwner
import io.github.enricof64.eri.assist.vision.AssistVision
import io.github.enricof64.eri.ui.theme.Space

// Comandi «occhi» della pillola (P3): Guarda, allegati, videochiamata a turni.

/** Tasto «Guarda»: il prossimo turno porta lo screenshot dell'app sotto. */
@Composable
fun LookButton(armed: Boolean, onClick: () -> Unit) {
    IconButton(
        onClick = onClick,
        modifier = Modifier.size(40.dp),
        colors = if (armed) IconButtonDefaults.iconButtonColors(containerColor = BrainTheme.colors.t1, contentColor = BrainTheme.colors.bg)
        else IconButtonDefaults.iconButtonColors(),
    ) {
        Icon(Icons.Rounded.Visibility, stringResource(if (armed) R.string.vision_look_armed else R.string.vision_look))
    }
}

/** «+»: immagine dalla galleria, foto, videochiamata a turni. */
@Composable
fun AttachMenuButton(
    onGallery: () -> Unit,
    onPhoto: () -> Unit,
    onVideo: (() -> Unit)? = null,
) {
    var open by remember { mutableStateOf(false) }
    Box {
        IconButton(onClick = { open = true }, modifier = Modifier.size(40.dp)) {
            Icon(Icons.Rounded.AddPhotoAlternate, stringResource(R.string.vision_attach))
        }
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            DropdownMenuItem(
                text = { Text(stringResource(R.string.vision_from_gallery)) },
                leadingIcon = { Icon(Icons.Rounded.PhotoLibrary, null) },
                onClick = { open = false; onGallery() },
            )
            DropdownMenuItem(
                text = { Text(stringResource(R.string.vision_take_photo)) },
                leadingIcon = { Icon(Icons.Rounded.PhotoCamera, null) },
                onClick = { open = false; onPhoto() },
            )
            onVideo?.let { v ->
                DropdownMenuItem(
                    text = { Text("Videochiamata a turni") },
                    leadingIcon = { Icon(Icons.Rounded.Videocam, null) },
                    onClick = { open = false; v() },
                )
            }
        }
    }
}

/** Miniatura di un'immagine in attesa di partire, con la X per toglierla. */
@Composable
fun AttachmentThumb(bitmap: Bitmap?, onRemove: () -> Unit, size: Int = 56) {
    Box(Modifier.size(size.dp)) {
        if (bitmap != null) {
            Image(
                bitmap.asImageBitmap(), stringResource(R.string.vision_image_to_send),
                contentScale = ContentScale.Crop,
                modifier = Modifier.fillMaxSize().clip(RoundedCornerShape(Radii.iconTile))
                    .border(1.dp, Color.White.copy(alpha = 0.2f), RoundedCornerShape(Radii.iconTile)),
            )
        } else {
            Box(Modifier.fillMaxSize().clip(RoundedCornerShape(Radii.iconTile)).background(MaterialTheme.colorScheme.surfaceContainerHighest))
        }
        Box(
            Modifier.align(Alignment.TopEnd).padding(2.dp).size(20.dp).clip(CircleShape)
                .background(Color.Black.copy(alpha = 0.6f)).clickable(onClick = onRemove),
            contentAlignment = Alignment.Center,
        ) { Icon(Icons.Rounded.Close, "Togli l'immagine", tint = Color.White, modifier = Modifier.size(14.dp)) }
    }
}

/** Riga sopra la barra della pillola: miniatura in attesa e/o la riga di aiuto. */
@Composable
fun VisionStrip(vision: AssistVision) {
    val thumb = vision.pendingThumb
    val hint = vision.hint
    if (vision.pending == null && hint == null && !vision.lookArmed) return
    Row(
        Modifier.fillMaxWidth().padding(start = Space.lg, end = Space.sm, top = Space.md),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (vision.pending != null) {
            AttachmentThumb(thumb, onRemove = { vision.attach(null) })
            Spacer(Modifier.width(Space.md))
        }
        val line = hint ?: when {
            vision.pending != null -> stringResource(R.string.vision_goes_next)
            vision.lookArmed -> stringResource(R.string.vision_look_next)
            else -> null
        }
        line?.let {
            if (hint != null) {
                Icon(Icons.Rounded.Info, null, tint = BrainTheme.colors.amber, modifier = Modifier.size(16.dp))
                Spacer(Modifier.width(Space.sm))
            }
            Text(
                it, style = MaterialTheme.typography.bodySmall,
                color = if (hint != null) BrainTheme.colors.t1 else MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 3, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f),
            )
            if (hint != null) {
                IconButton(onClick = { vision.showHint(null) }, modifier = Modifier.size(32.dp)) {
                    Icon(Icons.Rounded.Close, stringResource(R.string.vision_dismiss_hint), modifier = Modifier.size(16.dp))
                }
            }
        }
    }
}

/**
 * Anteprima piccola della videochiamata a turni (160×220 dp) sopra la pillola,
 * con cambio fotocamera e chiusura. Il fotogramma parte a ogni fine del parlato.
 */
@Composable
fun CameraCard(vision: AssistVision, modifier: Modifier = Modifier) {
    val ctx = LocalContext.current
    val res = LocalResources.current
    val owner = LocalLifecycleOwner.current
    val preview = remember { PreviewView(ctx).apply { implementationMode = PreviewView.ImplementationMode.COMPATIBLE; scaleType = PreviewView.ScaleType.FILL_CENTER } }
    LaunchedEffect(vision.cameraFront) {
        vision.camera.bind(owner, preview.surfaceProvider, vision.cameraFront) { err ->
            vision.showHint(res.getString(R.string.vision_camera_unavailable, err))
            vision.stopCamera()
        }
    }
    DisposableEffect(Unit) { onDispose { vision.camera.unbind() } }
    Box(
        modifier.size(width = 160.dp, height = 220.dp).clip(RoundedCornerShape(Radii.dialog))
            .background(Color.Black)
            .border(1.dp, Color.White.copy(alpha = 0.15f), RoundedCornerShape(Radii.dialog))
            // un tocco sull'anteprima non chiude l'Assist
            .clickable(remember { MutableInteractionSource() }, indication = null) {},
    ) {
        AndroidView({ preview }, Modifier.fillMaxSize())
        Row(Modifier.align(Alignment.TopEnd).padding(4.dp)) {
            SmallRoundButton(onClick = vision::flipCamera) { Icon(Icons.Rounded.Cameraswitch, stringResource(R.string.vision_flip_camera), tint = Color.White, modifier = Modifier.size(18.dp)) }
            Spacer(Modifier.width(4.dp))
            SmallRoundButton(onClick = vision::stopCamera) { Icon(Icons.Rounded.Close, stringResource(R.string.vision_close_camera), tint = Color.White, modifier = Modifier.size(18.dp)) }
        }
        Text(
            stringResource(R.string.vision_every_question),
            style = MaterialTheme.typography.labelSmall, color = Color.White,
            modifier = Modifier.align(Alignment.BottomCenter).fillMaxWidth()
                .background(Color.Black.copy(alpha = 0.45f)).padding(horizontal = Space.sm, vertical = 4.dp),
            maxLines = 2,
        )
    }
}

@Composable
private fun SmallRoundButton(onClick: () -> Unit, content: @Composable () -> Unit) {
    Box(
        Modifier.size(34.dp).clip(CircleShape).background(Color.Black.copy(alpha = 0.5f)).clickable(onClick = onClick),
        contentAlignment = Alignment.Center,
    ) { content() }
}
