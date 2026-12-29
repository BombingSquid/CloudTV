package app.tvcloud.mobile


import com.nuvio.tv.ui.navigation.Screen


import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.GridItemSpan
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.itemsIndexed
import androidx.compose.foundation.lazy.grid.rememberLazyGridState
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material.icons.outlined.Download
import com.nuvio.tv.ui.screens.home.canMarkWatched
import androidx.compose.material.icons.outlined.ChevronRight
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material.icons.outlined.Search
import androidx.compose.material.icons.outlined.Tune
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.nuvio.tv.cloud.FEATURED_TITLE
import com.nuvio.tv.cloud.DiscoveryPoster
import com.nuvio.tv.cloud.DiscoveryPosters
import com.nuvio.tv.cloud.GridPoster
import com.nuvio.tv.cloud.rememberDiscoveryPosters
import com.nuvio.tv.cloud.FeaturedCatalog
import com.nuvio.tv.cloud.FeaturedCategory
import com.nuvio.tv.cloud.FeaturedFeedState
import com.nuvio.tv.cloud.FeaturedList
import com.nuvio.tv.cloud.browseCategory
import com.nuvio.tv.cloud.browseFields
import com.nuvio.tv.cloud.changeBrowseFilter
import com.nuvio.tv.cloud.coverUrl
import com.nuvio.tv.cloud.featuredCategories
import com.nuvio.tv.cloud.readBrowseFilters
import com.nuvio.tv.cloud.imdbRatingLabel
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.flow.filter
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONObject

@Composable
internal fun HomeScreen(
    catalog: Map<Shelf, Result<CatalogPage>>,
    progress: List<SavedProgress>,
    onSearch: () -> Unit,
    onFeaturedCategory: (FeaturedCategory) -> Unit,
    onTitle: (Title) -> Unit,
    onLoad: (Shelf) -> Unit,
    onRetry: (Shelf) -> Unit,
    onResume: (PlayTarget) -> Unit,
    onManage: (SavedProgress) -> Unit,
    loading: Set<Shelf>,
    failedPages: Set<Shelf>,
    onMore: (Shelf, Boolean) -> Unit
) {
    val featured = shelves.first()
    val nav = LocalPhoneNav.current
    val empty = catalog.values.none { !it.getOrNull()?.titles.isNullOrEmpty() } && progress.isEmpty()
    val initialShelves = remember { shelves.take(2) }
    val stillLoading = loading.isNotEmpty()
    val failed = !stillLoading && initialShelves.all { catalog[it]?.isFailure == true }
    var attempt by remember { mutableIntStateOf(0) }
    var delayed by remember(empty, attempt) { mutableStateOf(false) }
    LaunchedEffect(empty, attempt) {
        if (empty) {
            kotlinx.coroutines.delay(8_000)
            delayed = true
        }
    }
    LaunchedEffect(Unit) { initialShelves.forEach(onLoad) }
    val hero = catalog[featured]?.getOrNull()?.titles?.firstOrNull { it.backdrop != null }
    LazyColumn(contentPadding = PaddingValues(bottom = 24.dp)) {
        item("navigation") {
            Row(
                Modifier.fillMaxWidth().statusBarsPadding().padding(start = 18.dp, end = 8.dp, top = 6.dp, bottom = 8.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                BrandEmblem()
                Spacer(Modifier.width(9.dp))
                Text("CloudTV", Modifier.weight(1f), color = ActionColor, style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.ExtraBold)
                IconButton({ nav.navigate(Screen.Downloads.route) }) {
                    Icon(Icons.Outlined.Download, "下载", tint = MainText)
                }
                Surface(
                    onClick = onSearch,
                    shape = RoundedCornerShape(999.dp),
                    color = SurfaceInk,
                    border = BorderStroke(1.dp, Border)
                ) {
                    Row(
                        Modifier.heightIn(min = 48.dp).padding(horizontal = 12.dp, vertical = 7.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(6.dp)
                    ) {
                        Icon(Icons.Outlined.Search, null, tint = Muted, modifier = Modifier.size(20.dp))
                        Text("搜索", color = Subtle, style = MaterialTheme.typography.labelMedium)
                    }
                }
            }
        }
        if (empty && (delayed || failed)) item("offline") {
            Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                Text(if (stillLoading) "首页仍在加载，可以继续等待或重新加载" else "暂时无法载入首页", color = Muted)
                Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    TextButton({
                        attempt++
                        initialShelves.forEach(onRetry)
                    }) { Text(if (stillLoading) "重新加载" else "重试") }
                    Button({ nav.navigate(Screen.Downloads.route) }) { Text("查看下载") }
                }
            }
        }
        if (hero != null) item("featured") { FeaturedTitle(hero, onTitle) }
        if (progress.isNotEmpty()) {
            item("continue-watching") {
                SectionTitle("继续观看")
                LazyRow(
                    contentPadding = PaddingValues(horizontal = 20.dp),
                    horizontalArrangement = Arrangement.spacedBy(12.dp)
                ) {
                    items(progress, key = { it.target.key }) { item ->
                        ContinueCard(item, { onManage(item) }) { onResume(item.target) }
                    }
                }
            }
        }
        items(shelves, key = { it.name }) { shelf ->
            LaunchedEffect(shelf) { onLoad(shelf) }
            SectionTitle(shelf.name)
            val state = catalog[shelf]
            val page = state?.getOrNull()
            val titles = page?.titles.orEmpty()
            when {
                state?.isFailure == true -> PageState("暂时无法加载${shelf.name}", retry = { onRetry(shelf) })
                page == null -> Box(Modifier.fillMaxWidth().height(200.dp), contentAlignment = Alignment.Center) {
                    PageState("正在载入…", loading = true)
                }
                titles.isEmpty() -> PageState("暂无内容")
                else -> {
                    val rowState = rememberLazyListState()
                    if (page.hasMore && shelf !in loading && shelf !in failedPages) {
                        LaunchedEffect(rowState, page.nextOffset) {
                            snapshotFlow { rowState.layoutInfo.visibleItemsInfo.lastOrNull()?.index }
                                .filter { it != null && it >= (titles.lastIndex - 2).coerceAtLeast(0) }.first()
                            onMore(shelf, false)
                        }
                    }
                    LazyRow(
                        state = rowState,
                        contentPadding = PaddingValues(horizontal = 20.dp),
                        horizontalArrangement = Arrangement.spacedBy(11.dp)
                    ) {
                        itemsIndexed(titles, key = { _, title -> title.ref.id }) { index, title ->
                            PosterTile(
                                title,
                                Modifier.width(108.dp),
                                onTitle,
                                rank = (index + 1).takeIf { shelf.weeklyTrend }
                            )
                        }
                        if (shelf in failedPages) item("retry") {
                            TextButton({ onMore(shelf, true) }) { Text("重试", color = ActionColor) }
                        }
                    }
                }
            }
        }
        item("featured-lists") {
            SectionTitle(FEATURED_TITLE)
            LazyRow(
                contentPadding = PaddingValues(horizontal = 20.dp),
                horizontalArrangement = Arrangement.spacedBy(12.dp)
            ) {
                items(featuredCategories, key = { it.id }) { category ->
                    Box(
                        Modifier
                            .width(198.dp)
                            .height(122.dp)
                            .clip(RoundedCornerShape(12.dp))
                            .border(1.dp, Border, RoundedCornerShape(12.dp))
                            .clickable { onFeaturedCategory(category) }
                    ) {
                        Artwork(category.coverUrl(), null, Modifier.fillMaxSize())
                        Box(
                            Modifier.fillMaxSize().background(
                                Brush.verticalGradient(listOf(Color.Transparent, Ink.copy(alpha = .45f), Ink.copy(alpha = .94f)))
                            )
                        )
                        Column(
                            Modifier.align(Alignment.BottomStart).padding(12.dp),
                            verticalArrangement = Arrangement.spacedBy(2.dp)
                        ) {
                            Text(category.title, color = MainText, style = MaterialTheme.typography.titleSmall, fontWeight = FontWeight.Bold)
                            Text(
                                category.description,
                                color = Muted,
                                style = MaterialTheme.typography.bodySmall,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis
                            )
                        }
                    }
                }
            }
        }
    }
}

