// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.brainshell.sections

import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.BrainFontSize
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material.icons.rounded.MoreHoriz
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.brainshell.news.NewsAction
import io.github.enricof64.eri.brainshell.news.NewsController
import io.github.enricof64.eri.brainshell.news.NewsDesign
import io.github.enricof64.eri.brainshell.news.NewsNote
import io.github.enricof64.eri.brainshell.news.NewsPalette
import io.github.enricof64.eri.brainshell.news.NewsSnapshot
import io.github.enricof64.eri.brainshell.news.NewsTokens
import io.github.enricof64.eri.brainshell.news.NewsView
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.shared.news.NewsStory
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.datetime.LocalTime
import kotlinx.datetime.TimeZone
import kotlinx.datetime.toLocalDateTime
import org.jetbrains.compose.resources.stringResource

/**
 * ERI News (SPEC 606): the Android screen, drawn by both apps. The header with the orb and the edition line, the section chips
 * (and «Sub-topics…» inside a section), the top story as a card with its picture, the list under it with the section and topic labels,
 * a «⋯» / long-press menu (Open, like, not for me, less like this), pull to refresh, and the line of the latest newsletter.
 * The platform's part is a slot: [image] (Android: the thumbnails on disk; iOS: the session cache of [NewsImages]) and
 * [onOpenEdition]; opening a story, the queue of actions and the jobs are the [NewsController]'s hooks.
 */
