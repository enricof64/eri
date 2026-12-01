// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Menu
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.kanban.Board
import io.github.enricof64.eri.kanban.BoardConflict
import io.github.enricof64.eri.kanban.BoardController
import io.github.enricof64.eri.kanban.BoardSource
import io.github.enricof64.eri.kanban.BoardUnavailable
import io.github.enricof64.eri.kanban.BoardView
import io.github.enricof64.eri.kanban.MoveResult
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.tasks.data.TasksApi
import io.github.enricof64.eri.tasks.data.WorkProjectRef
import io.github.enricof64.eri.tasks.data.WorkTaskRules
import io.github.enricof64.eri.tasks.resources.Res
import io.github.enricof64.eri.tasks.resources.menu
import io.github.enricof64.eri.tasks.resources.project_board_unavailable
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource
import kotlin.uuid.ExperimentalUuidApi
import kotlin.uuid.Uuid

/** The adapter between ERI Board and the task API's gateway routes: JSON in, contract out; 409/422 become [BoardConflict]. */
@OptIn(ExperimentalUuidApi::class)
class ProjectBoardSource(private val api: TasksApi, private val project: WorkProjectRef) : BoardSource {
    private suspend fun <T> mapped(block: suspend () -> T): T = try { block() } catch (e: BrainApiException) {
        throw when {
            e.status == 503 || e.status == 404 || e.status == 405 -> BoardUnavailable(e.message ?: "")
            e.status == 409 || e.code == "board.rank" -> BoardConflict(e.message ?: "")
            else -> e
        }
    }

    override suspend fun board(since: String?, assignee: String?, query: String?): Board =
        mapped { api.boardJson(project.space.id, project.id, since, assignee, query) }
            .let { BrainJson.decodeFromString(Board.serializer(), it) }

    override suspend fun move(cardId: String, status: String, before: String?, version: Int?): MoveResult =
        mapped { api.moveJson(project.space.id, cardId, status, before, version) }
            .let { BrainJson.decodeFromString(MoveResult.serializer(), it) }

    override suspend fun create(title: String, status: String) {
        mapped { api.createCard(project.space.id, project.id, title, status, Uuid.random().toString()) }
    }
}

/**
 * A work project's board inside ERI Task (SPEC §778.5): the SAME editable board as ERI Work, by the person's rights.
 * The personal lists keep no columns. A card opens in ERI Brain (the full sheet stays there).
 */
@Composable
fun ProjectBoardScreen(api: TasksApi, project: WorkProjectRef, onMenu: () -> Unit) {
    val c = BrainTheme.colors
    val scope = rememberCoroutineScope()
    val uri = LocalUriHandler.current
    val controller = remember(project.id) { BoardController(ProjectBoardSource(api, project), scope) }
    Column(Modifier.fillMaxSize().background(c.bg).statusBarsPadding()) {
        Row(Modifier.fillMaxWidth().padding(start = 6.dp, end = 16.dp, top = 6.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onMenu) { Icon(Icons.Rounded.Menu, stringResource(Res.string.menu), tint = c.t1) }
            Text(project.name.orEmpty(), style = BrainType.screenTitle.copy(fontSize = BrainType.screenTitle.fontSize * 0.8f), color = c.t1, modifier = Modifier.weight(1f))
        }
        BoardView(
            controller,
            onOpenCard = { card -> WorkTaskRules.cardLink(project.space.id, card.id)?.let { runCatching { uri.openUri(it) } } },
            unavailable = { Text(stringResource(Res.string.project_board_unavailable), style = BrainType.bodySmall, color = c.t2, modifier = Modifier.padding(16.dp)) },
        )
    }
}
