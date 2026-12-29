package app.tvcloud.mobile

import androidx.activity.compose.BackHandler
import androidx.activity.compose.LocalOnBackPressedDispatcherOwner
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.filled.KeyboardArrowRight
import androidx.compose.material.icons.outlined.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.navigation.NavHostController
import com.nuvio.tv.BuildConfig
import com.nuvio.tv.cloud.CloudDriveSettingsRows
import com.nuvio.tv.cloud.CloudEngine
import com.nuvio.tv.cloud.CloudLoginActivity
import com.nuvio.tv.core.build.AppFeaturePolicy
import com.nuvio.tv.data.local.PlayerPreference
import com.nuvio.tv.domain.model.ExperienceMode
import com.nuvio.tv.ui.navigation.Screen
import com.nuvio.tv.ui.screens.settings.*
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.launch

@Composable
internal fun PhoneSettings(nav: NavHostController, onExit: (() -> Unit)? = null) {
    val context = LocalContext.current
    val services = remember(context) { context.phoneServices }
    val profile by services.profiles().activeProfileId.collectAsStateWithLifecycle()
    val experience: ExperienceModeSettingsViewModel = hiltViewModel()
    val essential by remember(experience) { experience.mode.map { it == ExperienceMode.ESSENTIAL } }
        .collectAsStateWithLifecycle(initialValue = null)
    val preferences = remember(services) { services.playerPreferences() }
    val mode by remember(preferences) { preferences.playerSettings.map { it.playerPreference }.distinctUntilChanged() }
        .collectAsStateWithLifecycle(initialValue = null)
    val scope = rememberCoroutineScope()
    val lifecycle = LocalLifecycleOwner.current.lifecycle
    var connected by remember { mutableStateOf(emptySet<String>()) }
    DisposableEffect(lifecycle) {
        val observer = LifecycleEventObserver { _, event ->
            if (event == Lifecycle.Event.ON_RESUME) {
                connected = listOf("aliyun", "quark").filter(CloudEngine::isConnectedLocally).toSet()
            }
        }
        lifecycle.addObserver(observer)
        onDispose { lifecycle.removeObserver(observer) }
    }
    val categories = visibleSettingsCategories(profile == 1, essential == true, BuildConfig.IS_DEBUG_BUILD,
        contentDiscoveryAvailable = AppFeaturePolicy.addonsEnabled || AppFeaturePolicy.pluginsEnabled).filter { category ->
        category != SettingsCategory.TRACKING || BuildConfig.SIMKL_CLIENT_ID.isNotBlank() ||
            BuildConfig.MDBLIST_CLIENT_ID.isNotBlank() ||
            (BuildConfig.TRAKT_CLIENT_ID.isNotBlank() && BuildConfig.TRAKT_CLIENT_SECRET.isNotBlank())
    }
    var selection by rememberSaveable(profile) { mutableStateOf<SettingsCategory?>(null) }
    val active = selection?.takeIf { it in categories }
    val listState = rememberLazyListState()
    val back = LocalOnBackPressedDispatcherOwner.current?.onBackPressedDispatcher
    BackHandler(active != null) { selection = null }
    fun open(screen: Screen) { nav.navigate(screen.route) { launchSingleTop = true } }

    Box(Modifier.fillMaxSize().background(Ink).statusBarsPadding()
        .then(if (onExit != null) Modifier.navigationBarsPadding() else Modifier), contentAlignment = Alignment.TopCenter) {
        Column(Modifier.widthIn(max = 680.dp).fillMaxSize()) {
            if (active != null || onExit != null) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    IconButton({ if (active == null) onExit?.invoke() else back?.onBackPressed() }) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "返回", tint = MainText) }
                    if (active != null) Text("设置", color = Muted, style = MaterialTheme.typography.titleSmall)
                }
            }
            if (essential == null || mode == null) {
                PageState("正在读取设置", loading = true)
            } else if (active == null) {
                PhoneSettingsDirectory(categories, mode!!, connected, listState,
                    chooseMode = { scope.launch { preferences.setPlayerPreference(it) } },
                    connect = { CloudLoginActivity.open(context, it) }, select = { selection = it })
            } else {
                key(active) {
                    var integration by rememberSaveable { mutableStateOf(IntegrationSettingsSection.Hub) }
                    Box(Modifier.fillMaxSize().padding(horizontal = 16.dp)) {
                        SettingsDetailPane(
                            selectedCategory = active,
                            isEssentialMode = essential == true && active != SettingsCategory.PLAYBACK && active != SettingsCategory.CONTENT_DISCOVERY,
                            allowDetailAutofocus = false,
                            contentFocusRequesters = emptyMap(), experienceModeViewModel = experience,
                            integrationSection = integration, onSelectIntegrationSection = { integration = it },
                            integrationHubReturnSection = IntegrationSettingsSection.Hub,
                            integrationHubFocusRequester = remember { FocusRequester() },
                            integrationDebridFocusRequester = remember { FocusRequester() },
                            integrationTmdbFocusRequester = remember { FocusRequester() },
                            integrationMdbListFocusRequester = remember { FocusRequester() },
                            integrationAnimeSkipFocusRequester = remember { FocusRequester() },
                            onNavigateToManageProfiles = { open(Screen.ManageProfiles) },
                            onNavigateToAddons = { open(Screen.AddonManager) }, onNavigateToPlugins = { open(Screen.Plugins) },
                            onNavigateToAuthQrSignIn = { open(Screen.AuthQrSignIn) },
                            onNavigateToSupportersContributors = { open(Screen.SupportersContributors) },
                            onNavigateToLicensesAttributions = { open(Screen.LicensesAttributions) },
                            onNavigateToWatchParty = {}
                        )
                    }
                }
            }
        }
    }
}

