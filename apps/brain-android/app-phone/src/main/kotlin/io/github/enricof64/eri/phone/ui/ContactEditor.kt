// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.ui

import android.app.Activity
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.media.RingtoneManager
import android.net.Uri
import androidx.core.net.toUri
import androidx.core.graphics.scale
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.CameraAlt
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material3.Checkbox
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.phone.R
import io.github.enricof64.eri.phone.domain.ContactAccount
import io.github.enricof64.eri.phone.domain.ContactAccounts
import io.github.enricof64.eri.phone.domain.ContactDraft
import io.github.enricof64.eri.phone.domain.DataRow
import io.github.enricof64.eri.phone.domain.Mime
import io.github.enricof64.eri.phone.domain.Types
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import java.io.ByteArrayOutputStream
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.phone.resources.*

/**
 * The in-app contact editor (SPEC §189.18, §189.24): the full set of Samsung's editor —
 * photo, name with its parts and phonetic, nickname, phones, e-mails, work, postal
 * addresses, important dates, websites, relations, groups, notes, ringtone — written as
 * standard ContactsContract rows, so DAVx⁵ carries them to Nextcloud and Monica. The short
 * view shows name, phones, e-mails and company; «Mostra di più» opens the rest (already
 * open when the contact has something there).
 */
@Composable
fun ContactEditor(
    initial: ContactDraft,
    accounts: List<ContactAccount>,
    groupsOf: (ContactAccount?) -> List<Pair<Long, String>>,
    onSave: (ContactDraft) -> Unit,
    onCancel: () -> Unit,
    /** «Add to existing contact» / «Add number» (SPEC §319): a new phone row appended to [initial] (blank = an empty one). */
    addNumber: String? = null,
) {
    val c = BrainTheme.colors
    val ctx = LocalContext.current
    var d by remember(initial, addNumber) { mutableStateOf(addNumber?.let { initial.withNumber(it) } ?: initial) }
    val moreRows = setOf(Mime.NICKNAME, Mime.POSTAL, Mime.EVENT, Mime.WEBSITE, Mime.RELATION, Mime.NOTE, Mime.GROUP)
    var more by rememberSaveable { mutableStateOf(initial.rows.any { it.mime in moreRows && !Mime.empty(it) } ||
        listOf("data4", "data5", "data6", "data7", "data8", "data9").any { initial.name[it].isNotBlank() }) }
    var photoMenu by remember { mutableStateOf(false) }
    val gallery = rememberLauncherForActivityResult(ActivityResultContracts.PickVisualMedia()) { uri: Uri? ->
        uri?.let { u -> PhotoCrop.fromUri(ctx, u)?.let { d = d.copy(photo = it, removePhoto = false) } }
    }
    val camera = rememberLauncherForActivityResult(ActivityResultContracts.TakePicturePreview()) { bmp: Bitmap? ->
        bmp?.let { d = d.copy(photo = PhotoCrop.square(it), removePhoto = false) }
    }
    // CAMERA is declared in the merged manifest (a library): the camera intent then needs the grant, else SecurityException
    fun shoot() { runCatching { camera.launch(null) } }
    val askCamera = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted -> if (granted) shoot() }
    val ringtonePicker = rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) { r ->
        if (r.resultCode == Activity.RESULT_OK) {
            @Suppress("DEPRECATION")
            val u = r.data?.getParcelableExtra<Uri>(RingtoneManager.EXTRA_RINGTONE_PICKED_URI)
            d = d.copy(ringtone = u?.toString())
        }
    }

    Column(Modifier.fillMaxSize().background(c.bg).statusBarsPadding().navigationBarsPadding().imePadding()) {
        Row(Modifier.fillMaxWidth().padding(horizontal = 4.dp, vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onCancel) { Icon(Icons.Rounded.Close, stringResource(Res.string.cancel), tint = c.t1) }
            Text(stringResource(if (initial.rawId == null) R.string.new_contact else R.string.edit_contact), style = BrainType.screenTitle,
                color = c.t1, modifier = Modifier.weight(1f))
            BrainButton(stringResource(Res.string.save), { onSave(d) }, enabled = d.valid, modifier = Modifier.padding(end = 12.dp))
        }
        Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            // photo
            Box(Modifier.align(Alignment.CenterHorizontally)) {
                Box(Modifier.size(96.dp).clip(CircleShape).background(c.s2).clickable { photoMenu = true }, contentAlignment = Alignment.Center) {
                    val bytes = d.photo ?: d.photoPreview.takeIf { !d.removePhoto }
                    val bmp = remember(bytes) { bytes?.let { BitmapFactory.decodeByteArray(it, 0, it.size)?.asImageBitmap() } }
                    if (bmp != null) Image(bmp, null, Modifier.fillMaxSize(), contentScale = ContentScale.Crop)
                    else Icon(Icons.Rounded.CameraAlt, stringResource(Res.string.photo), tint = c.t2, modifier = Modifier.size(32.dp))
                }
                DropdownMenu(photoMenu, { photoMenu = false }) {
                    DropdownMenuItem(text = { Text(stringResource(Res.string.photo_gallery)) }, onClick = {
                        photoMenu = false; gallery.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly))
                    })
                    DropdownMenuItem(text = { Text(stringResource(Res.string.photo_camera)) }, onClick = {
                        photoMenu = false
                        if (androidx.core.content.ContextCompat.checkSelfPermission(ctx, android.Manifest.permission.CAMERA) == android.content.pm.PackageManager.PERMISSION_GRANTED) shoot()
                        else askCamera.launch(android.Manifest.permission.CAMERA)
                    })
                    if (d.hasPhoto || d.photo != null) DropdownMenuItem(text = { Text(stringResource(Res.string.photo_remove)) },
                        onClick = { photoMenu = false; d = d.copy(photo = null, removePhoto = true) })
                }
            }
            if (initial.rawId == null && accounts.size > 1) {
                Overline(stringResource(Res.string.save_in))
                AccountPicker(d.account, accounts) { d = d.copy(account = it) }
            } else d.account?.let { a ->
                Text(accountName(a), style = BrainType.meta, color = c.t3, modifier = Modifier.align(Alignment.CenterHorizontally))
            }
            if (initial.rawId == null && !ContactAccounts.hasDavx(accounts)) {
                Text(stringResource(Res.string.save_in_davx_hint), style = BrainType.meta, color = c.t3)
            }

            // name
            val n = d.name
            fun setName(col: String, v: String) { d = d.set(Mime.NAME, 0, n.with(col, v)) }
            if (more) Field(n["data4"], stringResource(Res.string.name_prefix)) { setName("data4", it) }
            Field(n["data2"], stringResource(Res.string.first_name)) { setName("data2", it) }
            if (more) Field(n["data5"], stringResource(Res.string.name_middle)) { setName("data5", it) }
            Field(n["data3"], stringResource(Res.string.last_name)) { setName("data3", it) }
            if (more) {
                Field(n["data6"], stringResource(Res.string.name_suffix)) { setName("data6", it) }
                Field(n["data7"], stringResource(Res.string.phonetic_first)) { setName("data7", it) }
                Field(n["data9"], stringResource(Res.string.phonetic_last)) { setName("data9", it) }
                Rows(d, Mime.NICKNAME, stringResource(Res.string.nickname), single = true, onChange = { d = it }) { row, set ->
                    Field(row["data1"], stringResource(Res.string.nickname), Modifier.weight(1f)) { set(row.with("data1", it)) }
                }
            }

            // phones, e-mails
            Rows(d, Mime.PHONE, stringResource(Res.string.phones), onChange = { d = it }, blank = DataRow(Mime.PHONE, mapOf("data2" to "2"))) { row, set ->
                Field(row["data1"], "", Modifier.weight(1f), KeyboardType.Phone) { set(row.with("data1", it)) }
                TypePicker(Types.PHONE, row) { set(it) }
            }
            Rows(d, Mime.EMAIL, stringResource(Res.string.emails), onChange = { d = it }, blank = DataRow(Mime.EMAIL, mapOf("data2" to "1"))) { row, set ->
                Field(row["data1"], "", Modifier.weight(1f), KeyboardType.Email) { set(row.with("data1", it)) }
                TypePicker(Types.EMAIL, row) { set(it) }
            }

            // work
            Overline(stringResource(Res.string.work_info), Modifier.padding(top = 6.dp))
            val org = d.of(Mime.ORG).firstOrNull() ?: DataRow(Mime.ORG, mapOf("data2" to "1"))
            fun setOrg(col: String, v: String) { d = d.set(Mime.ORG, 0, org.with(col, v)) }
            Field(org["data1"], stringResource(Res.string.company)) { setOrg("data1", it) }
            if (more) {
                Field(org["data5"], stringResource(Res.string.department)) { setOrg("data5", it) }
                Field(org["data4"], stringResource(Res.string.job_title)) { setOrg("data4", it) }
            }

            if (more) {
                Rows(d, Mime.POSTAL, stringResource(Res.string.addresses), onChange = { d = it }, blank = DataRow(Mime.POSTAL, mapOf("data2" to "1"))) { row, set ->
                    Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                        Field(row["data4"], stringResource(Res.string.street)) { set(row.with("data4", it)) }
                        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            Field(row["data9"], stringResource(Res.string.postcode), Modifier.weight(0.4f)) { set(row.with("data9", it)) }
                            Field(row["data7"], stringResource(Res.string.city), Modifier.weight(0.6f)) { set(row.with("data7", it)) }
                        }
                        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            Field(row["data8"], stringResource(Res.string.region), Modifier.weight(0.5f)) { set(row.with("data8", it)) }
                            Field(row["data10"], stringResource(Res.string.country), Modifier.weight(0.5f)) { set(row.with("data10", it)) }
                        }
                        TypePicker(Types.POSTAL, row) { set(it) }
                    }
                }
                Rows(d, Mime.EVENT, stringResource(Res.string.dates), onChange = { d = it }, blank = DataRow(Mime.EVENT, mapOf("data2" to "3"))) { row, set ->
                    Field(row["data1"], stringResource(Res.string.date_hint), Modifier.weight(1f), KeyboardType.Number) { set(row.with("data1", it)) }
                    TypePicker(Types.EVENT, row) { set(it) }
                }
                Rows(d, Mime.WEBSITE, stringResource(Res.string.websites), onChange = { d = it }, blank = DataRow(Mime.WEBSITE, mapOf("data2" to "7"))) { row, set ->
                    Field(row["data1"], "", Modifier.weight(1f), KeyboardType.Uri) { set(row.with("data1", it)) }
                }
                Rows(d, Mime.RELATION, stringResource(Res.string.relations), onChange = { d = it }, blank = DataRow(Mime.RELATION, mapOf("data2" to "14"))) { row, set ->
                    Field(row["data1"], stringResource(Res.string.relation_name), Modifier.weight(1f)) { set(row.with("data1", it)) }
                    TypePicker(Types.RELATION, row) { set(it) }
                }
                // groups of the account
                val groups = remember(d.account) { groupsOf(d.account) }
                if (groups.isNotEmpty()) {
                    Overline(stringResource(Res.string.groups), Modifier.padding(top = 6.dp))
                    groups.forEach { (id, title) ->
                        val member = d.of(Mime.GROUP).any { it["data1"] == id.toString() }
                        Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth().clickable {
                            d = if (member) d.copy(rows = d.rows.filterNot { it.mime == Mime.GROUP && it["data1"] == id.toString() })
                            else d.add(DataRow(Mime.GROUP, mapOf("data1" to id.toString())))
                        }) {
                            Checkbox(member, null)
                            Text(title, style = BrainType.body, color = c.t1)
                        }
                    }
                }
                val note = d.of(Mime.NOTE).firstOrNull() ?: DataRow(Mime.NOTE)
                OutlinedTextField(note["data1"], { d = d.set(Mime.NOTE, 0, note.with("data1", it)) }, Modifier.fillMaxWidth(),
                    label = { Text(stringResource(Res.string.notes)) }, minLines = 2)
                // ringtone
                Row(Modifier.fillMaxWidth().clip(CircleShape).clickable {
                    ringtonePicker.launch(Intent(RingtoneManager.ACTION_RINGTONE_PICKER)
                        .putExtra(RingtoneManager.EXTRA_RINGTONE_TYPE, RingtoneManager.TYPE_RINGTONE)
                        .putExtra(RingtoneManager.EXTRA_RINGTONE_SHOW_DEFAULT, true)
                        .putExtra(RingtoneManager.EXTRA_RINGTONE_EXISTING_URI, d.ringtone?.toUri()))
                }.padding(vertical = 12.dp, horizontal = 4.dp)) {
                    Text(stringResource(Res.string.ringtone), style = BrainType.body, color = c.t1, modifier = Modifier.weight(1f))
                    val title = remember(d.ringtone) {
                        d.ringtone?.let { runCatching { RingtoneManager.getRingtone(ctx, it.toUri())?.getTitle(ctx) }.getOrNull() }
                    }
                    Text(title ?: stringResource(Res.string.ringtone_default), style = BrainType.meta, color = c.t3)
                }
            }
            Text(stringResource(if (more) R.string.show_less else R.string.show_more), style = BrainType.label, color = c.t2,
                modifier = Modifier.align(Alignment.CenterHorizontally).clip(CircleShape).clickable { more = !more }.padding(horizontal = 18.dp, vertical = 10.dp))
            Spacer(Modifier.height(30.dp))
        }
    }
}

