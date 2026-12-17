package app.tvcloud.mobile

import com.nuvio.tv.ui.navigation.Screen
import com.nuvio.tv.ui.screens.home.HomeEvent
import com.nuvio.tv.ui.screens.home.HomeViewModel
import com.nuvio.tv.ui.screens.home.canMarkWatched
import kotlinx.coroutines.flow.first

import com.nuvio.tv.data.local.PlayerPreference
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Home
import androidx.compose.material.icons.outlined.Explore
import androidx.compose.material.icons.outlined.Search
import androidx.compose.material.icons.outlined.Settings
import androidx.compose.material.icons.outlined.VideoLibrary
import androidx.compose.ui.unit.sp
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.darkColorScheme
import androidx.compose.ui.Alignment
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.saveable.rememberSaveableStateHolder
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import com.nuvio.tv.cloud.FeaturedFeedState
import com.nuvio.tv.ui.components.LocalStartupLoadingState
import com.nuvio.tv.cloud.featuredCategories
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.distinctUntilChanged

@Composable
internal fun PhoneHome(nav: androidx.navigation.NavHostController) {
    val context = LocalContext.current
    val services = remember(context) { context.phoneServices }
    val profile by services.profiles().activeProfileId.collectAsStateWithLifecycle()
    androidx.compose.runtime.CompositionLocalProvider(LocalPhoneNav provides nav) {
        PhoneHomeSurface { androidx.compose.runtime.key(profile) { PhoneApp() } }
    }
}

@Composable
internal fun PhoneHomeSurface(content: @Composable () -> Unit) {
    val startup = LocalStartupLoadingState.current
    MaterialTheme(colorScheme = darkColorScheme(
        primary = ActionColor, onPrimary = Ink, background = Ink, surface = SurfaceInk,
        onSurface = MainText, onBackground = MainText, outline = Border
    ), content = content)
    LaunchedEffect(startup) { startup?.complete = true }
}

private enum class Tab(val title: String, val icon: ImageVector) {
    HOME("首页", Icons.Outlined.Home), DISCOVER("发现", Icons.Outlined.Explore),
    SEARCH("搜索", Icons.Outlined.Search),
    LIBRARY("片单", Icons.Outlined.VideoLibrary), SETTINGS("设置", Icons.Outlined.Settings)
}

