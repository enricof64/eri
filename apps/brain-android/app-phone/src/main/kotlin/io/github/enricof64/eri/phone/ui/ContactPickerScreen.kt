// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Close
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
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.phone.R
import io.github.enricof64.eri.phone.domain.ContactPicker
import io.github.enricof64.eri.phone.domain.PhoneContact
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.phone.resources.*

/**
 * «Add to existing contact» (SPEC §319): pick the contact [number] is to be added to — search by
 * name or number, rows with the photo as in Contatti. The editor then opens on that contact.
 */
@Composable
fun ContactPickerScreen(number: String, contacts: List<PhoneContact>, onPick: (PhoneContact) -> Unit, onCancel: () -> Unit) {
    val c = BrainTheme.colors
    var q by rememberSaveable { mutableStateOf("") }
    val shown = remember(contacts, q) { ContactPicker.filter(contacts.filter { it.id >= 0 }, q) }
    Column(Modifier.fillMaxSize().background(c.bg).statusBarsPadding().navigationBarsPadding()) {
        Row(Modifier.fillMaxWidth().padding(horizontal = 4.dp, vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onCancel) { Icon(Icons.Rounded.Close, stringResource(Res.string.cancel), tint = c.t1) }
            Column(Modifier.weight(1f)) {
                Text(stringResource(Res.string.pick_contact), style = BrainType.screenTitle, color = c.t1)
                if (number.isNotBlank()) Text(number, style = BrainType.meta, color = c.t3)
            }
        }
        OutlinedTextField(q, { q = it }, Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 4.dp), singleLine = true,
            label = { Text(stringResource(Res.string.pick_contact_search)) })
        if (shown.isEmpty()) Text(stringResource(Res.string.pick_contact_none), style = BrainType.body, color = c.t3, modifier = Modifier.padding(20.dp))
        LazyColumn(Modifier.fillMaxSize(), verticalArrangement = Arrangement.spacedBy(0.dp)) {
            items(shown, key = { it.id }) { ct ->
                Row(Modifier.fillMaxWidth().clickable { onPick(ct) }.heightIn(min = 56.dp).padding(horizontal = 20.dp, vertical = 9.dp),
                    verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp)) {
                    ContactAvatar(ct.name, 40.dp, photoUri = ct.photoUri, originKey = ct.name, flat = true)
                    Column(Modifier.weight(1f)) {
                        Text(ct.name, style = BrainType.body.copy(fontWeight = FontWeight.Medium, fontSize = 15.sp), color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        ct.numbers.firstOrNull()?.let { Text(it, style = BrainType.meta, color = c.t3, maxLines = 1) }
                    }
                }
            }
        }
    }
}