@OptIn(androidx.compose.material3.ExperimentalMaterial3Api::class)
@Composable
fun NewsScreen(
    controller: NewsController,
    /** A story's picture, [wide] = the 2:1 crop of the top story; null = none (the placeholder colours show). */
    image: suspend (id: Long, wide: Boolean) -> ImageBitmap?,
    /** The «Read» button of the newsletter line: the conversation holding it (null = the news home). */
    onOpenEdition: (conversationId: String?) -> Unit,
    /** iOS reloads each time the section opens; Android's controller outlives it. */
    refreshOnOpen: Boolean = false,
) {
    val ui by controller.state.collectAsStateWithLifecycle()
    LaunchedEffect(controller) { if (!controller.start() && refreshOnOpen) controller.load(force = false) }
    val sUp = stringResource(Res.string.nw_note_up)
    val sDown = stringResource(Res.string.nw_note_down)
    val sLess = stringResource(Res.string.nw_note_less)
    val sOffline = stringResource(Res.string.nw_note_offline)
    val sTopicsError = stringResource(Res.string.news_topics_error)
    SnackMessage(
        when (ui.note) {
            NewsNote.UP -> sUp
            NewsNote.DOWN -> sDown
            NewsNote.LESS -> sLess
            NewsNote.OFFLINE -> sOffline
            NewsNote.TOPICS_ERROR -> sTopicsError
            null -> null
        },
        controller::noteShown,
    )

    val s = ui.snapshot
    val tk = NewsPalette.of(BrainTheme.colors.isDark)

    Box(
        Modifier
            .fillMaxSize()
            .background(c(tk.ground))
    ) {
        Column(Modifier.fillMaxSize()) {
            if (s == null && ui.refreshing) {
                Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                    CircularProgressIndicator()
                }
            } else if (s?.noProfile == true) {
                Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                    Column(horizontalAlignment = Alignment.CenterHorizontally, modifier = Modifier.padding(Space.lg)) {
                        Text(stringResource(Res.string.nw_no_profile), style = MaterialTheme.typography.bodyMedium, color = c(tk.text2))
                    }
                }
            } else {
                // Header: EriOrb + title + subtitle + refresh button
                Row(
                    Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 16.dp, vertical = 12.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(12.dp)
                ) {
                    EriOrb(size = 36.dp, animate = false)
                    Column(Modifier.weight(1f)) {
                        Text(
                            stringResource(Res.string.nw_title),
                            fontSize = BrainFontSize.s17,
                            fontWeight = FontWeight.Bold,
                            color = c(tk.text)
                        )
                        if (s != null) {
                            Text(
                                newsSubtitle(s, nowLocalTime(), nowMillis()),
                                fontSize = BrainFontSize.s12_5,
                                color = c(tk.text2),
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis
                            )
                        }
                    }
                    Box(
                        Modifier
                            .size(44.dp)
                            .clip(CircleShape)
                            .background(c(tk.buttonBg))
                            .clickable(role = Role.Button, onClickLabel = stringResource(Res.string.nw_refresh)) { controller.load(force = true, refreshServer = true) },
                        contentAlignment = Alignment.Center
                    ) {
                        Icon(
                            Icons.Rounded.Refresh,
                            contentDescription = stringResource(Res.string.nw_refresh),
                            tint = c(tk.buttonIcon),
                            modifier = Modifier.size(20.dp)
                        )
                    }
                }

                // Filter chips
                if (s != null) {
                    Row(
                        Modifier
                            .fillMaxWidth()
                            .horizontalScroll(rememberScrollState())
                            .padding(horizontal = 16.dp),
                        horizontalArrangement = Arrangement.spacedBy(8.dp)
                    ) {
                        // "Per te" chip
                        FilterChipContent(
                            selected = ui.filter == null,
                            label = stringResource(Res.string.nw_for_you),
                            onClick = { controller.setFilter(null) },
                            tk = tk
                        )
                        // Section filter chips
                        NewsView.filterChoices(s).forEach { choice ->
                            FilterChipContent(
                                selected = ui.filter == choice,
                                label = choice,
                                onClick = { controller.setFilter(choice) },
                                tk = tk
                            )
                        }
                        // Edit subtopics chip (only when a filter is selected)
                        ui.filter?.let { section ->
                            EditSubtopicsChip(
                                section = section,
                                topics = NewsView.topicsOf(s, section),
                                onSave = controller::saveTopics,
                                tk = tk
                            )
                        }
                    }
                }

                // Content with PullToRefreshBox
                if (s != null) {
                    PullToRefreshBox(
                        isRefreshing = ui.refreshing,
                        onRefresh = { controller.load(force = true, refreshServer = true) },
                        modifier = Modifier.fillMaxSize()
                    ) {
                        val page = NewsDesign.page(s, ui.filter)
                        val labels = NewsDesign.sectionLabels(page.featured, page.rest, ui.filter)
                        val topicLabels = NewsDesign.topicLabels(s, ui.filter, listOfNotNull(page.featured) + page.rest)
                            .map { l -> l?.let { topicText(it, ui.filter) } }
                        val footer = newsFooter(s, nowLocalTime())
                        val now = nowMillis()

                        if (page.featured == null && page.rest.isEmpty()) {
                            Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                                Column(horizontalAlignment = Alignment.CenterHorizontally, modifier = Modifier.padding(Space.lg)) {
                                    val noMsg = stringResource(if (ui.filter != null) Res.string.nw_empty_filter else Res.string.nw_empty)
                                    Text(noMsg, style = MaterialTheme.typography.bodyMedium, color = c(tk.text2))
                                }
                            }
                        } else {
                            LazyColumn(
                                Modifier
                                    .fillMaxHeight()
                                    .widthIn(max = 720.dp)
                                    .fillMaxWidth()
                                    .align(Alignment.TopCenter),
                                contentPadding = ListBottomPadding,
                                horizontalAlignment = Alignment.CenterHorizontally
                            ) {
                                // Featured card
                                if (page.featured != null) {
                                    item(key = "featured-${page.featured.id}") {
                                        FeaturedNewsCard(
                                            story = page.featured,
                                            now = now,
                                            image = image,
                                            onOpen = { controller.open(page.featured.id, storyUrl(page.featured)) },
                                            onFeedback = { controller.feedback(page.featured.id, it) },
                                            showLabel = ui.filter == null && page.featured.section.isNotBlank(),
                                            topicLabel = topicLabels.firstOrNull(),
                                            tk = tk
                                        )
                                    }
                                }

                                // List items with topic labels
                                page.rest.forEachIndexed { idx, story ->
                                    val sectionLabel = labels[idx]
                                    val topicLabel = if (topicLabels.size > idx + 1) topicLabels[idx + 1] else null
                                    if (topicLabel != null) item(key = "topic-${story.id}") {
                                            Text(
                                                topicLabel,
                                                fontSize = BrainFontSize.s11,
                                                fontWeight = FontWeight.SemiBold,
                                                letterSpacing = 0.08.em,
                                                color = c(tk.accent),
                                                modifier = Modifier
                                                    .fillMaxWidth()
                                                    .widthIn(max = 688.dp)
                                                    .padding(horizontal = 16.dp, vertical = 12.dp)
                                            )
                                    }
                                    item(key = story.id) {
                                        NewsListItem(
                                            story = story,
                                            label = sectionLabel,
                                            now = now,
                                            image = image,
                                            onOpen = { controller.open(story.id, storyUrl(story)) },
                                            onFeedback = { controller.feedback(story.id, it) },
                                            tk = tk
                                        )
                                    }
                                }

                                // Footer
                                if (footer != null) {
                                    item(key = "footer") {
                                        NewsFooterItem(
                                            text = footer,
                                            onClickRead = { onOpenEdition(s.conversationId) },
                                            tk = tk
                                        )
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun FilterChipContent(
    selected: Boolean,
    label: String,
    onClick: () -> Unit,
    tk: NewsTokens
) {
    // 34 dp pill, 48 dp touch target
    Box(
        Modifier
            .heightIn(min = 48.dp)
            .selectable(selected = selected, role = Role.Tab, onClick = onClick),
        contentAlignment = Alignment.Center
    ) {
        val pill = Modifier.height(34.dp).clip(RoundedCornerShape(17.dp))
        Box(
            (if (selected) pill.background(c(tk.chipSelectedBg))
            else pill.border(1.dp, c(tk.chipBorder), RoundedCornerShape(17.dp)))
                .padding(horizontal = 14.dp),
            contentAlignment = Alignment.Center
        ) {
            Text(
                label,
                fontSize = BrainFontSize.s13,
                fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Medium,
                color = c(if (selected) tk.chipSelectedText else tk.chipText)
            )
        }
    }
}

@Composable
private fun EditSubtopicsChip(
    section: String,
    topics: List<String>,
    onSave: (section: String, text: String) -> Unit,
    tk: NewsTokens
) {
    var dialogOpen by remember { mutableStateOf(false) }

    Box(
        Modifier
            .heightIn(min = 48.dp)
            .clickable { dialogOpen = true },
        contentAlignment = Alignment.Center
    ) {
        Box(
            Modifier
                .height(34.dp)
                .clip(RoundedCornerShape(17.dp))
                .border(1.dp, c(tk.chipBorder), RoundedCornerShape(17.dp))
                .padding(horizontal = 14.dp),
            contentAlignment = Alignment.Center
        ) {
            Row(
                Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(4.dp)
            ) {
                Text(
                    stringResource(Res.string.news_topics_edit),
                    fontSize = BrainFontSize.s13,
                    fontWeight = FontWeight.Medium,
                    color = c(tk.chipText)
                )
                Icon(
                    Icons.Rounded.Edit,
                    contentDescription = null,
                    tint = c(tk.chipText),
                    modifier = Modifier.size(14.dp)
                )
            }
        }
    }

    if (dialogOpen) {
        var topicsText by remember { mutableStateOf(topics.joinToString(", ")) }

        androidx.compose.material3.AlertDialog(
            onDismissRequest = { dialogOpen = false },
            title = {
                Text(stringResource(Res.string.news_topics_title, section))
            },
            text = {
                Column {
                    androidx.compose.material3.OutlinedTextField(
                        value = topicsText,
                        onValueChange = { topicsText = it },
                        modifier = Modifier.fillMaxWidth(),
                        supportingText = {
                            Text(stringResource(Res.string.news_topics_hint), fontSize = BrainFontSize.s12)
                        }
                    )
                }
            },
            confirmButton = {
                androidx.compose.material3.TextButton(
                    onClick = {
                        onSave(section, topicsText)
                        dialogOpen = false
                    }
                ) {
                    Text(stringResource(Res.string.news_save))
                }
            },
            dismissButton = {
                androidx.compose.material3.TextButton(
                    onClick = { dialogOpen = false }
                ) {
                    Text(stringResource(Res.string.news_cancel))
                }
            }
        )
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun FeaturedNewsCard(
    story: NewsStory,
    now: Long,
    image: suspend (Long, Boolean) -> ImageBitmap?,
    onOpen: () -> Unit,
    onFeedback: (NewsAction) -> Unit,
    showLabel: Boolean,
    topicLabel: String? = null,
    tk: NewsTokens
) {
    val thumb by produceState<ImageBitmap?>(null, story.id, image) { value = image(story.id, true) }
    var menuOpen by remember { mutableStateOf(false) }

    Box(
        Modifier
            .widthIn(max = 688.dp)
            .fillMaxWidth()
            .padding(horizontal = 16.dp, vertical = 8.dp)
            .clip(RoundedCornerShape(Radii.tile))
            .background(c(tk.featured))
            .combinedClickable(
                onClick = onOpen,
                onLongClick = { menuOpen = true },
                onLongClickLabel = stringResource(Res.string.news_more_actions)
            )
    ) {
        Column {
            // Image
            Box(
                Modifier
                    .fillMaxWidth()
                    .height(168.dp)
                    .background(Brush.linearGradient(listOf(c(tk.placeholderA), c(tk.placeholderB))))
            ) {
                if (thumb != null) {
                    Image(
                        bitmap = thumb!!,
                        contentDescription = null,
                        modifier = Modifier.fillMaxSize(),
                        contentScale = ContentScale.Crop
                    )
                }
            }

            // Body
            Column(
                Modifier.padding(start = 14.dp, end = 14.dp, top = 12.dp, bottom = 14.dp),
                verticalArrangement = Arrangement.spacedBy(6.dp)
            ) {
                // Topic label
                if (topicLabel != null) {
                    Text(
                        topicLabel,
                        fontSize = BrainFontSize.s11_5,
                        fontWeight = FontWeight.SemiBold,
                        letterSpacing = 0.08.em,
                        color = c(tk.accent)
                    )
                }

                // Section label
                val label = if (showLabel && story.section.isNotBlank()) {
                    stringResource(Res.string.nw_featured_in, story.section.uppercase())
                } else {
                    stringResource(Res.string.nw_featured)
                }
                Text(
                    label,
                    fontSize = BrainFontSize.s11_5,
                    fontWeight = FontWeight.SemiBold,
                    letterSpacing = 0.08.em,
                    color = c(tk.accent)
                )

                // Headline
                Text(
                    story.title,
                    fontFamily = FontFamily.Serif,
                    fontSize = BrainFontSize.s21,
                    fontWeight = FontWeight.SemiBold,
                    lineHeight = 26.sp,
                    color = c(tk.text)
                )

                // Summary
                val summaryText = story.summary.ifBlank { story.why }
                if (summaryText.isNotBlank()) {
                    Text(
                        summaryText,
                        fontSize = BrainFontSize.s13_5,
                        color = c(tk.summary),
                        maxLines = 2,
                        overflow = TextOverflow.Ellipsis
                    )
                }

                // Meta row
                Row(
                    Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(6.dp)
                ) {
                    val firstFeed = story.sources.firstOrNull { it.feed.isNotBlank() }?.feed
                    if (firstFeed != null) {
                        Box(
                            Modifier
                                .size(16.dp)
                                .clip(RoundedCornerShape(Radii.micro))
                                .background(c(tk.badgeBg)),
                            contentAlignment = Alignment.Center
                        ) {
                            Text(
                                NewsDesign.badge(firstFeed),
                                fontSize = BrainFontSize.s11,
                                fontWeight = FontWeight.Bold,
                                color = c(tk.badgeText)
                            )
                        }
                    }
                    Text(
                        newsMeta(story, now),
                        fontSize = BrainFontSize.s12,
                        color = c(tk.text3),
                        modifier = Modifier.weight(1f)
                    )
                    MoreButton(
                        onClickLabel = stringResource(Res.string.nw_more_actions_for, story.title),
                        onClick = { menuOpen = true },
                        tk = tk
                    )
                }
            }
        }

        StoryMenu(menuOpen, story, { menuOpen = false }, onOpen, onFeedback)
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun NewsListItem(
    story: NewsStory,
    label: String?,
    now: Long,
    image: suspend (Long, Boolean) -> ImageBitmap?,
    onOpen: () -> Unit,
    onFeedback: (NewsAction) -> Unit,
    tk: NewsTokens
) {
    val thumb by produceState<ImageBitmap?>(null, story.id, image) { value = image(story.id, false) }
    var menuOpen by remember { mutableStateOf(false) }

    Box(
        Modifier
            .widthIn(max = 688.dp)
            .fillMaxWidth()
            .padding(horizontal = 16.dp)
            .combinedClickable(
                onClick = onOpen,
                onLongClick = { menuOpen = true },
                onLongClickLabel = stringResource(Res.string.news_more_actions)
            )
    ) {
        Column {
            HorizontalDivider(color = c(tk.divider), thickness = 1.dp)

            Row(
                Modifier
                    .fillMaxWidth()
                    .padding(vertical = 12.dp),
                horizontalArrangement = Arrangement.spacedBy(12.dp),
                verticalAlignment = Alignment.Top
            ) {
                Column(
                    Modifier
                        .weight(1f)
                        .fillMaxWidth(),
                    verticalArrangement = Arrangement.spacedBy(4.dp)
                ) {
                    // Section label
                    if (label != null) {
                        Text(
                            label,
                            fontSize = BrainFontSize.s11,
                            fontWeight = FontWeight.SemiBold,
                            letterSpacing = 0.08.em,
                            color = c(tk.tones[NewsDesign.sectionTone(story.section)])
                        )
                    }

                    // Title
                    Text(
                        story.title,
                        fontSize = BrainFontSize.s15,
                        fontWeight = if (story.state != "read") FontWeight.SemiBold else FontWeight.Normal,
                        lineHeight = 19.5.sp,
                        maxLines = 2,
                        overflow = TextOverflow.Ellipsis,
                        color = if (story.state == "read") c(tk.text3) else c(tk.text)
                    )

                    // Meta row
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(4.dp)
                    ) {
                        Text(
                            newsMeta(story, now),
                            fontSize = BrainFontSize.s12,
                            color = c(tk.text3),
                            modifier = Modifier.weight(1f)
                        )
                        MoreButton(
                            onClickLabel = stringResource(Res.string.nw_more_actions_for, story.title),
                            onClick = { menuOpen = true },
                            tk = tk
                        )
                    }
                }

                // Thumbnail
                Box(
                    Modifier
                        .size(72.dp)
                        .clip(RoundedCornerShape(Radii.row))
                        .background(Brush.linearGradient(listOf(c(tk.placeholderA), c(tk.placeholderB))))
                ) {
                    if (thumb != null) {
                        Image(
                            bitmap = thumb!!,
                            contentDescription = null,
                            modifier = Modifier.fillMaxSize(),
                            contentScale = ContentScale.Crop
                        )
                    }
                }
            }
        }

        StoryMenu(menuOpen, story, { menuOpen = false }, onOpen, onFeedback)
    }
}

@Composable
private fun NewsFooterItem(
    text: String,
    onClickRead: () -> Unit,
    tk: NewsTokens
) {
    Row(
        Modifier
            .widthIn(max = 688.dp)
            .fillMaxWidth()
            .padding(horizontal = 16.dp, vertical = 12.dp)
            .clip(RoundedCornerShape(Radii.panel))
            .background(c(tk.footerBg))
            .padding(horizontal = 12.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(10.dp)
    ) {
        EriOrb(size = 22.dp, animate = false)
        Text(
            text,
            fontSize = BrainFontSize.s13,
            color = c(tk.footerText),
            modifier = Modifier.weight(1f)
        )
        // 36 dp pill, 48 dp touch target
        Box(
            Modifier
                .heightIn(min = 48.dp)
                .clickable(role = Role.Button, onClickLabel = stringResource(Res.string.nw_read_newsletter)) { onClickRead() },
            contentAlignment = Alignment.Center
        ) {
            Box(
                Modifier
                    .height(36.dp)
                    .clip(RoundedCornerShape(Radii.panel))
                    .background(c(tk.chipSelectedBg))
                    .padding(horizontal = 14.dp),
                contentAlignment = Alignment.Center
            ) {
                Text(
                    stringResource(Res.string.nw_read),
                    fontSize = BrainFontSize.s13,
                    fontWeight = FontWeight.SemiBold,
                    color = c(tk.chipSelectedText)
                )
            }
        }
    }
}

@Composable
private fun MoreButton(
    onClickLabel: String,
    onClick: () -> Unit,
    tk: NewsTokens
) {
    IconButton(onClick = onClick, modifier = Modifier.size(48.dp)) {
        Icon(
            Icons.Rounded.MoreHoriz,
            contentDescription = onClickLabel,
            tint = c(tk.text3),
            modifier = Modifier.size(20.dp)
        )
    }
}

/** Long-press / «⋯» actions on a story (they replaced the always-visible 👍/👎 chips). */
@Composable
private fun StoryMenu(
    expanded: Boolean,
    story: NewsStory,
    onDismiss: () -> Unit,
    onOpen: () -> Unit,
    onFeedback: (NewsAction) -> Unit
) {
    DropdownMenu(expanded = expanded, onDismissRequest = onDismiss) {
        DropdownMenuItem(text = { Text(stringResource(Res.string.news_open)) }, onClick = { onDismiss(); onOpen() })
        DropdownMenuItem(
            text = { Text((if (story.feedback == "up") "✓ " else "") + stringResource(Res.string.nw_menu_up)) },
            onClick = { onDismiss(); onFeedback(NewsAction.UP) }
        )
        DropdownMenuItem(text = { Text(stringResource(Res.string.nw_menu_down)) }, onClick = { onDismiss(); onFeedback(NewsAction.DOWN) })
        DropdownMenuItem(text = { Text(stringResource(Res.string.news_less)) }, onClick = { onDismiss(); onFeedback(NewsAction.LESS) })
    }
}

/** A palette token (ARGB) as a Compose colour. */
private fun c(v: Long) = Color(v)

/** The address a story opens: its own, else its first source's (a story without one opens nothing). */
private fun storyUrl(s: NewsStory): String = s.url.ifBlank { s.sources.firstOrNull { it.url.isNotBlank() }?.url.orEmpty() }

private fun nowMillis(): Long = kotlin.time.Clock.System.now().toEpochMilliseconds()

private fun nowLocalTime(): LocalTime = kotlin.time.Clock.System.now().toLocalDateTime(TimeZone.currentSystemDefault()).time

/** «Edizione della sera · aggiornato 2 min fa» (+ « · offline»), as the header's second line. */
@Composable
private fun newsSubtitle(s: NewsSnapshot, now: LocalTime, nowMs: Long): String {
    val edition = stringResource(
        when (NewsView.edition(s.editions, now)) {
            "morning" -> Res.string.news_edition_morning
            "evening" -> Res.string.news_edition_evening
            else -> Res.string.nw_title
        },
    )
    val updated = if (s.updatedAt <= 0) "" else when (val a = NewsView.ageOfMs((nowMs - s.updatedAt).coerceAtLeast(0), yesterday = false)) {
        NewsView.Age.Now, NewsView.Age.Yesterday, null -> stringResource(Res.string.nw_updated_now)
        is NewsView.Age.Minutes -> stringResource(Res.string.nw_updated_min, a.n)
        is NewsView.Age.Hours -> stringResource(Res.string.nw_updated_hour, a.n)
        is NewsView.Age.Days -> stringResource(Res.string.nw_updated_day, a.n)
    }
    val offline = if (s.failed) stringResource(Res.string.nw_offline) else ""
    return listOf(edition, updated, offline).filter { it.isNotBlank() }.joinToString(" · ")
}

/** «Financial Times · 2 h · 3 fonti» (the count only when several sources). */
@Composable
private fun newsMeta(story: NewsStory, nowMs: Long): String {
    val ago = when (val a = NewsView.age(story.published, nowMs)) {
        null -> ""
        NewsView.Age.Now -> stringResource(Res.string.nw_ago_now)
        is NewsView.Age.Minutes -> stringResource(Res.string.nw_ago_min, a.n)
        is NewsView.Age.Hours -> stringResource(Res.string.nw_ago_hour, a.n)
        NewsView.Age.Yesterday -> stringResource(Res.string.nw_ago_yesterday)
        is NewsView.Age.Days -> stringResource(Res.string.nw_ago_day, a.n)
    }
    val n = NewsDesign.sourceCount(story)
    return listOf(NewsDesign.firstFeed(story), ago, if (n > 1) stringResource(Res.string.nw_sources, n) else "")
        .filter { it.isNotBlank() }
        .joinToString(" · ")
}

/** «La newsletter della sera è pronta · 8 notizie», or null when no newsletter conversation exists yet. */
@Composable
private fun newsFooter(s: NewsSnapshot, now: LocalTime): String? {
    val n = NewsDesign.digestCount(s)
    if (n <= 0) return null
    val which = stringResource(
        when (NewsView.edition(s.editions, now)) {
            "morning" -> Res.string.nw_newsletter_morning
            "evening" -> Res.string.nw_newsletter_evening
            else -> Res.string.nw_newsletter
        },
    )
    return stringResource(Res.string.nw_footer, which, if (n == 1) stringResource(Res.string.nw_story_one) else stringResource(Res.string.nw_story_many, n))
}

/** The label over the first story of a topic: the topic in capitals, or «MORE IN <SECTION>». */
@Composable
private fun topicText(l: NewsDesign.TopicLabel, filter: String?): String =
    l.topic?.uppercase() ?: stringResource(Res.string.nw_rest_in, filter.orEmpty().uppercase())