@Composable
internal fun ProgressActions(entry: SavedProgress, dismiss: () -> Unit, details: () -> Unit,
    restart: () -> Unit, manual: () -> Unit, watched: () -> Unit, remove: () -> Unit) {
    androidx.compose.ui.window.Dialog(onDismissRequest = dismiss) {
        Surface(shape = PanelShape, color = SurfaceInk) {
            Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(16.dp)) {
                Text(entry.target.label, color = MainText, fontWeight = FontWeight.Bold)
                val choices = buildList {
                    if (entry.item.canMarkWatched()) {
                        add("从头播放" to restart)
                        add("手动选源" to manual)
                        add("标记已看" to watched)
                    }
                    add("查看详情" to details)
                    add("从继续观看移除" to remove)
                    add("取消" to {})
                }
                choices.forEach { (label, action) ->
                    TextButton({ dismiss(); action() }, Modifier.fillMaxWidth()) { Text(label, color = MainText) }
                }
            }
        }
    }
}

@Composable
private fun ContinueCard(item: SavedProgress, manage: () -> Unit, onClick: () -> Unit) {
    val ratio = if (item.duration > 0L) (item.position.toFloat() / item.duration).coerceIn(0f, 1f) else 0f
    val pct = (ratio * 100).toInt().coerceIn(0, 100)
    val sub = buildString {
        if (item.target.episode > 0) append("${seasonLabel(item.target.season)} · 第 ${item.target.episode} 集 · ")
        append(if (item.nextUp) "下一集待看" else if (item.duration > 0) "已看 $pct%" else "继续观看")
    }
    Column(
        Modifier
            .width(188.dp)
            .clip(RoundedCornerShape(12.dp))
            .clickable(onClick = onClick)
    ) {
        Box(
            Modifier
                .fillMaxWidth()
                .aspectRatio(16f / 9f)
                .clip(RoundedCornerShape(12.dp))
                .border(1.dp, Border, RoundedCornerShape(12.dp))
        ) {
            Artwork(item.target.backdrop ?: item.target.poster, null, Modifier.fillMaxSize())
            Box(Modifier.fillMaxSize().background(Brush.verticalGradient(listOf(Color.Transparent, Ink.copy(alpha = .68f)))))
            Surface(
                Modifier.align(Alignment.Center).size(34.dp),
                shape = RoundedCornerShape(999.dp),
                color = Ink.copy(alpha = .78f),
                border = BorderStroke(1.dp, SelectedBorder)
            ) {
                Box(contentAlignment = Alignment.Center) {
                    Icon(Icons.Filled.PlayArrow, null, tint = MainText, modifier = Modifier.size(18.dp))
                }
            }
            IconButton(manage, Modifier.align(Alignment.TopEnd)) {
                Icon(Icons.Filled.MoreVert, "管理继续观看", tint = Color.White, modifier = Modifier.background(Ink.copy(alpha = .7f), PanelShape))
            }
            if (!item.nextUp) LinearProgressIndicator(
                progress = { ratio },
                modifier = Modifier.fillMaxWidth().height(3.dp).align(Alignment.BottomCenter),
                color = ActionColor,
                trackColor = Color(0x40FFFFFF)
            )
        }
        Text(
            item.target.title,
            Modifier.padding(top = 7.dp),
            color = MainText,
            style = MaterialTheme.typography.bodyMedium,
            fontWeight = FontWeight.SemiBold,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis
        )
        Text(sub, color = Muted, style = MaterialTheme.typography.bodySmall, maxLines = 1)
    }
}

