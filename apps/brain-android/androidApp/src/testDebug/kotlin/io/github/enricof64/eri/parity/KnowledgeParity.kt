// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.parity

import androidx.compose.runtime.Composable
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.model.Birthday
import io.github.enricof64.eri.shared.model.Birthdays
import io.github.enricof64.eri.shared.model.ContactActivity
import io.github.enricof64.eri.shared.model.ContactDetail
import io.github.enricof64.eri.shared.model.ContactField
import io.github.enricof64.eri.shared.model.ContactNote
import io.github.enricof64.eri.shared.model.ContactSummary
import io.github.enricof64.eri.shared.model.FileDoc
import io.github.enricof64.eri.shared.model.FileHit
import io.github.enricof64.eri.shared.model.FileSource
import io.github.enricof64.eri.shared.model.GraphEntity
import io.github.enricof64.eri.shared.model.GraphMemory
import io.github.enricof64.eri.shared.model.GraphNode
import io.github.enricof64.eri.shared.model.Reminder
import io.github.enricof64.eri.shared.model.WikiDoc
import io.github.enricof64.eri.shared.model.WikiDocEntry
import io.github.enricof64.eri.shared.model.WikiHit
import io.github.enricof64.eri.shared.model.WikiNotebook
import io.github.enricof64.eri.ui.sections.ContactsViewModel
import io.github.enricof64.eri.ui.sections.FilesViewModel
import io.github.enricof64.eri.ui.sections.GraphViewModel
import io.github.enricof64.eri.ui.sections.WikiViewModel
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import java.time.LocalDate

/**
 * The «Conoscenza» sections of Altro (Contatti, Documenti, Wiki, Grafo; SPEC 602) on invented data. [rememberKnowledgePreview] gives the
 * action that puts the sample state of one shot into the section's view model (the test repeats it until the shot is taken).
 * Android's view models keep these names and `preview` signatures, so this file is the same before and after the sections move.
 */
@Composable
fun rememberKnowledgePreview(shot: String?): (() -> Unit)? {
    if (shot == null) return null
    val app = LocalContext.current.container
    return when (shot) {
        "contacts", "contact-detail" -> { val vm = viewModel { ContactsViewModel(app) }; { KnowledgeFx.contacts(vm, shot == "contact-detail") } }
        "files", "file-detail" -> { val vm = viewModel { FilesViewModel(app) }; { KnowledgeFx.files(vm, shot == "file-detail") } }
        "wiki", "wiki-folder", "wiki-search", "wiki-page" -> { val vm = viewModel { WikiViewModel(app) }; { KnowledgeFx.wiki(vm, shot) } }
        "graph", "graph-entity" -> { val vm = viewModel { GraphViewModel(app) }; { KnowledgeFx.graph(vm, shot == "graph-entity") } }
        else -> null
    }
}

private object KnowledgeFx {
    private val today = LocalDate.now()
    private fun d(plus: Long) = today.plusDays(plus).toString()

    private val people = listOf(
        ContactSummary("c1", completeName = "Alex Rivera", job = "Architect", company = "Studio Nord"),
        ContactSummary("c2", completeName = "Sam Doe", description = "Neighbour, board games"),
        ContactSummary("c3", completeName = "Dr. Kim Lee", job = "Dentist"),
        ContactSummary("c4", completeName = "Robin Park"),
    )

    fun contacts(vm: ContactsViewModel, detail: Boolean) {
        val bd = Birthdays(
            today = listOf(Birthday("b1", name = "Sam Doe", age = 41)),
            reminders = listOf(Reminder("r1", title = "Call Alex about the plans", nextExpectedDate = d(2))),
        )
        if (!detail) { vm.preview(people, bd); return }
        val born = today.plusDays(9).withYear(1988).toString()
        val contact = JsonObject(mapOf(
            "complete_name" to JsonPrimitive("Alex Rivera"),
            "information" to JsonObject(mapOf("dates" to JsonObject(mapOf("birthdate" to JsonObject(mapOf(
                "date" to JsonPrimitive(born), "age" to JsonPrimitive(37), "is_year_unknown" to JsonPrimitive(false),
            )))))),
        ))
        val d = ContactDetail(
            contact = contact,
            fields = listOf(ContactField("email", "Email", "alex@example.org"), ContactField("phone", "Mobile", "+39 000 000 0000")),
            activities = listOf(ContactActivity("a1", summary = "Lunch", description = "Talked about the roof", happenedAt = d(-6))),
            notes = listOf(ContactNote("n1", body = "<p>Prefers messages to calls.</p>", createdAt = d(-20))),
            reminders = listOf(Reminder("r1", title = "Send the drawings", nextExpectedDate = d(3))),
            tags = listOf("friends", "work"),
        )
        vm.preview(people, bd, people[0], d)
    }