@Composable
private fun Field(value: String, label: String, width: Modifier = Modifier.fillMaxWidth(), keyboard: KeyboardType = KeyboardType.Text, onChange: (String) -> Unit) {
    OutlinedTextField(value, onChange, width, singleLine = true,
        label = if (label.isNotEmpty()) ({ Text(label) }) else null, keyboardOptions = KeyboardOptions(keyboardType = keyboard))
}

/** A repeatable section (phones, e-mails…): its rows, «×» on each, «+ Aggiungi». */
@Composable
private fun Rows(
    d: ContactDraft, mime: String, title: String, onChange: (ContactDraft) -> Unit, single: Boolean = false,
    blank: DataRow = DataRow(mime),
    content: @Composable androidx.compose.foundation.layout.RowScope.(DataRow, (DataRow) -> Unit) -> Unit,
) {
    val c = BrainTheme.colors
    val rows = d.of(mime)
    Overline(title, Modifier.padding(top = 6.dp))
    rows.forEachIndexed { i, r ->
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            content(r) { nr -> onChange(d.set(mime, i, nr)) }
            IconButton(onClick = { onChange(d.remove(mime, i)) }) { Icon(Icons.Rounded.Close, stringResource(Res.string.delete), tint = c.t3) }
        }
    }
    if (!single || rows.isEmpty()) Row(Modifier.clip(CircleShape).clickable { onChange(d.add(blank)) }.padding(horizontal = 6.dp, vertical = 6.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        Icon(Icons.Rounded.Add, null, tint = c.t2)
        Text(stringResource(Res.string.add), style = BrainType.label, color = c.t2)
    }
}