@Composable
private fun PhoneApp() {
    var tab by rememberSaveable { mutableStateOf(Tab.HOME.name) }
    var query by rememberSaveable { mutableStateOf("") }
    val searchResults = remember(query.trim()) { mutableStateMapOf<Kind, Result<List<Title>>>() }
    var featuredCategoryId by rememberSaveable { mutableStateOf<String?>(null) }
    var featuredListId by rememberSaveable { mutableStateOf<String?>(null) }
    var featuredFilter by rememberSaveable { mutableStateOf("") }
    val browseState = rememberSaveableStateHolder()
    var detailId by rememberSaveable { mutableStateOf<String?>(null) }
    var detailKind by rememberSaveable { mutableStateOf(Kind.MOVIE.name) }
    var directResume by rememberSaveable { mutableStateOf(false) }
    var sourceSeason by rememberSaveable { mutableIntStateOf(-1) }
    var sourceEpisode by rememberSaveable { mutableIntStateOf(-1) }
    var initial by remember { mutableStateOf<Title?>(null) }
    val activeRef = detailId?.let { TitleRef(Kind.valueOf(detailKind), it) }
    val category = featuredCategories.firstOrNull { it.id == featuredCategoryId }
    val featuredList = category?.lists?.firstOrNull { it.id == featuredListId }
    val featuredState = remember(featuredList, featuredFilter) {
        featuredList?.let { FeaturedFeedState(it, featuredFilter) }
    }
    val nested = activeRef != null || category != null
    val context = LocalContext.current
    val nav = LocalPhoneNav.current
    val player = androidx.activity.compose.rememberLauncherForActivityResult(
        androidx.activity.result.contract.ActivityResultContracts.StartActivityForResult()
    ) { result ->
        if (result.resultCode == android.app.Activity.RESULT_OK) {
            result.data?.getStringExtra(PlaybackActivity.NEXT_ROUTE)?.let { nav.navigate(it) }
        }
    }
    val repository = remember(context) { context.phoneServices.library() }
    val preferences = remember(context) { context.phoneServices.playerPreferences() }
    val playerMode by remember(preferences) {
        preferences.playerSettings.map { it.playerPreference }.distinctUntilChanged()
    }.collectAsStateWithLifecycle(PlayerPreference.INTERNAL)
    val browsePrefs = remember(context) { context.getSharedPreferences("phone_settings", 0) }
    val home: HomeViewModel = androidx.hilt.navigation.compose.hiltViewModel()
    val loaded by home.initialCwResolved.collectAsStateWithLifecycle()
    val progress by remember(home) {
        home.uiState.map { it.continueWatchingItems }.distinctUntilChanged()
            .map { items -> items.map { it.phoneProgress() }.distinctBy { it.target.key } }
    }.collectAsStateWithLifecycle(emptyList())
    var managing by remember { mutableStateOf<SavedProgress?>(null) }
    val searches = remember(context) { context.phoneServices.searchHistory() }
    val recentSearches by searches.recentSearches.collectAsStateWithLifecycle(emptyList())
    val openExternal = rememberExternalPlayback()
    val catalog = remember { mutableStateMapOf<Shelf, Result<CatalogPage>>() }
    val discovery = remember(browsePrefs) { PhoneDiscoverState(browsePrefs) }
    val shelfRequests = remember { mutableStateMapOf<Shelf, kotlinx.coroutines.Job>() }
    val shelfPageErrors = remember { mutableStateMapOf<Shelf, Unit>() }
    val scope = rememberCoroutineScope()

    fun loadShelf(shelf: Shelf, retry: Boolean = false, more: Boolean = false) {
        val previous = catalog[shelf]?.getOrNull()
        if ((!retry && shelf in shelfRequests) || (!retry && !more && catalog[shelf] != null) ||
            (more && previous?.hasMore != true)) return
        if (retry) shelfRequests.remove(shelf)?.cancel()
        shelfPageErrors.remove(shelf)
        if (!more) catalog.remove(shelf)
        val request = scope.launch(start = kotlinx.coroutines.CoroutineStart.LAZY) {
            val self = coroutineContext[kotlinx.coroutines.Job]
            try {
                val result = attempt { MediaCatalog.page(shelf, previous?.nextOffset?.takeIf { more } ?: 0, refresh = retry) }
                if (shelfRequests[shelf] !== self) return@launch
                if (more && previous != null) {
                    result.onSuccess { page ->
                        val merged = (previous.titles + page.titles).distinctBy { it.ref }
                        val consecutiveDuplicates = if (merged.size == previous.titles.size) previous.duplicatePages + 1 else 0
                        catalog[shelf] = Result.success(page.copy(
                            titles = merged, hasMore = page.hasMore && consecutiveDuplicates < 3,
                            duplicatePages = consecutiveDuplicates
                        ))
                    }.onFailure { shelfPageErrors[shelf] = Unit }
                } else catalog[shelf] = result
            } finally {
                if (shelfRequests[shelf] === self) shelfRequests.remove(shelf)
            }
        }
        shelfRequests[shelf] = request
        request.start()
    }
    fun open(title: Title) {
        if (!title.ref.inCatalog) {
            nav.navigate(Screen.Detail.createRoute(title.ref.id, title.ref.type))
            return
        }
        initial = title
        detailKind = title.ref.kind.name
        detailId = title.ref.id
    }
    var selecting by remember { mutableStateOf(false) }
    fun selectSource(target: PlayTarget, resume: Boolean, manual: Boolean = false, restart: Boolean = false) {
        if (selecting) return
        selecting = true
        scope.launch {
            try {
                val settings = preferences.playerSettings.first()
                val shared = !target.ref.inCatalog || restart || settings.useAutoSelection(manual) {
                    context.phoneServices.bingeGroups().get(target.ref.id) != null
                }
                if (shared) {
                    nav.navigate(target.streamRoute(manualSelection = manual, startFromBeginning = restart))
                } else {
                    if (resume) open(target.asTitle())
                    directResume = resume
                    sourceSeason = target.season
                    sourceEpisode = target.episode
                }
            } catch (error: java.io.IOException) {
                android.widget.Toast.makeText(context, "读取选源设置失败，请重试", android.widget.Toast.LENGTH_SHORT).show()
            } finally {
                selecting = false
            }
        }
    }
    fun resumeFrom(target: PlayTarget) {
        val entry = progress.firstOrNull { it.target == target }
        if (entry != null && !entry.item.canMarkWatched()) open(target.asTitle())
        else selectSource(target, resume = true)
    }
    managing?.let { entry ->
        val target = entry.target
        ProgressActions(entry, dismiss = { managing = null }, details = { open(target.asTitle()) },
            restart = { selectSource(target, resume = true, restart = true) },
            manual = { selectSource(target, resume = true, manual = true) },
            watched = { home.onEvent(HomeEvent.OnMarkContinueWatchingWatched(entry.item)) },
            remove = { home.onEvent(entry.removalEvent()) })
    }
    fun back() {
        when {
            sourceSeason >= 0 -> {
                sourceSeason = -1
                sourceEpisode = -1
                if (directResume) {
                    directResume = false
                    detailId = null
                    initial = null
                }
            }
            activeRef != null -> { detailId = null; initial = null }
            featuredList != null -> { featuredListId = null; featuredFilter = "" }
            category != null -> featuredCategoryId = null
            else -> tab = Tab.HOME.name
        }
    }
    BackHandler(nested || tab != Tab.HOME.name, onBack = ::back)

    Scaffold(
        containerColor = Ink,
        contentWindowInsets = WindowInsets(0, 0, 0, 0),
        bottomBar = {
            if (!nested) Box(Modifier.fillMaxWidth().navigationBarsPadding().padding(10.dp),
                contentAlignment = Alignment.Center) {
                Surface(
                    color = SurfaceInk.copy(alpha = .96f),
                    shape = RoundedCornerShape(32.dp),
                    border = androidx.compose.foundation.BorderStroke(1.dp, Color.White.copy(alpha = .14f)),
                    shadowElevation = 8.dp
                ) {
                    Row(Modifier.widthIn(max = 520.dp).fillMaxWidth().padding(5.dp),
                        verticalAlignment = Alignment.CenterVertically) {
                        Tab.entries.forEach { item ->
                            val isSelected = tab == item.name
                            Column(
                                Modifier.weight(1f).heightIn(min = 52.dp)
                                    .clip(RoundedCornerShape(28.dp))
                                    .background(if (isSelected) SelectedFill else Color.Transparent)
                                    .semantics { selected = isSelected }
                                    .clickable(role = Role.Tab) { tab = item.name }
                                    .padding(vertical = 5.dp),
                                horizontalAlignment = Alignment.CenterHorizontally,
                                verticalArrangement = Arrangement.Center
                            ) {
                                val tint = if (isSelected) ActionColor else Subtle
                                Icon(item.icon, null, tint = tint, modifier = Modifier.size(23.dp))
                                Text(item.title, color = tint, fontSize = 12.sp, lineHeight = 18.sp,
                                    fontWeight = if (isSelected) FontWeight.Bold else FontWeight.Medium)
                            }
                        }
                    }
                }
            }
        }
    ) { padding ->
        Box(Modifier.fillMaxSize().background(Ink).padding(padding).then(
            if (nested) Modifier.navigationBarsPadding() else Modifier
        )) {
            when {
                activeRef != null -> {
                    val favorite by remember(activeRef) {
                        repository.isInLibrary(activeRef.id, activeRef.kind.api)
                    }.collectAsStateWithLifecycle(false)
                    TitleRoute(
                        ref = activeRef, preview = initial, favorite = favorite, progress = progress,
                        sourceSeason = sourceSeason, sourceEpisode = sourceEpisode, onBack = ::back,
                        onFavorite = { title -> scope.launch {
                            val result = attempt { repository.toggleDefault(title.libraryInput()) }
                            if (result.getOrNull()?.requiresRemovalConfirmation == true) {
                                nav.navigate(com.nuvio.tv.ui.navigation.Screen.Detail.createRoute(title.ref.id, title.ref.kind.api))
                            } else if (result.isFailure) android.widget.Toast.makeText(context, "收藏更新失败，请重试", android.widget.Toast.LENGTH_SHORT).show()
                        } },
                        onSources = { target, manual -> selectSource(target, resume = false, manual = manual) },
                        onLocal = { target, stream -> player.launch(PlaybackActivity.localIntent(context, target, stream)) },
                        playerMode = playerMode,
                        onPlay = { target, url, candidate, external ->
                            when {
                                candidate.provider == "magnet" -> player.launch(PlaybackActivity.magnetIntent(context, target, candidate.ticket, external))
                                url != null && external -> openExternal(target, url, progress.firstOrNull { it.target.key == target.key }?.position ?: 0L)
                                url != null -> player.launch(PlaybackActivity.cloudIntent(context, target, url, candidate))
                            }
                        }
                    )
                }
                featuredList != null && featuredState != null -> browseState.SaveableStateProvider("${featuredList.id}/$featuredFilter") {
                    FeaturedListScreen(featuredList, featuredFilter, { featuredFilter = it }, featuredState, ::back, ::open)
                }
                category != null -> browseState.SaveableStateProvider(category.id) {
                    FeaturedCategoryScreen(category, ::back) { featuredListId = it.id }
                }
                else -> when (Tab.valueOf(tab)) {
                    Tab.DISCOVER -> browseState.SaveableStateProvider("catalog-browser") {
                        BrowseCatalogScreen(discovery, ::back, ::open)
                    }
                    Tab.HOME -> browseState.SaveableStateProvider("home") {
                        HomeScreen(catalog, progress, { tab = Tab.SEARCH.name }, { featuredCategoryId = it.id }, ::open,
                            { loadShelf(it) }, { loadShelf(it, retry = true) },
                            ::resumeFrom, { managing = it },
                            shelfRequests.keys, shelfPageErrors.keys,
                            { shelf, retry -> loadShelf(shelf, retry = retry, more = true) })
                    }
                    Tab.SEARCH -> browseState.SaveableStateProvider("search") {
                        SearchScreen(query, { query = it }, searchResults, ::open, recentSearches,
                            rememberQuery = { scope.launch { searches.saveRecentSearch(it) } },
                            removeQuery = { scope.launch { searches.removeRecentSearch(it) } },
                            clearHistory = { scope.launch { searches.clearRecentSearches() } })
                    }
                    Tab.LIBRARY -> browseState.SaveableStateProvider("library") {
                        val entries by repository.libraryItems.collectAsStateWithLifecycle(emptyList())
                        val favorites = remember(entries) { entries.map { item ->
                            PlayTarget(TitleRef.fromLibrary(item.type, item.id), item.name, item.poster, item.background, 0, 0, "")
                        }.distinctBy { it.ref } }
                        LibraryScreen(favorites, progress, loaded, ::open, ::resumeFrom) { managing = it }
                    }
                    Tab.SETTINGS -> browseState.SaveableStateProvider("settings") {
                        PhoneSettings(nav)
                    }
                }
            }
        }
    }
}

internal inline fun <T> attempt(block: () -> T): Result<T> = try {
    Result.success(block())
} catch (cancelled: CancellationException) {
    throw cancelled
} catch (failure: Exception) {
    Result.failure(failure)
}
