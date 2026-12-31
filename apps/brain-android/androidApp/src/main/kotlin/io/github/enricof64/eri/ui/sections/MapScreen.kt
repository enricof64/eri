// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.sections

import android.content.Context
import io.github.enricof64.eri.R
import androidx.compose.ui.res.stringResource
import io.github.enricof64.eri.ui.theme.BrainTheme
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.MyLocation
import androidx.compose.material.icons.rounded.PhotoLibrary
import androidx.compose.material.icons.rounded.PlayCircle
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FilterChipDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.SmallFloatingActionButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.VerticalDivider
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.AppContainer
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.model.CurrentLocation
import io.github.enricof64.eri.shared.model.LocationTrack
import io.github.enricof64.eri.shared.model.Photo
import io.github.enricof64.eri.shared.model.PhotoDay
import io.github.enricof64.eri.shared.model.PhotosOfDay
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.Space
import io.github.enricof64.eri.ui.today.ItFormat
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.osmdroid.config.Configuration
import org.osmdroid.tileprovider.tilesource.TileSourceFactory
import org.osmdroid.util.BoundingBox
import org.osmdroid.util.GeoPoint
import org.osmdroid.views.CustomZoomButtonsController
import org.osmdroid.views.MapView
import org.osmdroid.views.overlay.Marker
import org.osmdroid.views.overlay.Polyline
import org.osmdroid.views.overlay.TilesOverlay
import java.io.File
import java.time.LocalDate
import io.github.enricof64.eri.brainshell.sections.SectionHeader

/** Intervallo della traccia: un giorno preciso (dalle foto) o gli ultimi N giorni. */
data class TrackRange(val label: String, val from: LocalDate, val to: LocalDate)

data class MapUi(
    val range: TrackRange = lastDays(1),
    val current: CurrentLocation? = null,
    val track: Load<LocationTrack> = Load.Loading,
    val days: Load<List<PhotoDay>> = Load.Loading,
    val selectedDay: String? = null,
    val photos: Load<PhotosOfDay>? = null,
    val preview: Photo? = null,
    /** Incrementato quando si vuole ricentrare la mappa sulla traccia. */
    val fitTick: Int = 0,
)

fun lastDays(n: Int): TrackRange {
    val today = LocalDate.now()
    return TrackRange(if (n == 1) "Oggi" else "$n giorni", today.minusDays((n - 1).toLong()), today)
}

class MapViewModel(app: AppContainer) : SectionViewModel(app) {
    private val _state = MutableStateFlow(MapUi())
    val state: StateFlow<MapUi> = _state.asStateFlow()
    val repoForThumbs get() = repo

    init { loadAll() }
    override fun onProfileChanged() { _state.value = MapUi(); loadAll() }

    fun loadAll() {
        guard({}) { _state.update { it.copy(current = repo.api().currentLocation()) } }
        loadTrack()
        viewModelScope.launch {
            val r = try { Load.Ok(repo.api().photoDays(limit = 120).days) } catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (e: Exception) { e.toErr("Foto non disponibili") }
            _state.update { it.copy(days = r) }
        }
    }

    fun setRange(r: TrackRange) { _state.update { it.copy(range = r, selectedDay = null, photos = null) }; loadTrack() }

    private fun loadTrack() {
        val r = _state.value.range
        _state.update { it.copy(track = Load.Loading) }
        viewModelScope.launch {
            val t = try {
                Load.Ok(repo.api().track(r.from.toString(), r.to.toString(), maxPoints = 4000))
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                e.toErr("Traccia non disponibile")
            }
            _state.update { it.copy(track = t, fitTick = it.fitTick + 1) }
        }
    }

