// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.ui

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.graphics.BitmapFactory
import android.net.Uri
import android.provider.ContactsContract
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.foundation.layout.size
import io.github.enricof64.eri.messaggi.data.AvatarLoader
import io.github.enricof64.eri.ui.components.Avatar
import io.github.enricof64.eri.ui.components.MessagingApp
import io.github.enricof64.eri.ui.components.MessagingAppBadge
import io.github.enricof64.eri.ui.theme.BrainTheme
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * A chat's avatar (P2 feedback point 2: "show contact photos, not just initials"), preferring,
 * in order:
 * 1. the WhatsApp/SMS avatar the bridge already carries ([avatarMxc], fetched over the
 *    authenticated Matrix media endpoint — see [AvatarLoader]'s own doc on why that needs a
 *    Bearer token and cannot be a plain image URL);
 * 2. The owner's own Android address book photo for [phoneCandidate] — the very same source
 *    (DAVx5-synced from Nextcloud) that contact *names* already come from, see
 *    `AndroidContactNameResolver` — whenever 1. is absent or fails to load;
 * 3. initials, exactly as before this existed.
 *
 * [phoneCandidate] is `null` whenever [io.github.enricof64.eri.messaggi.domain.RoomAccumulator]
 * found nothing phone-shaped for the other party (a common case for a WhatsApp contact hidden
 * behind a LID, see its own doc) — step 2. is then simply skipped, never guessed.
 *
 * [app] overlays the DESIGN.md §2 app badge (WhatsApp/SMS colour + icon, optional account index)
 * at the bottom-right — `null` leaves the avatar exactly as it was before that badge existed, for
 * any caller (e.g. [ComposerScreen]'s contact rows, stage 4) not yet showing a per-room source.
 *
 * [badgeBorderColor] is [MessagingAppBadge]'s own `borderColor` passed straight through — the
 * surface this avatar actually sits on (stage 1's own doc: "callers on a card/chip/sheet pass
 * their own `s1`/`s2` instead of the default screen bg"). Defaults to the screen `bg` so every
 * caller from before Lista's row-as-card restyle keeps looking exactly as it did.
 */
@Composable
fun ChatAvatar(
    displayName: String,
    avatarMxc: String?,
    phoneCandidate: String?,
    avatars: AvatarLoader,
    size: Dp = 44.dp,
    app: MessagingApp? = null,
    badgeBorderColor: Color = BrainTheme.colors.bg,
) {
    val context = LocalContext.current
    var photo by remember(avatarMxc, phoneCandidate) { mutableStateOf<ImageBitmap?>(null) }
    LaunchedEffect(avatarMxc, phoneCandidate) {
        photo = null
        val fromBridge = avatarMxc?.let { avatars.load(it) }?.let { decodeAvatarBytes(it) }
        photo = fromBridge ?: phoneCandidate?.let { loadContactPhoto(context, it) }
    }
    val bitmap = photo
    Box(Modifier.size(size)) {
        if (bitmap != null) {
            Image(bitmap, contentDescription = null, contentScale = ContentScale.Crop, modifier = Modifier.size(size).clip(CircleShape))
        } else {
            Avatar(initials = initialsOf(displayName), size = size)
        }
        if (app != null) MessagingAppBadge(app, borderColor = badgeBorderColor)
    }
}

private suspend fun decodeAvatarBytes(bytes: ByteArray): ImageBitmap? = withContext(Dispatchers.Default) {
    runCatching { BitmapFactory.decodeByteArray(bytes, 0, bytes.size)?.asImageBitmap() }.getOrNull()
}

/** Reads from the same address book [AndroidContactNameResolver][io.github.enricof64.eri.messaggi.data.AndroidContactNameResolver]
 * already queries — a direct `ContactsContract.PhoneLookup` call, not a dependency on `app-phone`
 * (see that resolver's own doc for why duplicating this one small query beats pulling in a whole
 * sibling module). Never throws and never prompts for a permission of its own: `null` with no
 * crash whenever the permission is missing, the number matches no contact, or that contact has no
 * photo at all — exactly the graceful "fall through to the next step" this is meant to be. */
private suspend fun loadContactPhoto(context: Context, phoneCandidate: String): ImageBitmap? = withContext(Dispatchers.IO) {
    if (context.checkSelfPermission(Manifest.permission.READ_CONTACTS) != PackageManager.PERMISSION_GRANTED) return@withContext null
    runCatching {
        val lookupUri = Uri.withAppendedPath(ContactsContract.PhoneLookup.CONTENT_FILTER_URI, Uri.encode(phoneCandidate))
        val photoUri = context.contentResolver.query(
            lookupUri, arrayOf(ContactsContract.PhoneLookup.PHOTO_URI), null, null, null,
        )?.use { c -> if (c.moveToFirst()) c.getString(0) else null } ?: return@runCatching null
        context.contentResolver.openInputStream(Uri.parse(photoUri))?.use { BitmapFactory.decodeStream(it) }?.asImageBitmap()
    }.getOrNull()
}