@Composable
private fun FeaturedTitle(title: Title, onTitle: (Title) -> Unit) {
    Box(Modifier.fillMaxWidth().heightIn(min = 320.dp)) {
        Artwork(title.backdrop ?: title.poster, null, Modifier.matchParentSize())
        Box(
            Modifier.matchParentSize().background(
                Brush.verticalGradient(0f to Ink.copy(alpha = .18f), .30f to Ink.copy(alpha = .08f), .66f to Ink.copy(alpha = .81f), 1f to Ink)
            )
        )
        Column(
            Modifier.align(Alignment.BottomStart).padding(start = 20.dp, end = 20.dp, top = 126.dp, bottom = 14.dp),
            verticalArrangement = Arrangement.spacedBy(7.dp)
        ) {
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
                SpecPill("本周银幕精选", ActionColor, Ink, Color.Transparent)
                if (title.year.isNotBlank()) SpecPill(title.year, SelectedFill, MainText, SelectedBorder)
                imdbRatingLabel(title.rating).takeIf { it != "暂无评分" }?.let {
                    SpecPill(it, Ink.copy(alpha = .76f), MainText, BorderStrong)
                }
            }
            EditorialTitle(title.name)
            if (title.metadata.isNotBlank()) Text(title.metadata, color = Muted, style = MaterialTheme.typography.bodySmall)
            Button(
                onClick = { onTitle(title) },
                modifier = Modifier.padding(top = 2.dp).heightIn(min = 48.dp),
                shape = RoundedCornerShape(50),
                colors = ButtonDefaults.buttonColors(containerColor = ActionColor, contentColor = Ink)
            ) {
                Text("查看详情", fontWeight = FontWeight.Bold)
                Icon(Icons.Outlined.ChevronRight, null, Modifier.size(18.dp))
            }
        }
    }
}