    /** Un giorno con foto: carica le foto E la traccia di quel giorno. */
    fun selectDay(day: String?) {
        if (day == null) { _state.update { it.copy(selectedDay = null, photos = null) }; return }
        val d = runCatching { LocalDate.parse(day) }.getOrNull() ?: return
        _state.update { it.copy(selectedDay = day, photos = Load.Loading, range = TrackRange(ItFormat.relativeDay(day), d, d)) }
        loadTrack()
        viewModelScope.launch {
            val r = try { Load.Ok(repo.api().photosOfDay(day)) } catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (e: Exception) { e.toErr("Foto non disponibili") }
            _state.update { it.copy(photos = r) }
        }
    }

    fun preview(p: Photo?) = _state.update { it.copy(preview = p) }
    fun recenter() = _state.update { it.copy(fitTick = it.fitTick + 1) }
}

@Composable
fun MapScreen() {
    val app = LocalContext.current.container
    val vm = viewModel { MapViewModel(app) }
    val ui by vm.state.collectAsStateWithLifecycle()
    BoxWithConstraints(Modifier.fillMaxSize()) {
        val wide = maxWidth >= ListDetailBreakpoint
        val tall = maxHeight > 700.dp
        val gridCols = if (maxWidth > 500.dp) 4 else 3
        if (wide) Row(Modifier.fillMaxSize()) {
            Column(Modifier.weight(0.58f).fillMaxHeight()) {
                SectionHeader(stringResource(R.string.map_title), locationSubtitle(ui.current))
                RangeChips(ui, vm)
                MapPane(ui, vm, Modifier.fillMaxSize().padding(Space.md))
            }
            VerticalDivider(color = MaterialTheme.colorScheme.outlineVariant)
            PhotosPane(ui, vm, Modifier.weight(0.42f).fillMaxHeight(), columns = 3)
        } else Column(Modifier.fillMaxSize()) {
            SectionHeader(stringResource(R.string.map_title_photos), locationSubtitle(ui.current))
            RangeChips(ui, vm)
            MapPane(ui, vm, Modifier.fillMaxWidth().height(if (tall) 340.dp else 240.dp).padding(horizontal = Space.md))
            PhotosPane(ui, vm, Modifier.fillMaxSize(), columns = gridCols)
        }
    }
    ui.preview?.let { PhotoPreview(it, vm) }
}

@Composable
private fun locationSubtitle(c: CurrentLocation?): String? = when {
    c == null -> null
    !c.found -> stringResource(R.string.map_no_position)
    else -> stringResource(R.string.map_last_position, c.ageHuman ?: "") + (c.place?.takeIf { it.isNotBlank() }?.let { " · $it" } ?: "")
}

@Composable
private fun RangeChips(ui: MapUi, vm: MapViewModel) {
    Row(Modifier.fillMaxWidth().padding(horizontal = Space.gutter, vertical = Space.xs), horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
        listOf(1, 7, 30).forEach { n ->
            val r = lastDays(n)
            FilterChip(
                selected = ui.selectedDay == null && ui.range.from == r.from && ui.range.to == r.to,
                onClick = { vm.setRange(r) }, label = { Text(r.label) },
                colors = FilterChipDefaults.filterChipColors(selectedContainerColor = MaterialTheme.colorScheme.secondaryContainer),
            )
        }
        ui.selectedDay?.let { FilterChip(selected = true, onClick = { vm.selectDay(null) }, label = { Text(ItFormat.relativeDay(it)) }) }
        Spacer(Modifier.weight(1f))
        (ui.track as? Load.Ok)?.data?.let { Text("${it.count} punti", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.align(Alignment.CenterVertically)) }
    }
}

private fun configureOsm(ctx: Context) {
    Configuration.getInstance().apply {
        // OSM vuole un user agent identificabile; la cache sta nella cartella dell'app
        // (niente permesso di scrittura sulla memoria esterna).
        userAgentValue = ctx.packageName
        osmdroidBasePath = File(ctx.cacheDir, "osmdroid")
        osmdroidTileCache = File(ctx.cacheDir, "osmdroid/tiles")
    }
}

