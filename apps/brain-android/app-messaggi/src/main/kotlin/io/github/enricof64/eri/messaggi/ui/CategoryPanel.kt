package io.github.enricof64.eri.messaggi.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FilterChipDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.messaggi.R
import androidx.compose.ui.res.stringResource
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType

/**
 * The category list used both as the permanent left rail (wide/open-Fold layout) and as the
 * sheet content behind the narrow layout's drawer. [categories] is whatever
 * [io.github.enricof64.eri.messaggi.domain.RoomAccumulator.categories] discovered on the live
 * homeserver — one entry per bridged account's Matrix space — plus the always-present "all"
 * entry (`null`), never a hard-coded list: a new bridge (Instagram, Messenger, ...) shows up here
 * automatically once it has its own space, with no change to this file.
 */
@Composable
fun CategoryList(
    categories: List<String>,
    selected: String?,
    onSelect: (String?) -> Unit,
    modifier: Modifier = Modifier,
) {
    Column(modifier.padding(vertical = 8.dp)) {
        CategoryRow(stringResource(R.string.category_all), isSelected = selected == null, onClick = { onSelect(null) })
        categories.forEach { category ->
            CategoryRow(shortCategoryLabel(category), isSelected = selected == category, onClick = { onSelect(category) })
        }
    }
}

@Composable
private fun CategoryRow(label: String, isSelected: Boolean, onClick: () -> Unit) {
    val c = BrainTheme.colors
    Row(
        Modifier.fillMaxWidth().clickable(onClick = onClick)
            .background(if (isSelected) c.aquaContainer else c.bg)
            .padding(horizontal = 16.dp, vertical = 12.dp),
        horizontalArrangement = Arrangement.Start,
    ) {
        Text(
            label, style = BrainType.body, maxLines = 1, overflow = TextOverflow.Ellipsis,
            color = if (isSelected) c.aqua else c.t2,
            fontWeight = if (isSelected) FontWeight.SemiBold else FontWeight.Normal,
        )
    }
}

/** The narrow (cover-screen) equivalent: a horizontal scrollable row of chips, same categories. */
@Composable
fun CategoryChipsRow(categories: List<String>, selected: String?, onSelect: (String?) -> Unit, modifier: Modifier = Modifier) {
    LazyRow(
        modifier.fillMaxWidth(),
        contentPadding = PaddingValues(horizontal = 16.dp),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        item {
            CategoryChip(stringResource(R.string.category_all), selected == null) { onSelect(null) }
        }
        items(categories) { category ->
            CategoryChip(shortCategoryLabel(category), selected == category) { onSelect(category) }
        }
    }
}

@Composable
private fun CategoryChip(label: String, isSelected: Boolean, onClick: () -> Unit) {
    val c = BrainTheme.colors
    FilterChip(
        selected = isSelected,
        onClick = onClick,
        label = { Text(label, style = BrainType.label, maxLines = 1, overflow = TextOverflow.Ellipsis) },
        shape = RoundedCornerShape(999.dp),
        colors = FilterChipDefaults.filterChipColors(
            containerColor = c.s2, labelColor = c.t2,
            selectedContainerColor = c.aquaContainer, selectedLabelColor = c.aqua,
        ),
    )
}

/** "WhatsApp (+33 6 39 98 xx xx)" -> "+33 6 39 98 xx xx"; a name with no parenthesised part is
 * kept as-is. */
fun shortCategoryLabel(category: String): String {
    val open = category.indexOf('(')
    val close = category.indexOf(')', open + 1)
    if (open < 0 || close < 0) return category
    return category.substring(open + 1, close)
}
