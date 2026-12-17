package app.tvcloud.mobile

import android.content.Context
import androidx.activity.compose.LocalActivity
import androidx.activity.ComponentActivity
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.navigation.NavHostController
import com.nuvio.tv.core.profile.ProfileManager
import com.nuvio.tv.core.torrent.TorrentSettings
import com.nuvio.tv.domain.model.LibraryEntryInput
import com.nuvio.tv.data.local.PlayerSettings
import com.nuvio.tv.data.local.StreamAutoPlayMode
import com.nuvio.tv.domain.repository.LibraryRepository
import com.nuvio.tv.ui.navigation.NuvioNavHost
import com.nuvio.tv.ui.navigation.Screen
import dagger.hilt.EntryPoint
import dagger.hilt.InstallIn
import dagger.hilt.android.EntryPointAccessors
import dagger.hilt.components.SingletonComponent

@EntryPoint
@InstallIn(SingletonComponent::class)
internal interface PhoneServices {
    fun playerPreferences(): com.nuvio.tv.data.local.PlayerSettingsDataStore
    fun profiles(): ProfileManager
    fun torrents(): TorrentSettings
    fun library(): LibraryRepository
    fun searchHistory(): com.nuvio.tv.data.local.SearchHistoryDataStore
    fun bingeGroups(): com.nuvio.tv.data.local.BingeGroupCacheDataStore
    fun history(): com.nuvio.tv.domain.repository.WatchProgressRepository
}

internal val Context.phoneServices: PhoneServices
    get() = EntryPointAccessors.fromApplication(applicationContext, PhoneServices::class.java)

internal val LocalPhoneNav = staticCompositionLocalOf<NavHostController> { error("Phone navigation required") }

// The shared picker owns regex matching, saved links and next-episode source groups.
internal suspend fun PlayerSettings.useAutoSelection(manual: Boolean, hasSavedGroup: suspend () -> Boolean): Boolean =
    !manual && (streamAutoPlayMode != StreamAutoPlayMode.MANUAL || streamReuseLastLinkEnabled ||
        (streamAutoPlayReuseBingeGroup && streamAutoPlayPreferBingeGroupForNextEpisode && hasSavedGroup()))

internal fun PlayTarget.streamRoute(manualSelection: Boolean, startFromBeginning: Boolean = false) = Screen.Stream.createRoute(
    videoId = videoId,
    contentType = ref.type, title = label, poster = poster, backdrop = backdrop,
    season = season.takeIf { episode > 0 }, episode = episode.takeIf { it > 0 }, episodeName = episodeTitle,
    contentId = ref.id, contentName = title, manualSelection = manualSelection,
    startFromBeginning = startFromBeginning, contentLanguage = contentLanguage
)

internal fun Title.libraryInput() = LibraryEntryInput(
    itemId = ref.id, itemType = ref.kind.api, title = name, year = year.toIntOrNull(),
    imdbId = ref.id.takeIf { it.startsWith("tt") }, tmdbId = ref.id.removePrefix("tmdb:").toIntOrNull(),
    poster = poster, background = backdrop, description = synopsis, genres = genres
)

@Composable
internal fun PhoneFeatureLinks(items: List<Pair<String, Screen>>) {
    val nav = LocalPhoneNav.current
    Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
        items.forEach { (title, screen) -> TextButton({ nav.navigate(screen.route) { launchSingleTop = true } }) {
            Text(title, color = MainText)
        } }
    }
}

private val destinations = listOf(
    "首页" to Screen.Home, "个性化首页" to Screen.PhoneFeeds, "发现" to Screen.Discover, "搜索" to Screen.Search,
    "片单" to Screen.Library, "下载" to Screen.Downloads, "全局设置" to Screen.Settings
)

@Composable
internal fun PhoneNavigation(nav: NavHostController, start: String, route: String?, switchProfile: () -> Unit) {
    val activity = LocalActivity.current as ComponentActivity
    val back = { activity.onBackPressedDispatcher.onBackPressed() }
    var menu by remember(route) { mutableStateOf(false) }
    val fullScreen = route == Screen.Settings.route || route == Screen.Player.route || route == Screen.Home.route ||
        route == Screen.ExperienceModeSelection.route || route == Screen.LayoutSelection.route
    Column(Modifier.fillMaxSize()) {
        if (!fullScreen && route != null) Row(
            Modifier.fillMaxWidth().statusBarsPadding(), verticalAlignment = Alignment.CenterVertically
        ) {
            IconButton(back) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "返回", tint = MainText) }
            Spacer(Modifier.weight(1f))
            Box {
                IconButton({ menu = true }) { Icon(Icons.Default.MoreVert, "导航", tint = MainText) }
                DropdownMenu(menu, { menu = false }) {
                    destinations.forEach { (name, screen) -> DropdownMenuItem({ Text(name) }, {
                        menu = false
                        if (screen == Screen.Home && nav.popBackStack(Screen.Home.route, false)) Unit
                        else nav.navigate(screen.route) { launchSingleTop = true }
                    }) }
                    DropdownMenuItem({ Text("切换个人资料") }, { menu = false; switchProfile() })
                }
            }
        }
        val gesture = if (route == Screen.Detail.route) Modifier.detailSwipeBack(back) else Modifier
        Box(Modifier.weight(1f).then(gesture)) { NuvioNavHost(nav, start) }
    }
}