@Composable
private fun MapPane(ui: MapUi, vm: MapViewModel, modifier: Modifier) {
    val ctx = LocalContext.current
    val lifecycle = LocalLifecycleOwner.current.lifecycle
    val trackColor = BrainTheme.colors.amber.toArgb()
    val lastPositionTitle = stringResource(R.string.map_last_position_title, ui.current?.ageHuman ?: "")
    val map = remember {
        configureOsm(ctx)
        MapView(ctx).apply {
            setTileSource(TileSourceFactory.MAPNIK)
            setMultiTouchControls(true)
            zoomController.setVisibility(CustomZoomButtonsController.Visibility.NEVER)
            // mappa "scura" coerente col tema: colori invertiti delle tessere OSM
            overlayManager.tilesOverlay.setColorFilter(TilesOverlay.INVERT_COLORS)
            controller.setZoom(12.0)
            minZoomLevel = 3.0
        }
    }
    DisposableEffect(lifecycle) {
        val obs = LifecycleEventObserver { _, e ->
            when (e) {
                Lifecycle.Event.ON_RESUME -> map.onResume()
                Lifecycle.Event.ON_PAUSE -> map.onPause()
                else -> {}
            }
        }
        lifecycle.addObserver(obs)
        onDispose { lifecycle.removeObserver(obs); map.onDetach() }
    }
    var lastFit by remember { mutableStateOf(-1) }
    Surface(shape = MaterialTheme.shapes.large, color = MaterialTheme.colorScheme.surfaceContainerLow, modifier = modifier) {
        Box {
            AndroidView({ map }, Modifier.fillMaxSize()) { m ->
                m.overlays.clear()
                val pts = (ui.track as? Load.Ok)?.data?.latLon.orEmpty().map { GeoPoint(it.first, it.second) }
                if (pts.size >= 2) m.overlays += Polyline(m).apply {
                    setPoints(pts)
                    outlinePaint.color = trackColor
                    outlinePaint.strokeWidth = 7f
                }
                val cur = ui.current?.takeIf { it.found && it.lat != null && it.lon != null }
                cur?.let { c ->
                    m.overlays += Marker(m).apply {
                        position = GeoPoint(c.lat!!, c.lon!!)
                        setAnchor(Marker.ANCHOR_CENTER, Marker.ANCHOR_BOTTOM)
                        title = lastPositionTitle
                    }
                }
                (ui.photos as? Load.Ok)?.data?.photos?.filter { it.lat != null && it.lon != null }?.forEach { p ->
                    m.overlays += Marker(m).apply {
                        position = GeoPoint(p.lat!!, p.lon!!)
                        title = listOfNotNull(p.city, p.takenAt?.let(ItFormat::time)).joinToString(" · ")
                        setOnMarkerClickListener { _, _ -> vm.preview(p); true }
                    }
                }
                if (ui.fitTick != lastFit && ui.track is Load.Ok) {
                    lastFit = ui.fitTick
                    val all = pts.ifEmpty { listOfNotNull(cur?.let { GeoPoint(it.lat!!, it.lon!!) }) }
                    m.post {
                        when {
                            all.size >= 2 -> m.zoomToBoundingBox(BoundingBox.fromGeoPoints(all).increaseByScale(1.25f), false, 48)
                            all.size == 1 -> { m.controller.setZoom(15.0); m.controller.setCenter(all[0]) }
                        }
                    }
                }
                m.invalidate()
            }
            if (ui.track is Load.Loading) Text(stringResource(R.string.map_loading_track), style = MaterialTheme.typography.labelMedium, modifier = Modifier.align(Alignment.TopCenter).padding(Space.sm))
            (ui.track as? Load.Ok)?.data?.takeIf { it.noSource }?.let {
                Text(stringResource(R.string.map_no_gps), style = MaterialTheme.typography.labelMedium, modifier = Modifier.align(Alignment.TopCenter).padding(Space.sm))
            }
            SmallFloatingActionButton(onClick = vm::recenter, modifier = Modifier.align(Alignment.BottomEnd).padding(Space.sm)) {
                Icon(Icons.Rounded.MyLocation, stringResource(R.string.map_recenter))
            }
            Text("© OpenStreetMap contributors" /* i18n-ok: attribution */, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.align(Alignment.BottomStart).padding(Space.sm))
        }
    }
}

