package com.nuvio.tv.cloud

import android.content.Context
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.grid.LazyGridState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.HourglassEmpty
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.runtime.structuralEqualityPolicy
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import coil3.compose.AsyncImage
import coil3.imageLoader
import coil3.request.ImageRequest
import coil3.size.Scale
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.collectLatest

internal data class GridPoster(val url: String, val width: Int, val height: Int) {
    fun request(context: Context) = ImageRequest.Builder(context)
        .data(url)
        .memoryCacheKey("${url}_${width}x${height}_v0")
        .size(width, height)
        .scale(Scale.FILL)
        .build()
}

internal data class PosterViewport(val first: Int, val last: Int, val columns: Int, val width: Int) {
    fun nextRow(count: Int): IntRange = (last + 1) until minOf(count, last + 1 + columns)
}

internal class DiscoveryPosters(grid: LazyGridState, firstIndex: Int, count: Int) {
    // The TV grid has a full-width filter header. Neither it nor the pagination cell is a poster.
    val visible by derivedStateOf(structuralEqualityPolicy()) {
        val layout = grid.layoutInfo
        val cells = layout.visibleItemsInfo.filter {
            it.index - firstIndex in 0 until count && it.column >= 0 && it.size.width > 0 &&
                it.offset.y < layout.viewportEndOffset && it.offset.y + it.size.height > layout.viewportStartOffset
        }
        if (cells.isEmpty()) null else PosterViewport(
            cells.first().index - firstIndex, cells.last().index - firstIndex,
            cells.maxOf { it.column } + 1, cells.first().size.width
        )
    }

    private var pending by mutableIntStateOf(0)
    val loading: (Boolean) -> Unit = { started -> pending += if (started) 1 else -1 }
    fun canPreload() = pending == 0
    fun visibleWidth(index: Int) = visible?.takeIf { index in it.first..it.last }?.width
}

@Composable
internal fun rememberDiscoveryPosters(
    grid: LazyGridState,
    count: Int,
    firstIndex: Int = 0,
    posterAt: (index: Int, cellWidth: Int) -> GridPoster?
): DiscoveryPosters {
    val context = LocalContext.current
    val currentPoster by rememberUpdatedState(posterAt)
    val posters = remember(grid, firstIndex, count) { DiscoveryPosters(grid, firstIndex, count) }
    LaunchedEffect(posters, context) {
        snapshotFlow {
            val viewport = posters.visible
            if (grid.isScrollInProgress || !posters.canPreload() || viewport == null) emptyList()
            else viewport.nextRow(count).mapNotNull { currentPoster(it, viewport.width) }
        }.preloadNextRow { poster ->
            // execute keeps this work cancellable when the grid moves or another visible load starts.
            context.imageLoader.execute(poster.request(context))
        }
    }
    return posters
}

internal suspend fun Flow<List<GridPoster>>.preloadNextRow(fetch: suspend (GridPoster) -> Unit) {
    collectLatest { next ->
        if (next.isEmpty()) return@collectLatest
        delay(240)
        for (poster in next.distinct()) fetch(poster)
    }
}

private enum class PosterStatus { Loading, Ready, Failed }

@Composable
internal fun DiscoveryPoster(
    request: ImageRequest,
    label: String?,
    loading: (Boolean) -> Unit,
    focused: Boolean? = null
) {
    var retry by remember(request) { mutableIntStateOf(0) }
    var status by remember(request, retry) { mutableStateOf(PosterStatus.Loading) }
    // A focus transition, not a failed request, triggers retry. OK still opens the title on TV.
    LaunchedEffect(focused) {
        if (focused == true && status == PosterStatus.Failed) retry++
    }
    key(retry) {
        AsyncImage(
            model = request,
            contentDescription = label,
            contentScale = ContentScale.Crop,
            modifier = Modifier.fillMaxSize(),
            onLoading = { status = PosterStatus.Loading },
            onSuccess = { status = PosterStatus.Ready },
            onError = { status = PosterStatus.Failed },
        )
    }
    if (status == PosterStatus.Loading) {
        DisposableEffect(loading) {
            loading(true)
            onDispose { loading(false) }
        }
    }
    if (status != PosterStatus.Ready) {
        Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
            if (status == PosterStatus.Loading) {
                Icon(Icons.Outlined.HourglassEmpty, "海报加载中", tint = Color.White.copy(alpha = .4f))
                return@Box
            }
            val touchRetry = focused == null
            Text(
                text = if (touchRetry) "海报加载失败\n点此重试" else "海报加载失败\n重新聚焦重试",
                color = Color.White.copy(alpha = .95f),
                fontSize = 12.sp,
                lineHeight = 18.sp,
                textAlign = TextAlign.Center,
                modifier = if (touchRetry) Modifier
                    .background(Color.White.copy(alpha = .1f), RoundedCornerShape(8.dp))
                    .clickable { retry++ }
                    .padding(8.dp) else Modifier
            )
        }
    }
}
