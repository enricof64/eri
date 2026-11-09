package io.github.enricof64.eri.phone.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Close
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
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.phone.R
import io.github.enricof64.eri.phone.domain.ContactAccount
import io.github.enricof64.eri.phone.domain.ContactAccounts
import io.github.enricof64.eri.phone.domain.ContactDraft
import io.github.enricof64.eri.phone.domain.EmailField
import io.github.enricof64.eri.phone.domain.PhoneField
import io.github.enricof64.eri.phone.domain.PhoneLabel
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType

/**
 * The in-app contact editor (SPEC §189.18): name, numbers with labels, e-mails, company,
 * notes and — for a new contact with several — the account. No photo yet (the system's
 * editor still sets it). Saving writes ContactsContract directly.
 */
@Composable
fun ContactEditor(
    initial: ContactDraft,
    accounts: List<ContactAccount>,
    onSave: (ContactDraft) -> Unit,
    onCancel: () -> Unit,
) {
    val c = BrainTheme.colors
    var d by remember(initial) { mutableStateOf(if (initial.rawId == null && initial.account == null) initial.copy(account = accounts.firstOrNull()) else initial) }
    Column(Modifier.fillMaxSize().background(c.bg).statusBarsPadding().navigationBarsPadding().imePadding()) {
        Row(Modifier.fillMaxWidth().padding(horizontal = 4.dp, vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onCancel) { Icon(Icons.Rounded.Close, stringResource(R.string.cancel), tint = c.t1) }
            Text(stringResource(if (initial.rawId == null) R.string.new_contact else R.string.edit_contact), style = BrainType.screenTitle,
                color = c.t1, modifier = Modifier.weight(1f))
            BrainButton(stringResource(R.string.save), { onSave(d) }, enabled = d.valid, modifier = Modifier.padding(end = 12.dp))
        }
        Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            if (initial.rawId == null && accounts.size > 1) {
                Overline(stringResource(R.string.save_in))
                AccountPicker(d.account, accounts) { d = d.copy(account = it) }
            }
            OutlinedTextField(d.given, { d = d.copy(given = it) }, Modifier.fillMaxWidth(), label = { Text(stringResource(R.string.first_name)) }, singleLine = true)
            OutlinedTextField(d.family, { d = d.copy(family = it) }, Modifier.fillMaxWidth(), label = { Text(stringResource(R.string.last_name)) }, singleLine = true)
            Overline(stringResource(R.string.phones), Modifier.padding(top = 6.dp))
            d.phones.forEachIndexed { i, p ->
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedTextField(p.number, { v -> d = d.copy(phones = d.phones.toMutableList().also { it[i] = p.copy(number = v) }) },
                        Modifier.weight(1f), singleLine = true, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Phone))
                    LabelPicker(p.label) { l -> d = d.copy(phones = d.phones.toMutableList().also { it[i] = p.copy(label = l) }) }
                    IconButton(onClick = { d = d.copy(phones = d.phones.toMutableList().also { it.removeAt(i) }) }) {
                        Icon(Icons.Rounded.Close, stringResource(R.string.delete), tint = c.t3)
                    }
                }
            }
            AddRow(stringResource(R.string.add_phone)) { d = d.copy(phones = d.phones + PhoneField("")) }
            Overline(stringResource(R.string.emails), Modifier.padding(top = 6.dp))
            d.emails.forEachIndexed { i, e ->
                Row(verticalAlignment = Alignment.CenterVertically) {
                    OutlinedTextField(e.address, { v -> d = d.copy(emails = d.emails.toMutableList().also { it[i] = e.copy(address = v) }) },
                        Modifier.weight(1f), singleLine = true, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Email))
                    IconButton(onClick = { d = d.copy(emails = d.emails.toMutableList().also { it.removeAt(i) }) }) {
                        Icon(Icons.Rounded.Close, stringResource(R.string.delete), tint = c.t3)
                    }
                }
            }
            AddRow(stringResource(R.string.add_email)) { d = d.copy(emails = d.emails + EmailField("")) }
            OutlinedTextField(d.company, { d = d.copy(company = it) }, Modifier.fillMaxWidth(), label = { Text(stringResource(R.string.company)) }, singleLine = true)
            OutlinedTextField(d.notes, { d = d.copy(notes = it) }, Modifier.fillMaxWidth(), label = { Text(stringResource(R.string.notes)) }, minLines = 2)
            Text(stringResource(R.string.photo_later), style = BrainType.meta, color = c.t3)
            Spacer(Modifier.height(30.dp))
        }
    }
}

@Composable
private fun AddRow(label: String, onClick: () -> Unit) {
    val c = BrainTheme.colors
    Row(Modifier.clip(CircleShape).clickable(onClick = onClick).padding(horizontal = 6.dp, vertical = 6.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        Icon(Icons.Rounded.Add, null, tint = c.t2)
        Text(label, style = BrainType.label, color = c.t2)
    }
}

@Composable
private fun LabelPicker(l: PhoneLabel, onPick: (PhoneLabel) -> Unit) {
    val c = BrainTheme.colors
    var open by remember { mutableStateOf(false) }
    Text(stringResource(labelRes(l)), style = BrainType.label, color = c.t1,
        modifier = Modifier.clip(CircleShape).background(c.s2).clickable { open = true }.padding(horizontal = 10.dp, vertical = 8.dp))
    DropdownMenu(open, { open = false }) {
        PhoneLabel.entries.forEach { x -> DropdownMenuItem(text = { Text(stringResource(labelRes(x))) }, onClick = { open = false; onPick(x) }) }
    }
}

private fun labelRes(l: PhoneLabel) = when (l) {
    PhoneLabel.MOBILE -> R.string.label_mobile
    PhoneLabel.HOME -> R.string.label_home
    PhoneLabel.WORK -> R.string.label_work
    PhoneLabel.OTHER -> R.string.label_other
}

@Composable
private fun AccountPicker(a: ContactAccount?, accounts: List<ContactAccount>, onPick: (ContactAccount) -> Unit) {
    val c = BrainTheme.colors
    var open by remember { mutableStateOf(false) }
    val local = stringResource(R.string.account_local)
    fun name(x: ContactAccount?) = x?.let { ContactAccounts.label(it) }?.takeIf { it != "local" } ?: local
    Text(name(a), style = BrainType.body, color = c.t1,
        modifier = Modifier.fillMaxWidth().clip(CircleShape).background(c.s2).clickable { open = true }.padding(horizontal = 16.dp, vertical = 12.dp))
    DropdownMenu(open, { open = false }) {
        accounts.forEach { x -> DropdownMenuItem(text = { Text(name(x)) }, onClick = { open = false; onPick(x) }) }
    }
}