@Composable
private fun PhotosPane(ui: MapUi, vm: MapViewModel, modifier: Modifier, columns: Int) {
    Column(modifier) {
        Text(stringResource(R.string.map_photo_days), style = MaterialTheme.typography.titleSmall, modifier = Modifier.padding(start = Space.gutter, top = Space.md, bottom = Space.xs))
        when (val d = ui.days) {
            is Load.Ok -> if (d.data.isEmpty()) Text(stringResource(R.string.map_no_photos_indexed), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(horizontal = Space.gutter))
            else LazyRow(contentPadding = PaddingValues(horizontal = Space.gutter), horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                items(d.data, key = { it.date }) { day ->
                    FilterChip(selected = day.date == ui.selectedDay, onClick = { vm.selectDay(if (day.date == ui.selectedDay) null else day.date) },
                        label = { Text(ItFormat.relativeDay(day.date)) })
                }
            }
            is Load.Err -> Text(d.message, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error, modifier = Modifier.padding(horizontal = Space.gutter))
            Load.Loading -> LoadingList(1)
        }
        val photos = ui.photos
        if (photos == null) EmptyHint(Icons.Rounded.PhotoLibrary, stringResource(R.string.map_pick_day))
        else LoadBox(photos, onRetry = { vm.selectDay(ui.selectedDay) }) { p, _ ->
            if (p.photos.isEmpty()) EmptyHint(Icons.Rounded.PhotoLibrary, stringResource(R.string.map_no_photos_day))
            else LazyVerticalGrid(
                GridCells.Fixed(columns), Modifier.fillMaxSize(),
                contentPadding = PaddingValues(Space.md), horizontalArrangement = Arrangement.spacedBy(4.dp), verticalArrangement = Arrangement.spacedBy(4.dp),
            ) {
                items(p.photos, key = { it.id }) { ph ->
                    Box(Modifier.aspectRatio(1f).clickable { vm.preview(ph) }) {
                        RemoteThumb(vm.repoForThumbs, ph.id, Modifier.fillMaxSize().then(Modifier))
                        if (ph.isVideo) Icon(Icons.Rounded.PlayCircle, null, tint = BrainTheme.colors.t1, modifier = Modifier.align(Alignment.Center).size(28.dp))
                    }
                }
            }
        }
    }
}

@Composable
private fun PhotoPreview(p: Photo, vm: MapViewModel) {
    Dialog(onDismissRequest = { vm.preview(null) }, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Surface(color = MaterialTheme.colorScheme.surfaceContainerLowest, modifier = Modifier.fillMaxSize().clickable { vm.preview(null) }) {
            Column(Modifier.fillMaxSize(), verticalArrangement = Arrangement.Center) {
                RemoteThumb(vm.repoForThumbs, p.id, Modifier.fillMaxWidth().weight(1f), preview = true, contentScale = ContentScale.Fit)
                Column(Modifier.padding(Space.gutter)) {
                    Text(listOfNotNull(p.takenAt?.let { ItFormat.relativeDay(it) + " " + ItFormat.time(it) }, p.city, p.country).joinToString(" · "),
                        style = MaterialTheme.typography.titleSmall)
                    if (p.people.isNotEmpty()) Text(p.people.joinToString(", "), style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    p.description?.let { Text(it, style = MaterialTheme.typography.bodyMedium) }
                    if (p.isVideo) Text(stringResource(R.string.map_video_preview), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    Spacer(Modifier.width(1.dp))
                }
            }
        }
    }
}