@Composable
private fun SectionTitle(text: String) {
    Row(
        Modifier.fillMaxWidth().padding(start = 20.dp, end = 8.dp, top = 16.dp, bottom = 6.dp),
        verticalAlignment = Alignment.CenterVertically
    ) {
        Text(text, Modifier.weight(1f), color = MainText, style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
    }
}

@Composable
private fun PosterTile(
    title: Title,
    modifier: Modifier,
    onTitle: (Title) -> Unit,
    supporting: String = listOf(title.year, imdbRatingLabel(title.rating)).filter(String::isNotBlank).joinToString(" · "),
    progress: Float? = null,
    rank: Int? = null,
    posters: DiscoveryPosters? = null,
    index: Int = 0
) {
    Column(modifier.clip(RoundedCornerShape(10.dp)).clickable { onTitle(title) }) {
        Box(
            Modifier
                .fillMaxWidth()
                .aspectRatio(2f / 3f)
                .clip(RoundedCornerShape(10.dp))
                .border(1.dp, Border, RoundedCornerShape(10.dp))
        ) {
            if (posters == null || title.poster.isNullOrBlank()) {
                Artwork(title.poster, null, Modifier.fillMaxSize())
            } else {
                Box(Modifier.fillMaxSize().background(SurfaceInk)) {
                    posters.visibleWidth(index)?.let { width ->
                        val context = LocalContext.current
                        val request = remember(context, title.poster, width) {
                            phonePoster(title.poster, width).request(context)
                        }
                        DiscoveryPoster(request, null, posters.loading)
                    }
                }
            }
            if (rank != null) {
                Box(
                    Modifier
                        .fillMaxWidth()
                        .height(54.dp)
                        .align(Alignment.BottomCenter)
                        .background(Brush.verticalGradient(listOf(Color.Transparent, Color.Black.copy(alpha = .78f))))
                )
                Text(
                    text = rank.toString().padStart(2, '0'),
                    modifier = Modifier.align(Alignment.BottomStart).padding(start = 7.dp, bottom = 4.dp),
                    color = if (rank <= 3) MainText else MainText.copy(alpha = .92f),
                    fontSize = 21.sp,
                    fontWeight = FontWeight.Black,
                    fontStyle = FontStyle.Italic
                )
            }
            if (progress != null) LinearProgressIndicator(
                progress = { progress.coerceIn(0f, 1f) },
                modifier = Modifier.fillMaxWidth().height(3.dp).align(Alignment.BottomCenter),
                color = ActionColor,
                trackColor = Border
            )
        }
        Text(
            title.name,
            Modifier.padding(top = 6.dp),
            color = MainText,
            style = MaterialTheme.typography.bodyMedium,
            fontWeight = FontWeight.SemiBold,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis
        )
        if (supporting.isNotBlank()) Text(
            supporting,
            color = Subtle,
            style = MaterialTheme.typography.bodySmall,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis
        )
    }
}

private fun phonePoster(url: String, width: Int) = GridPoster(url, width, width * 3 / 2)

@Composable
private fun TitleGrid(
    titles: List<Title>,
    onTitle: (Title) -> Unit,
    nextOffset: Int? = null,
    autoPage: (() -> Unit)? = null,
    onVisible: (suspend (List<TitleRef>) -> Unit)? = null,
    more: (@Composable () -> Unit)? = null
) {
    val grid = rememberLazyGridState()
    val currentTitles by rememberUpdatedState(titles)
    val posters = rememberDiscoveryPosters(grid, titles.size) { index, width ->
        titles.getOrNull(index)?.poster?.takeIf { it.isNotBlank() }?.let { phonePoster(it, width) }
    }
    if (onVisible != null) {
        LaunchedEffect(grid) {
            val seen = mutableSetOf<TitleRef>()
            snapshotFlow {
                if (grid.isScrollInProgress) emptyList()
                else grid.layoutInfo.visibleItemsInfo.mapNotNull { currentTitles.getOrNull(it.index)?.ref }
            }.collect { visible ->
                val new = visible.filter(seen::add)
                if (new.isNotEmpty()) onVisible(new)
            }
        }
    }
    if (autoPage != null) {
        LaunchedEffect(grid, nextOffset) {
            snapshotFlow { grid.layoutInfo.visibleItemsInfo.lastOrNull()?.index }
                .filter { it != null && it >= (titles.lastIndex - 3).coerceAtLeast(0) }.first()
            autoPage()
        }
    }
    val width = androidx.compose.ui.platform.LocalConfiguration.current.screenWidthDp
    val largeText = androidx.compose.ui.platform.LocalDensity.current.fontScale > 1.2f
    LazyVerticalGrid(
        when {
            width >= 600 -> GridCells.Adaptive(if (largeText) 154.dp else 120.dp)
            width < 360 || largeText -> GridCells.Fixed(2)
            else -> GridCells.Fixed(3)
        },
        modifier = Modifier.fillMaxSize(),
        state = grid,
        contentPadding = PaddingValues(if (width < 400) 16.dp else 20.dp),
        horizontalArrangement = Arrangement.spacedBy(12.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp)
    ) {
        itemsIndexed(titles, key = { _, title -> "${title.ref.type}/${title.ref.id}" }) { index, title ->
            PosterTile(title, Modifier.fillMaxWidth(), onTitle, posters = posters, index = index)
        }
        if (more != null) item(span = { GridItemSpan(maxLineSpan) }) { more() }
    }
}

@Composable
internal fun FeaturedCategoryScreen(category: FeaturedCategory, back: () -> Unit, onList: (FeaturedList) -> Unit) {
    Column(Modifier.fillMaxSize()) {
        PhoneHeader(category.title, back)
        LazyVerticalGrid(
            GridCells.Adaptive(155.dp),
            contentPadding = PaddingValues(20.dp),
            horizontalArrangement = Arrangement.spacedBy(12.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp)
        ) {
            itemsIndexed(category.lists, key = { _, list -> list.id }) { _, list ->
                OutlinedButton(
                    { onList(list) },
                    Modifier.heightIn(min = 64.dp),
                    shape = PanelShape,
                    border = BorderStroke(1.dp, BorderStrong),
                    colors = ButtonDefaults.outlinedButtonColors(containerColor = SurfaceInk, contentColor = MainText)
                ) { Text(list.title, fontWeight = FontWeight.Medium) }
            }
        }
    }
}

@Composable
internal fun FeaturedListScreen(
    list: FeaturedList, filter: String, setFilter: (String) -> Unit, state: FeaturedFeedState,
    back: () -> Unit, onTitle: (Title) -> Unit
) {
    val scope = rememberCoroutineScope()
    LaunchedEffect(state) { if (state.feed.nextPage == 1) state.load(scope) }
    Column(Modifier.fillMaxSize()) {
        PhoneHeader(list.title, back)
        Text(list.description, Modifier.padding(horizontal = 20.dp), color = Muted, style = MaterialTheme.typography.bodySmall)
        if (list.types.size > 1) {
            Row(Modifier.padding(horizontal = 20.dp, vertical = 6.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                listOf("" to "全部", "movie" to "电影", "tv" to "剧集").forEach { (value, label) ->
                    FilterChip(
                        filter == value,
                        { setFilter(value) },
                        { Text(label) },
                        colors = FilterChipDefaults.filterChipColors(selectedContainerColor = ActionColor, selectedLabelColor = Ink)
                    )
                }
            }
        }
        val feed = state.feed
        val titles = remember(feed) {
            feed.titles.map {
                Title(
                    TitleRef(Kind.of(it.type), it.id), it.name, it.poster, it.background, year = it.year,
                    synopsis = it.description.orEmpty(), rating = it.rating.orEmpty()
                )
            }
        }
        if (titles.isEmpty()) {
            when {
                state.failed -> PageState("加载失败", retry = { state.load(scope, retry = true) })
                state.loading || feed.nextPage == 1 -> PageState("正在载入…", loading = true)
                else -> PageState("暂无内容")
            }
        } else {
            TitleGrid(
                titles, onTitle, nextOffset = feed.nextPage,
                autoPage = { state.load(scope) }.takeIf { !state.loading && !state.failed && feed.hasMore }
            ) {
                if (state.loading) PageState("正在载入…", loading = true)
                if (state.failed) PageState("加载失败", retry = { state.load(scope, retry = true) })
            }
        }
    }
}

internal class PhoneDiscoverState(private val preferences: android.content.SharedPreferences) {
    var filters by mutableStateOf(readBrowseFilters(preferences.getString("discover_filters", null)))
        private set
    var options by mutableStateOf<Result<Map<String, Map<String, String>>>?>(null)
        private set
    var titles by mutableStateOf(emptyList<Title>())
        private set
    var cursor by mutableStateOf<String?>(null)
        private set
    var hasMore by mutableStateOf(true)
        private set
    var loading by mutableStateOf(false)
        private set
    var failed by mutableStateOf(false)
        private set
    private var generation = 0

    suspend fun loadOptions() {
        options = attempt { MediaCatalog.browseOptions() }.onSuccess { available ->
            val category = filters["category"]?.takeIf { it in available.getValue("category") } ?: "movie"
            val next = mutableMapOf("category" to category)
            filters["form"]?.takeIf { category in setOf("animation", "documentary") &&
                it.isNotEmpty() && it in available.getValue("form") }?.let { next["form"] = it }
            for (field in browseFields(available, next)) {
                filters[field.key]?.takeIf { it.isNotEmpty() && it in field.options }?.let { next[field.key] = it }
            }
            applyFilters(next)
        }
    }

    fun select(key: String, value: String = "") = applyFilters(changeBrowseFilter(filters, key, value))

    fun applyFilters(next: Map<String, String>) {
        if (next == filters) return
        generation++
        filters = next
        preferences.edit().putString("discover_filters", JSONObject(next).toString()).apply()
        titles = emptyList()
        cursor = null
        hasMore = true
        loading = false
        failed = false
    }

    suspend fun enrich(visible: List<TitleRef>) {
        val token = generation
        val keys = visible.map { "${it.kind.api}:${it.id}" }
        val details = attempt { FeaturedCatalog.cardDetails(keys) }.getOrNull() ?: return
        if (token != generation) return
        titles = titles.map { title ->
            val info = details["${title.ref.kind.api}:${title.ref.id}"]
            if (info == null) title else title.copy(rating = info.first ?: title.rating,
                synopsis = info.second ?: title.synopsis)
        }
    }

    suspend fun load() {
        if (loading || !hasMore) return
        val token = generation
        loading = true
        try {
            val result = attempt { FeaturedCatalog.phoneBrowsePage(filters, cursor) }
            if (generation != token) return
            failed = result.isFailure
            result.getOrNull()?.let { page ->
                titles = (titles + page.titles.map { it.asPhoneTitle() }).distinctBy(Title::ref)
                cursor = page.nextCursor
                hasMore = page.hasMore
            }
        } finally {
            if (generation == token) loading = false
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
internal fun BrowseCatalogScreen(state: PhoneDiscoverState, back: () -> Unit, onTitle: (Title) -> Unit) {
    val scope = rememberCoroutineScope()
    val options = state.options?.getOrNull()
    val filters = state.filters
    val category = browseCategory(filters)
    var sheetOpen by remember { mutableStateOf(false) }
    var draft by remember(filters, sheetOpen) { mutableStateOf(filters) }

    LaunchedEffect(Unit) { if (state.options?.isSuccess != true) state.loadOptions() }
    LaunchedEffect(filters, options) {
        if (options != null && state.cursor == null && state.titles.isEmpty() && state.hasMore) state.load()
    }

    val fields = remember(options, filters) { if (options != null) browseFields(options, filters) else emptyList() }
    val activeEntries = remember(fields, filters) {
        fields.mapNotNull { field ->
            val raw = filters[field.key].orEmpty()
            if (raw.isEmpty()) null else Triple(field.key, field.label, field.options[raw].orEmpty())
        }
    }

    Column(Modifier.fillMaxSize()) {
        PhoneHeader("发现", back)
        PhoneFeatureLinks(listOf("扩展目录" to Screen.Discover, "个性化首页" to Screen.PhoneFeeds))
        if (options == null) {
            if (state.options?.isFailure == true) PageState("分类暂时无法载入", retry = { scope.launch { state.loadOptions() } })
            else PageState("正在载入分类…", loading = true)
            return@Column
        }
        LazyRow(contentPadding = PaddingValues(horizontal = 20.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            items(options.getValue("category").toList(), key = { it.first }) { (id, label) ->
                FilterChip(
                    category == id,
                    { state.select("category", id) },
                    { Text(label) },
                    colors = FilterChipDefaults.filterChipColors(selectedContainerColor = ActionColor, selectedLabelColor = Ink)
                )
            }
        }
        if (category == "animation" || category == "documentary") {
            Row(Modifier.padding(horizontal = 20.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                for ((id, label) in options.getValue("form")) {
                    FilterChip(
                        filters["form"].orEmpty() == id,
                        { state.select("form", id) },
                        { Text(label) },
                        colors = FilterChipDefaults.filterChipColors(selectedContainerColor = SelectedFill, selectedLabelColor = MainText)
                    )
                }
            }
        }
        Row(
            Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            OutlinedButton(
                onClick = { draft = filters; sheetOpen = true },
                shape = RoundedCornerShape(10.dp),
                border = BorderStroke(1.dp, if (activeEntries.isNotEmpty()) SelectedBorder else BorderStrong),
                colors = ButtonDefaults.outlinedButtonColors(
                    containerColor = if (activeEntries.isNotEmpty()) SelectedFill else SurfaceInk,
                    contentColor = if (activeEntries.isNotEmpty()) MainText else MainText
                )
            ) {
                Icon(Icons.Outlined.Tune, null, Modifier.size(16.dp))
                Spacer(Modifier.width(6.dp))
                Text(if (activeEntries.isEmpty()) "多维筛选" else "筛选 (${activeEntries.size})")
            }
            val sortOptions = options["sort"].orEmpty()
            val curSort = filters["sort"] ?: "popular"
            var sortMenu by remember { mutableStateOf(false) }
            Box {
                OutlinedButton(
                    onClick = { sortMenu = true },
                    shape = RoundedCornerShape(10.dp),
                    border = BorderStroke(1.dp, BorderStrong),
                    colors = ButtonDefaults.outlinedButtonColors(containerColor = SurfaceInk, contentColor = MainText)
                ) {
                    Text("排序：${sortOptions[curSort] ?: "热门"}", maxLines = 1)
                }
                DropdownMenu(sortMenu, { sortMenu = false }) {
                    sortOptions.forEach { (id, label) ->
                        DropdownMenuItem(text = { Text(label) }, onClick = { sortMenu = false; state.select("sort", id) })
                    }
                }
            }
            if (filters.keys.any { it != "category" }) {
                TextButton({ state.select("reset") }) { Text("清空", color = MainText) }
            }
        }
        if (activeEntries.isNotEmpty()) {
            LazyRow(
                contentPadding = PaddingValues(horizontal = 20.dp, vertical = 2.dp),
                horizontalArrangement = Arrangement.spacedBy(7.dp)
            ) {
                items(activeEntries, key = { it.first }) { (key, label, valueText) ->
                    InputChip(
                        selected = true,
                        onClick = { state.select(key, "") },
                        label = { Text("$label · $valueText", style = MaterialTheme.typography.labelMedium) },
                        trailingIcon = { Icon(Icons.Outlined.Close, "移除$label", Modifier.size(14.dp)) },
                        colors = InputChipDefaults.inputChipColors(
                            selectedContainerColor = SelectedFill,
                            selectedLabelColor = MainText,
                            selectedTrailingIconColor = MainText
                        ),
                        border = BorderStroke(1.dp, SelectedBorder)
                    )
                }
            }
        }
        key(filters) {
            if (state.titles.isEmpty()) {
                when {
                    state.loading -> PageState("正在载入…", loading = true)
                    state.failed -> PageState("加载失败", retry = { scope.launch { state.load() } })
                    state.hasMore -> PageState("继续查找符合条件的作品", retry = { scope.launch { state.load() } })
                    else -> Column(
                        Modifier.fillMaxWidth().padding(20.dp).clip(PanelShape).background(SurfaceInk)
                            .border(1.dp, Border, PanelShape).padding(18.dp),
                        verticalArrangement = Arrangement.spacedBy(10.dp)
                    ) {
                        Text("暂无符合当前条件的作品", color = MainText, style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
                        if (activeEntries.isNotEmpty()) {
                            Text("点掉任意单个维度立即放宽结果，或一键恢复：", color = Muted, style = MaterialTheme.typography.bodySmall)
                            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                                activeEntries.forEach { (key, label, valueText) ->
                                    InputChip(
                                        selected = true,
                                        onClick = { state.select(key, "") },
                                        label = { Text("放宽 $label：$valueText") },
                                        trailingIcon = { Icon(Icons.Outlined.Close, null, Modifier.size(14.dp)) },
                                        colors = InputChipDefaults.inputChipColors(
                                            selectedContainerColor = SelectedFill,
                                            selectedLabelColor = MainText,
                                            selectedTrailingIconColor = MainText
                                        )
                                    )
                                }
                            }
                            Button(
                                onClick = { state.select("reset") },
                                shape = RoundedCornerShape(10.dp),
                                colors = ButtonDefaults.buttonColors(containerColor = ActionColor, contentColor = Ink)
                            ) { Text("保留当前类目并清空条件", fontWeight = FontWeight.Bold) }
                        }
                    }
                }
            } else {
                TitleGrid(
                    state.titles, onTitle, nextOffset = state.titles.size, onVisible = state::enrich,
                    autoPage = { scope.launch { state.load() }; Unit }.takeIf { state.hasMore && !state.failed && !state.loading }
                ) {
                    if (state.loading) PageState("正在载入…", loading = true)
                    if (state.failed) PageState("加载失败", retry = { scope.launch { state.load() } })
                }
            }
        }
    }

    val loadedOptions = options
    if (sheetOpen && loadedOptions != null) {
        val sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)
        val draftFields = remember(loadedOptions, draft) { browseFields(loadedOptions, draft) }
        ModalBottomSheet(
            onDismissRequest = { sheetOpen = false },
            sheetState = sheetState,
            containerColor = SurfaceInk,
            contentColor = MainText
        ) {
            Column(
                Modifier.fillMaxWidth().navigationBarsPadding().padding(horizontal = 20.dp),
                verticalArrangement = Arrangement.spacedBy(12.dp)
            ) {
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Text("聚合筛选条件", Modifier.weight(1f), style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.Bold)
                    TextButton({ draft = mapOf("category" to browseCategory(draft)) }) { Text("重置", color = MainText) }
                }
                Column(
                    Modifier.weight(1f, fill = false).heightIn(max = 420.dp).verticalScroll(rememberScrollState()),
                    verticalArrangement = Arrangement.spacedBy(14.dp)
                ) {
                    draftFields.forEach { field ->
                        Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                            Text(field.label, color = Muted, style = MaterialTheme.typography.labelLarge, fontWeight = FontWeight.SemiBold)
                            FlowRow(horizontalArrangement = Arrangement.spacedBy(7.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                                val selectedVal = draft[field.key].orEmpty().ifEmpty { if (field.key == "sort") "popular" else "" }
                                field.options.forEach { (id, label) ->
                                    FilterChip(
                                        selectedVal == id,
                                        onClick = { draft = changeBrowseFilter(draft, field.key, id) },
                                        label = { Text(label) },
                                        colors = FilterChipDefaults.filterChipColors(selectedContainerColor = ActionColor, selectedLabelColor = Ink)
                                    )
                                }
                            }
                        }
                    }
                }
                Button(
                    onClick = { sheetOpen = false; state.applyFilters(draft) },
                    modifier = Modifier.fillMaxWidth().padding(bottom = 16.dp).heightIn(min = 48.dp),
                    shape = RoundedCornerShape(12.dp),
                    colors = ButtonDefaults.buttonColors(containerColor = ActionColor, contentColor = Ink)
                ) { Text("应用筛选结果", fontWeight = FontWeight.Bold) }
            }
        }
    }
}

@Composable
internal fun SearchScreen(
    query: String, onQuery: (String) -> Unit,
    search: MutableMap<Kind, Result<List<Title>>>, onTitle: (Title) -> Unit,
    recent: List<String>, rememberQuery: (String) -> Unit, removeQuery: (String) -> Unit, clearHistory: () -> Unit
) {
    val trimmed = query.trim()
    var revision by remember(trimmed) { mutableIntStateOf(0) }
    val submitted = remember(trimmed) { CompletableDeferred<Unit>() }
    var filter by rememberSaveable { mutableStateOf("全部") }
    val focus = LocalFocusManager.current
    LaunchedEffect(trimmed, search.values.any { it.isSuccess }) {
        if (trimmed.isNotEmpty() && search.values.any { it.isSuccess } && !recent.firstOrNull().equals(trimmed, true)) {
            kotlinx.coroutines.delay(800)
            rememberQuery(trimmed)
        }
    }
    LaunchedEffect(trimmed, revision) {
        if (trimmed.isEmpty() || Kind.entries.all { search[it] != null }) return@LaunchedEffect
        if (revision == 0) {
            for (kind in Kind.entries) {
                if (search[kind] == null) MediaCatalog.cachedSearch(kind, trimmed)?.let { search[kind] = Result.success(it) }
            }
            if (Kind.entries.any { search[it] == null }) withTimeoutOrNull(150) { submitted.await() }
        }
        for (type in Kind.entries.filter { search[it] == null }) launch {
            search[type] = attempt { MediaCatalog.search(type, trimmed) }
        }
    }
    Column(Modifier.fillMaxSize().imePadding()) {
        PhoneHeader("搜索")
        val nav = LocalPhoneNav.current
        TextButton({
            nav.navigate(Screen.Search.route)
            nav.currentBackStackEntry?.savedStateHandle?.set("phoneSearch", trimmed)
        }) { Text("搜索全部扩展与媒体库", color = MainText) }
        OutlinedTextField(
            query, { onQuery(it.take(120)) },
            Modifier.fillMaxWidth().padding(horizontal = 20.dp),
            placeholder = { Text("输入电影或剧集名称", color = Subtle) }, singleLine = true,
            leadingIcon = { Icon(Icons.Outlined.Search, null, tint = ActionColor) },
            trailingIcon = { if (query.isNotEmpty()) IconButton({ onQuery("") }) {
                Icon(Icons.Outlined.Close, "清空输入", tint = MainText)
            } },
            shape = RoundedCornerShape(14.dp),
            colors = OutlinedTextFieldDefaults.colors(
                focusedBorderColor = SelectedBorder,
                unfocusedBorderColor = Border,
                focusedContainerColor = SurfaceInk,
                unfocusedContainerColor = SurfaceInk
            ),
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
            keyboardActions = KeyboardActions(onSearch = { if (trimmed.isNotEmpty()) rememberQuery(trimmed); submitted.complete(Unit); focus.clearFocus() })
        )
        Row(Modifier.padding(start = 20.dp, top = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            for (option in listOf("全部", "电影", "剧集")) FilterChip(
                filter == option, { filter = option }, { Text(option) },
                colors = FilterChipDefaults.filterChipColors(selectedContainerColor = ActionColor, selectedLabelColor = Ink)
            )
        }
        if (trimmed.isEmpty() && recent.isNotEmpty()) {
            LazyColumn(Modifier.fillMaxWidth().padding(horizontal = 20.dp)) {
                item { Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("最近搜索", Modifier.weight(1f), color = MainText)
                    TextButton(clearHistory) { Text("清除历史") }
                } }
                items(recent, key = { it }) { term ->
                    Row(Modifier.fillMaxWidth().clickable { onQuery(term); rememberQuery(term); focus.clearFocus() },
                        verticalAlignment = Alignment.CenterVertically) {
                        Text(term, Modifier.weight(1f), color = MainText)
                        IconButton({ removeQuery(term) }) { Icon(Icons.Outlined.Close, "删除 $term", tint = Muted) }
                    }
                }
            }
            return@Column
        }
        val kinds = Kind.entries.filter { filter == "全部" || it.label == filter }
        val failed = kinds.filter { search[it]?.isFailure == true }
        val pending = kinds.filter { search[it] == null }
        val shown = kinds.flatMap { search[it]?.getOrNull().orEmpty() }
        if (shown.isNotEmpty() && pending.isNotEmpty()) {
            Text("正在搜索" + pending.joinToString("、") { it.label } + "…",
                Modifier.padding(horizontal = 20.dp), color = Muted)
        }
        if (trimmed.isNotEmpty() && failed.isNotEmpty()) {
            Row(Modifier.fillMaxWidth().padding(horizontal = 20.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(failed.joinToString("、") { it.label } + "搜索失败", Modifier.weight(1f), color = WarnColor)
                TextButton({
                    failed.forEach { search.remove(it) }
                    revision++
                }) { Text("重试") }
            }
        }
        when {
            trimmed.isEmpty() -> PageState("输入片名查找电影和剧集")
            shown.isNotEmpty() -> androidx.compose.runtime.key(trimmed, filter) { TitleGrid(shown, { rememberQuery(trimmed); onTitle(it) }) }
            pending.isNotEmpty() -> PageState("正在搜索…", loading = true)
            failed.isEmpty() -> PageState("没有找到相关影片")
        }
    }
}

@Composable
internal fun LibraryScreen(favorites: List<PlayTarget>, progress: List<SavedProgress>, loaded: Boolean, onTitle: (Title) -> Unit, onResume: (PlayTarget) -> Unit, onManage: (SavedProgress) -> Unit) {
    var history by rememberSaveable { mutableStateOf(false) }
    Column(Modifier.fillMaxSize()) {
        PhoneHeader("片单")
        PhoneFeatureLinks(listOf("片单管理" to Screen.Library, "合集" to Screen.Collections, "下载" to Screen.Downloads))
        Row(Modifier.padding(horizontal = 20.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            FilterChip(
                !history, { history = false }, { Text("收藏") },
                colors = FilterChipDefaults.filterChipColors(selectedContainerColor = ActionColor, selectedLabelColor = Ink)
            )
            FilterChip(
                history, { history = true }, { Text("继续观看") },
                colors = FilterChipDefaults.filterChipColors(selectedContainerColor = ActionColor, selectedLabelColor = Ink)
            )
        }
        if (history && !loaded && progress.isEmpty()) PageState("正在载入片单…", loading = true)
        else if (!history) {
            if (favorites.isEmpty()) PageState("在影片详情点「收藏」，这里就能找到。")
            else TitleGrid(remember(favorites) { favorites.map { it.asTitle() } }, onTitle)
        } else if (progress.isEmpty()) PageState("看过一段视频后，可以从这里继续。")
        else LazyColumn(contentPadding = PaddingValues(20.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            items(progress, key = { it.target.key }) { entry ->
                val ratio = if (entry.duration > 0L) (entry.position.toFloat() / entry.duration).coerceIn(0f, 1f) else 0f
                val pct = (ratio * 100).toInt().coerceIn(0, 100)
                Row(
                    Modifier
                        .fillMaxWidth()
                        .clip(PanelShape)
                        .background(SurfaceInk)
                        .border(1.dp, Border, PanelShape)
                        .clickable(onClickLabel = "继续观看") { onResume(entry.target) }
                        .padding(12.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Box(
                        Modifier
                            .width(124.dp)
                            .aspectRatio(16f / 9f)
                            .clip(RoundedCornerShape(8.dp))
                    ) {
                        Artwork(entry.target.backdrop ?: entry.target.poster, null, Modifier.fillMaxSize())
                        if (!entry.nextUp) LinearProgressIndicator(
                            { ratio },
                            Modifier.fillMaxWidth().height(3.dp).align(Alignment.BottomCenter),
                            color = ActionColor,
                            trackColor = Border
                        )
                    }
                    Column(Modifier.weight(1f).padding(start = 12.dp), verticalArrangement = Arrangement.spacedBy(5.dp)) {
                        Text(entry.target.label, color = MainText, fontWeight = FontWeight.SemiBold, maxLines = 2, overflow = TextOverflow.Ellipsis)
                        Text(if (entry.nextUp) "下一集待看" else if (entry.duration > 0) "已观看 $pct% · 点按继续" else "点按继续", color = MainText, style = MaterialTheme.typography.bodySmall)
                    }
                    IconButton({ onManage(entry) }) {
                        Icon(Icons.Filled.MoreVert, "管理继续观看", tint = MainText)
                    }
                }
            }
        }
    }
}