@Composable
private fun TypePicker(types: Map<Int, String>, row: DataRow, onPick: (DataRow) -> Unit) {
    val c = BrainTheme.colors
    var open by remember { mutableStateOf(false) }
    val t = row["data2"].toIntOrNull()
    val text = if (t == 0) row["data3"].ifBlank { stringResource(R.string.label_custom) } else typeLabel(types[t] ?: "other")
    Box {
        Text(text, style = BrainType.label, color = c.t1,
            modifier = Modifier.clip(CircleShape).background(c.s2).clickable { open = true }.padding(horizontal = 10.dp, vertical = 8.dp))
        DropdownMenu(open, { open = false }) {
            types.forEach { (code, key) ->
                DropdownMenuItem(text = { Text(typeLabel(key)) }, onClick = { open = false; onPick(row.with("data2", code.toString())) })
            }
        }
    }
}

@Composable
internal fun typeLabel(key: String): String = stringResource(when (key) {
    "mobile" -> R.string.label_mobile
    "home" -> R.string.label_home
    "work" -> R.string.label_work
    "fax_work" -> R.string.label_fax
    "birthday" -> R.string.label_birthday
    "anniversary" -> R.string.label_anniversary
    "spouse" -> R.string.rel_spouse
    "partner" -> R.string.rel_partner
    "child" -> R.string.rel_child
    "mother" -> R.string.rel_mother
    "father" -> R.string.rel_father
    "parent" -> R.string.rel_parent
    "brother" -> R.string.rel_brother
    "sister" -> R.string.rel_sister
    "friend" -> R.string.rel_friend
    "custom" -> R.string.label_custom
    else -> R.string.label_other
})