    private val hits = listOf(
        FileHit("p1", "Internet contract", "paperless", "sample", snippet = "Monthly fee 29.90, renews every year.\nCancel with 30 days notice."),
        FileHit("n1", "Wifi codes.md", "nextcloud", "sample", snippet = "Guest network: plants-guest"),
        FileHit("w1", "Roof plans", "siyuan", "sam", snippet = "Slate tiles, 38 m2, two quotes"),
    )

    fun files(vm: FilesViewModel, detail: Boolean) {
        if (!detail) { vm.preview(FileSource.PAPERLESS, hits, null, null); return }
        vm.preview(
            FileSource.ALL, hits, hits[0],
            FileDoc("p1", "Internet contract", "paperless", "sample", chunks = 3, text = "Monthly fee 29.90.\n\nThe contract renews every year unless cancelled with 30 days notice.", truncated = true, link = "https://example.org/doc/1"),
        )
    }

    private val books = listOf(WikiNotebook("nb1", "Home"), WikiNotebook("nb2", "Projects"))
    private val entries = listOf(
        WikiDocEntry("d1", "Appliances", "/Appliances", children = 3),
        WikiDocEntry("d2", "Wifi and network", "/Wifi and network"),
        WikiDocEntry("d3", "Garden calendar", "/Garden calendar", children = 1),
    )

    fun wiki(vm: WikiViewModel, shot: String) = when (shot) {
        "wiki" -> vm.preview(books, books[0], listOf("Home"), entries)
        "wiki-folder" -> vm.preview(books, books[0], listOf("Home", "Appliances"), entries.take(2))
        "wiki-search" -> vm.preview(
            books, books[0], listOf("Home"), entries,
            hits = listOf(
                WikiHit("d2", "Wifi and network", "/Home/Wifi and network", notebookName = "Home", snippet = "Router in the hall cupboard"),
                WikiHit("d9", "Boiler", "/Home/Appliances/Boiler", notebookName = "Home", snippet = "Service every October"),
            ),
        )
        else -> vm.preview(
            books, books[0], listOf("Home"), entries, openId = "d2", openTitle = "Wifi and network",
            doc = WikiDoc("d2", "nb1", "Wifi and network", "/Home/Wifi and network", "# Wifi and network\n\n- Router: hall cupboard\n- Guest network: **plants-guest**\n\nReset the router every *spring*.", truncated = true, link = "https://example.org/wiki/d2"),
        )
    }

    private val nodes = listOf(
        GraphNode("Alex Rivera", "Person", mentions = 12, degree = 5),
        GraphNode("Studio Nord", "Organization", mentions = 7, degree = 3),
        GraphNode("Lisbon", "Place", mentions = 4, degree = 2),
        GraphNode("Roof plans", "Document", mentions = 3, degree = 1),
        GraphNode("Garden party", "Event", mentions = 2, degree = 2),
    )

    fun graph(vm: GraphViewModel, entity: Boolean) {
        if (!entity) { vm.preview(nodes, emptyList(), null); return }
        vm.preview(
            nodes, listOf("Studio Nord", "Alex Rivera"),
            GraphEntity(
                entity = nodes[0],
                related = listOf(
                    GraphNode("Studio Nord", "Organization", relation = "works at", outgoing = true, weight = 3.0),
                    GraphNode("Sam Doe", "Person", relation = "friend of", outgoing = false),
                    GraphNode("Lisbon", "Place", outgoing = true),
                ),
                documents = listOf(GraphNode("Roof plans", "Document", hpath = "/Home/Projects/Roof plans")),
                memories = listOf(GraphMemory("m1", "Alex prefers messages to calls")),
            ),
        )
    }
}