@Composable
internal fun PhoneSettingsDirectory(categories: List<SettingsCategory>, mode: PlayerPreference, connected: Set<String>,
    listState: androidx.compose.foundation.lazy.LazyListState, chooseMode: (PlayerPreference) -> Unit,
    connect: (String) -> Unit, select: (SettingsCategory) -> Unit) {
    var pickingPlayer by rememberSaveable { mutableStateOf(false) }
    LazyColumn(state = listState, contentPadding = PaddingValues(start = 20.dp, end = 20.dp, top = 14.dp, bottom = 24.dp),
        verticalArrangement = Arrangement.spacedBy(18.dp)) {
        item("title") { EditorialTitle("设置") }
        item("playback") {
            SettingsBlock("观看") {
                DirectoryRow("默认播放器", mode.label, Icons.Outlined.PlayCircleOutline, MainText) { pickingPlayer = true }
                if (SettingsCategory.PLAYBACK in categories) DirectoryRow("播放设置",
                    if (mode == PlayerPreference.EXTERNAL) "外部播放、扩展选源和磁力缓存" else "播放内核、字幕、音轨和磁力缓存",
                    Icons.Outlined.Tune) {
                    select(SettingsCategory.PLAYBACK)
                }
            }
        }
        item("connections") {
            SettingsBlock("片源与网盘") {
                listOf("aliyun" to "阿里云盘", "quark" to "夸克网盘").forEach { (id, name) ->
                    val linked = id in connected
                    DirectoryRow(name, if (linked) "已连接 · 管理授权" else "未连接 · 登录授权",
                        Icons.Outlined.CloudQueue, if (id == "aliyun") AliColor else QuarkColor) { connect(id) }
                }
                CloudDriveSettingsRows()
            }
        }
        val groups = listOf(
            "个性化" to listOf(SettingsCategory.PROFILES, SettingsCategory.APPEARANCE, SettingsCategory.LAYOUT),
            "内容与服务" to listOf(SettingsCategory.CONTENT_DISCOVERY, SettingsCategory.INTEGRATION, SettingsCategory.TRACKING),
            "应用" to listOf(SettingsCategory.ADVANCED, SettingsCategory.DEBUG, SettingsCategory.ABOUT)
        )
        groups.forEach { (heading, entries) ->
            val available = entries.filter { it in categories }
            if (available.isNotEmpty()) item(heading) {
                SettingsBlock(heading) {
                    available.forEach { category ->
                        val spec = settingsSectionSpec(category)
                        val summary = when (category) {
                            SettingsCategory.LAYOUT -> "仅影响个性化首页、扩展详情和选源页，默认首页布局固定"
                            SettingsCategory.CONTENT_DISCOVERY -> "扩展、插件和媒体服务器"
                            SettingsCategory.INTEGRATION -> "媒体信息与第三方服务"
                            SettingsCategory.ABOUT -> "CloudTV 手机版 " + BuildConfig.VERSION_NAME
                            else -> null
                        }
                        val title = when (category) {
                            SettingsCategory.PROFILES -> "个人资料"
                            SettingsCategory.APPEARANCE -> "外观"
                            SettingsCategory.LAYOUT -> "扩展页面布局"
                            SettingsCategory.CONTENT_DISCOVERY -> "内容与发现"
                            SettingsCategory.INTEGRATION -> "服务连接"
                            SettingsCategory.TRACKING -> "观看记录同步"
                            SettingsCategory.ADVANCED -> "高级设置"
                            SettingsCategory.DEBUG -> "调试"
                            SettingsCategory.ABOUT -> "关于"
                            else -> spec.title
                        }
                        DirectoryRow(title, summary, spec.icon ?: Icons.Outlined.Settings) { select(category) }
                    }
                }
            }
        }
    }
    if (pickingPlayer) SettingsSingleChoiceDialog("默认播放器", PlayerPreference.entries.map {
        SettingsPickerOption(it, when (it) {
            PlayerPreference.INTERNAL -> "内置播放器"
            PlayerPreference.EXTERNAL -> "外部播放器"
            PlayerPreference.ASK_EVERY_TIME -> it.label
        })
    }, mode, { chooseMode(it); pickingPlayer = false }, { pickingPlayer = false })
}

@Composable
private fun SettingsBlock(title: String, content: @Composable ColumnScope.() -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(7.dp)) {
        Text(title, color = MainText, style = MaterialTheme.typography.labelLarge, fontWeight = FontWeight.SemiBold)
        Surface(shape = RoundedCornerShape(18.dp), color = SurfaceInk) { Column(content = content) }
    }
}

@Composable
private fun DirectoryRow(title: String, summary: String?, icon: ImageVector, tint: Color = Muted, click: () -> Unit) {
    Row(Modifier.fillMaxWidth().clickable(onClick = click).heightIn(min = 54.dp).padding(horizontal = 14.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        Box(Modifier.size(34.dp).background(tint.copy(alpha = .10f), RoundedCornerShape(10.dp)), contentAlignment = Alignment.Center) {
            Icon(icon, null, tint = tint, modifier = Modifier.size(19.dp))
        }
        Column(Modifier.weight(1f)) {
            Text(title, color = MainText, style = MaterialTheme.typography.titleSmall)
            if (summary != null) Text(summary, color = Muted, style = MaterialTheme.typography.bodySmall)
        }
        Icon(Icons.AutoMirrored.Filled.KeyboardArrowRight, null, tint = Subtle, modifier = Modifier.size(18.dp))
    }
}