@Composable
internal fun accountName(a: ContactAccount?): String {
    val local = stringResource(Res.string.account_local)
    return a?.let { ContactAccounts.label(it) }?.takeIf { it != "local" } ?: local
}

@Composable
private fun AccountPicker(a: ContactAccount?, accounts: List<ContactAccount>, onPick: (ContactAccount) -> Unit) {
    val c = BrainTheme.colors
    var open by remember { mutableStateOf(false) }
    val names = accounts.map { accountName(it) }
    Box {
        Text(accountName(a), style = BrainType.body, color = c.t1,
            modifier = Modifier.fillMaxWidth().clip(CircleShape).background(c.s2).clickable { open = true }.padding(horizontal = 16.dp, vertical = 12.dp))
        DropdownMenu(open, { open = false }) {
            accounts.forEachIndexed { i, x -> DropdownMenuItem(text = { Text(names[i]) }, onClick = { open = false; onPick(x) }) }
        }
    }
}

/** The contact photo: centre square, 720 px, JPEG — what DAVx⁵ uploads as the vCard PHOTO. */
object PhotoCrop {
    private const val SIZE = 720

    fun fromUri(ctx: android.content.Context, uri: Uri): ByteArray? = runCatching {
        val src = android.graphics.ImageDecoder.createSource(ctx.contentResolver, uri)
        square(android.graphics.ImageDecoder.decodeBitmap(src) { dec, info, _ ->
            dec.allocator = android.graphics.ImageDecoder.ALLOCATOR_SOFTWARE
            val m = maxOf(info.size.width, info.size.height)
            if (m > 2048) dec.setTargetSampleSize(m / 2048)
        })
    }.getOrNull()

    fun square(b: Bitmap): ByteArray {
        val side = minOf(b.width, b.height)
        val crop = Bitmap.createBitmap(b, (b.width - side) / 2, (b.height - side) / 2, side, side)
        val scaled = if (side > SIZE) crop.scale(SIZE, SIZE) else crop
        return ByteArrayOutputStream().use { scaled.compress(Bitmap.CompressFormat.JPEG, 85, it); it.toByteArray() }
    }
}
