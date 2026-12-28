// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.sections

import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.phone.people.PersonPageHost
import io.github.enricof64.eri.phone.people.SecretPersonPageCache
import io.github.enricof64.eri.security.KeystoreSecretStorage
import io.github.enricof64.eri.shared.net.LazyPeopleTransport
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.AppContainer
import io.github.enricof64.eri.brainshell.sections.ApiKnowledgeBackend
import io.github.enricof64.eri.brainshell.sections.ContactsController
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.model.Birthdays
import io.github.enricof64.eri.shared.model.ContactDetail
import io.github.enricof64.eri.shared.model.ContactSummary
import io.github.enricof64.eri.ui.today.ItFormat
import java.time.LocalDate
import io.github.enricof64.eri.brainshell.sections.ContactsScreen as SharedContactsScreen

/**
 * Contatti is `:core:brainshell`'s `ContactsScreen` (SPEC 602); this is Android's part: the view model that holds its controller, and how
 * dates read here («today», «3 days ago»).
 */
class ContactsViewModel(app: AppContainer) : SectionViewModel(app) {
    val controller = ContactsController(ApiKnowledgeBackend { repo.api() }.let { b -> app.offlinePack?.wrap(b) ?: b }, viewModelScope) { LocalDate.now().toString() }

    init { controller.start() }
    override fun onProfileChanged() = controller.reset()

    /** Debug design gallery and the parity shots: fixed sample data, no server. */
    internal fun preview(list: List<ContactSummary>, birthdays: Birthdays? = null, selected: ContactSummary? = null, detail: ContactDetail? = null) =
        controller.preview(list, birthdays, selected, detail)
}

@Composable
fun ContactsScreen() {
    val ctx = LocalContext.current
    val app = ctx.container
    val vm = viewModel { ContactsViewModel(app) }
    // the person page: the way to the server, the saved copy of a card (encrypted, per profile), the summary's language, and the phone's own editor
    val profileState by app.profiles.state.collectAsStateWithLifecycle()
    val profileId = profileState.active?.id
    val people = remember(profileId) {
        PersonPageHost(
            transport = LazyPeopleTransport { app.sections.people() },
            cache = SecretPersonPageCache(KeystoreSecretStorage(ctx.applicationContext), profileId, System::currentTimeMillis),
            lang = java.util.Locale.getDefault().language,
            editContact = { name -> PhoneContactEditor.open(ctx, name) },
        )
    }
    SharedContactsScreen(vm.controller, dayLabel = { ItFormat.relativeDay(it) }, people = people)
}
