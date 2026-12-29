package app.tvcloud.mobile

import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.viewModels
import androidx.compose.foundation.layout.*
import androidx.compose.material3.Button
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import com.nuvio.tv.cloud.CloudCandidate
import com.nuvio.tv.cloud.CloudEngine
import com.nuvio.tv.cloud.CloudPlaybackFailure
import com.nuvio.tv.cloud.candidates
import com.nuvio.tv.ui.navigation.Screen
import com.nuvio.tv.ui.screens.player.PlayerEvent
import com.nuvio.tv.ui.screens.player.PlayerScreen
import com.nuvio.tv.ui.screens.player.PlayerViewModel
import com.nuvio.tv.ui.screens.player.PostPlayRecommendation
import com.nuvio.tv.ui.theme.NuvioTheme
import dagger.hilt.android.AndroidEntryPoint
import kotlinx.coroutines.flow.first
import org.json.JSONObject
import java.net.URLEncoder
import java.util.UUID

@AndroidEntryPoint
class PlaybackActivity : ComponentActivity() {
    private val model by viewModels<PlayerViewModel>()
    private lateinit var target: PlayTarget
    private var externalActive = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        target = intent.getStringExtra("target")?.let { PlayTarget.from(JSONObject(it)) } ?: return finish()
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        WindowCompat.setDecorFitsSystemWindows(window, false)
        WindowCompat.getInsetsController(window, window.decorView).apply {
            systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            hide(WindowInsetsCompat.Type.systemBars())
        }
        val expired = intent.hasExtra("sourceId") && intent.getStringExtra("process") != process
        setContent { NuvioTheme {
            if (expired) ReopenSource() else Playback()
        } }
    }

    @Composable
    private fun ReopenSource() {
        var attemptNumber by remember { mutableIntStateOf(0) }
        var failure by remember { mutableStateOf<String?>(null) }
        var status by remember { mutableStateOf("正在重新查找片源") }
        LaunchedEffect(attemptNumber) {
            failure = null
            status = "正在重新查找片源"
            val result = attempt {
                val rows = CloudEngine.candidates(target.ref.kind.api, target.ref.id, target.season.takeIf { target.episode > 0 },
                    target.episode.takeIf { it > 0 }).first { list -> list.any { it.id == intent.getStringExtra("sourceId") } }
                val row = rows.first { it.id == intent.getStringExtra("sourceId") }
                val url = CloudEngine.openSource(this@PlaybackActivity, row.provider, row.ticket, target.label) {
                    status = it.status
                }
                if (url != null) startActivity(cloudIntent(this@PlaybackActivity, target, url, row,
                    requireNotNull(intent.getStringExtra("profileId")).toInt())
                    .addFlags(Intent.FLAG_ACTIVITY_FORWARD_RESULT))
                finish()
            }
            result.onFailure { failure = (it as? CloudPlaybackFailure)?.userMessage ?: "未找到原片源，请重试或返回换源" }
        }
        Column(Modifier.fillMaxSize(), verticalArrangement = Arrangement.Center, horizontalAlignment = Alignment.CenterHorizontally) {
            Text(failure ?: "$status…")
            if (failure != null) Button(onClick = { attemptNumber++ }) { Text("重新获取片源") }
            Button(onClick = { finish() }) { Text(if (failure == null) "取消" else "返回换源") }
        }
    }

    private fun activeTarget(): PlayTarget {
        val state = model.uiState.value
        return target.copy(season = state.currentSeason ?: target.season, episode = state.currentEpisode ?: target.episode,
            episodeTitle = state.currentEpisodeTitle ?: target.episodeTitle,
            videoId = if (state.currentEpisode != null && state.currentSeason != null)
                "${target.ref.id}:${state.currentSeason}:${state.currentEpisode}" else target.videoId)
    }

    private fun finishAt(route: String) {
        setResult(RESULT_OK, Intent().putExtra(NEXT_ROUTE, route))
        finish()
    }

    private fun recommendation(item: PostPlayRecommendation, play: Boolean, manual: Boolean = false) {
        finishAt(Screen.Detail.createRoute(item.id, item.contentType, addonBaseUrl = item.sourceAddonBaseUrl,
            heroBackdropUrl = item.backdrop, playOnLoad = play, manualSelection = manual))
    }

    @Composable
    private fun Playback() {
        val vm = model
        val ui by vm.uiState.collectAsState()
        var externalOnStart by rememberSaveable { mutableStateOf(intent.getBooleanExtra("external", false)) }
        val launchExternal = rememberExternalPlayback(allowPlayerUrl = { url ->
            url == vm.getCurrentStreamUrl() && ui.isTorrentStream && android.net.Uri.parse(url).host == "127.0.0.1"
        }, onReturn = { externalActive = false }) { position -> vm.onEvent(PlayerEvent.OnSeekTo(position)) }
        val external = {
            val url = vm.getCurrentStreamUrl()
            if (url.isCloudPlayback() || ui.isTorrentStream) {
                externalActive = launchExternal(activeTarget(), url, vm.playbackTimeline.value.currentPosition)
            } else {
                vm.launchInExternalPlayer(this, vm.playbackTimeline.value.currentPosition) { if (it) finish() }
            }
            Unit
        }
        LaunchedEffect(ui.isPlaying) {
            if (ui.isPlaying) {
                if (externalOnStart) { externalOnStart = false; external() }
            }
        }
        PlayerScreen(viewModel = vm, phoneExternal = external, externalActive = { externalActive },
            onBackPress = { _, _, _, _, _ -> finish() },
            onPlaybackErrorBack = ::finish,
            onPlaybackEnded = { videoId, season, episode, _ ->
                if (videoId != null && season != null && episode != null) {
                    finishAt(Screen.Stream.createRoute(videoId, target.ref.kind.api, target.title,
                        poster = target.poster, backdrop = target.backdrop, season = season, episode = episode,
                        contentId = target.ref.id, contentName = target.title, contentLanguage = target.contentLanguage, profileId = intent.getStringExtra("profileId")?.toIntOrNull()))
                } else finish()
            },
            onPlayRecommendation = { item, manual -> recommendation(item, true, manual) },
            onOpenRecommendationDetails = { recommendation(it, false) })
    }

    companion object {
        internal const val NEXT_ROUTE = "next_route"
        private val process = UUID.randomUUID().toString()
        private fun launch(context: Context, target: PlayTarget,
            profileId: Int = context.phoneServices.profiles().activeProfileId.value) = Intent(context, PlaybackActivity::class.java).apply {
            putExtra("profileId", profileId.toString())
            putExtra("process", process)
            putExtra("target", target.json().toString())
            putExtra("title", encode(target.label))
            putExtra("contentName", encode(target.title))
            putExtra("contentType", target.ref.kind.api)
            putExtra("contentId", target.ref.id)
            putExtra("videoId", target.videoId)
            target.contentLanguage?.let { putExtra("contentLanguage", encode(it)) }
            target.poster?.let { putExtra("poster", encode(it)) }
            target.backdrop?.let { putExtra("backdrop", encode(it)) }
            if (target.episode > 0) {
                putExtra("season", target.season.toString()); putExtra("episode", target.episode.toString())
                putExtra("episodeTitle", encode(target.episodeTitle))
            }
        }

        internal fun cloudIntent(context: Context, target: PlayTarget, url: String, candidate: CloudCandidate,
            profileId: Int = context.phoneServices.profiles().activeProfileId.value): Intent {
            require(url.isCloudPlayback())
            return launch(context, target, profileId).putExtra("streamUrl", url).putExtra("sourceId", candidate.id)
                .apply { if (candidate.bytes > 0) putExtra("videoSize", candidate.bytes.toString()) }
                .putExtra("filename", encode(candidate.fileName)).putExtra("streamName", encode(candidate.resolution))
                .putExtra("streamDescription", encode(candidate.format))
                .putExtra("addonName", encode(if (candidate.provider == "quark") "夸克网盘" else "阿里云盘"))
        }

        internal fun localIntent(context: Context, target: PlayTarget, stream: com.nuvio.tv.domain.model.Stream): Intent {
            require(stream.sourceId == com.nuvio.tv.cloud.CloudLocalSources.id)
            return launch(context, target).putExtra("streamUrl", requireNotNull(stream.url))
                .putExtra("filename", encode(stream.behaviorHints?.filename.orEmpty()))
                .putExtra("videoSize", stream.behaviorHints?.videoSize?.toString())
                .putExtra("addonName", encode(stream.addonName))
        }

        internal fun magnetIntent(context: Context, target: PlayTarget, ticket: String, external: Boolean): Intent {
            val row = JSONObject(ticket)
            val hash = row.getString("hash")
            require(hash.matches(Regex("[0-9a-f]{40}")))
            val launch = launch(context, target).putExtra("streamUrl", "magnet:?xt=urn:btih:$hash")
                .putExtra("infoHash", hash).putExtra("filename", encode(row.getString("filename")))
                .putExtra("videoSize", row.getLong("size").toString()).putExtra("streamName", encode(row.getString("resolution")))
                .putExtra("streamDescription", encode(row.getString("label")))
                .putExtra("addonName", encode("免费磁力")).putExtra("sources", encode(row.getJSONArray("sources").toString()))
                .putExtra("external", external)
            if (target.episode == 0 && !row.isNull("fileIdx")) launch.putExtra("fileIdx", row.getInt("fileIdx").toString())
            return launch
        }

        private fun encode(value: String): String = URLEncoder.encode(value, "UTF-8")
    }
}
