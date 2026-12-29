package app.tvcloud.mobile

import com.nuvio.tv.cloud.CloudCandidate
import com.nuvio.tv.cloud.CloudDrive
import com.nuvio.tv.cloud.CloudDrivePreferences
import com.nuvio.tv.cloud.CloudDriveSelection
import com.nuvio.tv.cloud.CloudDriveSettingsRows
import com.nuvio.tv.cloud.CloudDownloadFiles
import com.nuvio.tv.cloud.CloudDownloadTask
import com.nuvio.tv.cloud.CloudDownloadRequest
import com.nuvio.tv.cloud.CloudDownloadStatus
import com.nuvio.tv.cloud.CloudLocalSources
import com.nuvio.tv.data.local.StreamAutoPlayMode
import com.nuvio.tv.ui.screens.player.PlayerNavigationArgs
import com.nuvio.tv.ui.screens.player.schedulePauseOverlay
import com.nuvio.tv.ui.screens.player.SubtitleSyncCue
import com.nuvio.tv.ui.screens.player.LOCAL_SUBTITLE_PREFIX
import android.media.AudioManager
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.test.swipe
import android.app.Application
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.material3.Text
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.activity.ComponentActivity
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.isSelectable
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.assertIsSelected
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.assertIsOn
import com.nuvio.tv.ui.screens.player.AspectMode
import com.nuvio.tv.data.local.InternalPlayerEngine
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.click
import androidx.compose.ui.zIndex
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.mutableStateOf
import com.nuvio.tv.data.local.PlayerPreference
import com.nuvio.tv.data.local.PlayerSettings
import com.nuvio.tv.ui.screens.settings.P2pSettingsUi
import com.nuvio.tv.ui.screens.settings.PlaybackSection
import com.nuvio.tv.ui.screens.settings.PlaybackSettingsSections
import com.nuvio.tv.ui.screens.settings.PlaybackSettingsTestTags
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.performTouchInput
import androidx.compose.ui.test.swipeDown
import androidx.compose.ui.test.swipeLeft
import androidx.compose.ui.test.swipeRight
import androidx.compose.ui.unit.dp
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.rememberNavController
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.assertIsDisplayed
import com.nuvio.tv.ui.components.LocalStartupLoadingState
import com.nuvio.tv.ui.components.StartupLoadingState
import com.nuvio.tv.ui.components.shouldShowStartupSplash
import com.nuvio.tv.ui.components.startupDestinationForRoute
import com.nuvio.tv.ui.navigation.Screen
import androidx.compose.ui.test.onNodeWithContentDescription
import com.nuvio.tv.ui.screens.player.PlaybackTimelineState
import com.nuvio.tv.ui.screens.player.PlayerEvent
import com.nuvio.tv.ui.screens.player.PlayerUiState
import com.nuvio.tv.ui.screens.player.PlayerViewModel
import com.nuvio.tv.ui.screens.player.PlayerRuntimeController
import com.nuvio.tv.ui.screens.player.maybeAdjustLibassPipelineForTracks
import com.nuvio.tv.ui.screens.player.onVideoInputFormatForHdr
import com.nuvio.tv.data.local.toTrackPreference
import com.nuvio.tv.data.local.LibassRenderMode
import com.nuvio.tv.domain.model.Video
import com.nuvio.tv.domain.model.Stream
import com.nuvio.tv.domain.model.Subtitle
import com.nuvio.tv.ui.screens.player.TrackInfo
import androidx.media3.common.C
import androidx.media3.common.ColorInfo
import androidx.media3.common.Format
import androidx.media3.common.Tracks
import io.mockk.every
import io.mockk.mockk
import io.mockk.verify
import kotlinx.coroutines.flow.MutableStateFlow
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.ConscryptMode

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [28], application = Application::class, qualifiers = "w393dp-h852dp")
@ConscryptMode(ConscryptMode.Mode.OFF)
class PhoneNavigationTest {
    @get:Rule val compose = createAndroidComposeRule<ComponentActivity>()

    @Test fun hdrSourceTagsRecognizeVideoFormatsAndIgnoreDvdAndDolbyAudio() {
        assertEquals("杜比视界", hdrSourceLabel("movie_HDR10_Dolby.Vision.mkv"))
        assertEquals("HDR10+", hdrSourceLabel("HDR10+.HEVC"))
        assertEquals("HDR10", hdrSourceLabel("2160p.HDR10"))
        assertEquals("HLG", hdrSourceLabel("sports_1080p_HLG.mkv"))
        assertEquals(null, hdrSourceLabel("DVDRip 杜比音效 Atmos"))
    }

    @Test fun phoneHomeDismissesStartupSplashWhileCatalogIsLoading() {
        val session = androidx.compose.runtime.mutableStateOf(StartupLoadingState())
        compose.setContent {
            CompositionLocalProvider(LocalStartupLoadingState provides session.value) {
                PhoneHomeSurface { Text("片单载入中") }
                if (shouldShowStartupSplash(true, session.value.complete, startupDestinationForRoute(Screen.Home.route))) {
                    Text("启动中")
                }
            }
        }
        compose.onNodeWithText("启动中").assertDoesNotExist()
        compose.onNodeWithText("片单载入中").assertIsDisplayed()
        compose.runOnIdle { session.value = StartupLoadingState() }
        compose.onNodeWithText("启动中").assertDoesNotExist()
    }

    @Test fun rightSwipeReturnsOnceAndLeavesSeasonScrollingToTheList() {
        var backs = 0
        compose.setContent {
            Column(Modifier.size(330.dp, 370.dp).detailSwipeBack { backs++ }) {
                Box(Modifier.size(320.dp, 220.dp).testTag("synopsis"))
                LazyRow(Modifier.size(320.dp, 100.dp).testTag("seasons")) {
                    items(20) { Text("第 ${it + 1} 季", Modifier.width(100.dp)) }
                }
            }
        }
        compose.onNodeWithTag("synopsis").performTouchInput { swipeLeft(); swipeDown() }
        compose.onNodeWithTag("seasons").performTouchInput { swipeLeft(); swipeRight() }
        compose.runOnIdle { assertEquals(0, backs) }
        compose.onNodeWithTag("synopsis").performTouchInput { swipeRight() }
        compose.runOnIdle { assertEquals(1, backs) }
    }

    @Test fun videoSwipesSeekOnceAndAdjustOnlyTheStartingSide() {
        val player = mockk<PlayerViewModel>(relaxed = true)
        val timeline = MutableStateFlow(PlaybackTimelineState(duration = 90_000, currentPosition = 45_000))
        every { player.playbackTimeline } returns timeline
        val audio = requireNotNull(compose.activity.getSystemService(AudioManager::class.java))
        val stream = AudioManager.STREAM_MUSIC
        val maximum = audio.getStreamMaxVolume(stream)
        audio.setStreamVolume(stream, maximum / 2, 0)
        val window = compose.activity.window
        window.attributes = window.attributes.apply { screenBrightness = .5f }
        compose.setContent {
            Box(Modifier.fillMaxSize().testTag("video")) { PhoneVideoGestures(player, false, true) }
        }
        val video = compose.onNodeWithTag("video")
        video.performTouchInput { swipeLeft(); swipeRight() }
        verify(exactly = 1) { player.onEvent(PlayerEvent.OnSeekTo(0)) }
        verify(exactly = 1) { player.onEvent(PlayerEvent.OnSeekTo(90_000)) }
        video.performTouchInput {
            down(center)
            moveTo(Offset(width * .8f, center.y))
            cancel()
        }
        compose.runOnIdle { timeline.value = timeline.value.copy(isLive = true) }
        video.performTouchInput { swipeRight() }
        verify(exactly = 2) { player.onEvent(match { it is PlayerEvent.OnSeekTo }) }

        video.performTouchInput { swipe(Offset(width * .25f, height * .85f), Offset(width * .25f, height * .15f)) }
        compose.runOnIdle {
            assertEquals(maximum, audio.getStreamVolume(stream))
            assertEquals(.5f, window.attributes.screenBrightness, .001f)
        }
        video.performTouchInput { swipe(Offset(width * .75f, height * .15f), Offset(width * .75f, height * .85f)) }
        compose.runOnIdle {
            assertEquals(maximum, audio.getStreamVolume(stream))
            assertEquals(.01f, window.attributes.screenBrightness, .001f)
        }
        verify(exactly = 0) { player.onEvent(PlayerEvent.OnToggleControls) }
        video.performTouchInput { click() }
        compose.mainClock.advanceTimeBy(400)
        verify(exactly = 1) { player.onEvent(PlayerEvent.OnToggleControls) }
    }

    @Test fun playbackChoicesOnlyApplyTheSelectedOption() {
        val player = mockk<PlayerViewModel>(relaxed = true)
        every { player.playbackTimeline } returns MutableStateFlow(PlaybackTimelineState())
        val video = mutableStateOf(PlayerUiState(showMoreDialog = true, aspectMode = AspectMode.ORIGINAL,
            tunnelingEnabled = false, internalPlayerEngine = InternalPlayerEngine.EXOPLAYER))
        compose.setContent { PhonePlayerControls(video.value, player, {}, emptyList(), {}, null) }
        fun option(text: String) = compose.onNode(isSelectable() and hasText(text))
        fun label(mode: AspectMode) = compose.activity.getString(mode.labelResId)

        compose.onNodeWithText("画面比例").performClick()
        option(label(AspectMode.ORIGINAL)).assertIsSelected().performClick()
        verify(exactly = 0) { player.onEvent(any()) }
        compose.onNodeWithText("画面比例").performClick()
        option(label(AspectMode.CINEMA_ZOOM)).performScrollTo().performClick()
        verify(exactly = 1) { player.onEvent(PlayerEvent.OnSetAspectRatio(AspectMode.CINEMA_ZOOM)) }

        compose.runOnIdle { video.value = video.value.copy(tunnelingEnabled = true, tunneledSurfaceFill = true) }
        compose.onNodeWithText("画面比例").performClick()
        option(label(AspectMode.CINEMA_ZOOM)).assertDoesNotExist()
        option(label(AspectMode.STRETCH)).assertIsSelected()
        option(label(AspectMode.ORIGINAL)).performClick()
        verify { player.onEvent(PlayerEvent.OnSetAspectRatio(AspectMode.ORIGINAL)) }

        compose.onNodeWithText("播放内核").performScrollTo().performClick()
        option("ExoPlayer").assertIsSelected().performClick()
        verify(exactly = 0) { player.onEvent(match { it is PlayerEvent.OnSelectInternalPlayerEngine }) }
        compose.onNodeWithText("播放内核").performClick()
        option("MPV").performClick()
        verify(exactly = 1) { player.onEvent(PlayerEvent.OnSelectInternalPlayerEngine(InternalPlayerEngine.MVP_PLAYER)) }

        compose.runOnIdle { video.value = video.value.copy(showMoreDialog = false) }
        val originalOrientation = compose.activity.requestedOrientation
        compose.onNodeWithContentDescription("屏幕方向").performClick()
        option("竖屏").assertIsSelected()
        compose.runOnIdle { assertEquals(originalOrientation, compose.activity.requestedOrientation) }
        option("横屏").performClick()
        compose.runOnIdle { assertEquals(android.content.pm.ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE,
            compose.activity.requestedOrientation) }
    }

    @Test
    @Config(qualifiers = "zh-rCN-w320dp-h640dp-port-mdpi")
    fun subtitleLanguagesIncludeEverySourceAndKeepSpeedOnNarrowScreens() {
        val player = mockk<PlayerViewModel>(relaxed = true)
        every { player.playbackTimeline } returns MutableStateFlow(PlaybackTimelineState(duration = 90_000))
        var openedPicker = 0
        val sidecar = Subtitle("zh", "file:///a.srt", "zh-tw", "随片源", null, true, label = "繁中版")
        val online = Subtitle("cn", "file:///b.srt", "zhs", "在线源", null, label = "简中版")
        val video = mutableStateOf(PlayerUiState(playbackSpeed = 1.25f, currentEpisode = 1,
            subtitleTracks = listOf(TrackInfo(3, "English SDH", "en"), TrackInfo(8, "双语", "chi")),
            selectedSubtitleTrackIndex = 3, addonSubtitles = listOf(online, sidecar)))
        compose.setContent {
            if (video.value.showSubtitleOverlay) PhonePlayerPanels(video.value, player, { openedPicker++ }) {}
            else PhonePlayerControls(video.value, player, {}, emptyList(), {}, null)
        }
        compose.onNodeWithText("1.25×").assertIsDisplayed().performTouchInput { click() }
        verify { player.onEvent(PlayerEvent.OnShowSpeedDialog) }
        compose.runOnIdle { video.value = video.value.copy(showSubtitleOverlay = true) }
        compose.onNodeWithText("选择本地字幕").assertIsDisplayed().performTouchInput { click() }
        compose.runOnIdle { assertEquals(1, openedPicker) }
        compose.onNodeWithText("English SDH").assertIsSelected()
        compose.onNodeWithText("中文").performTouchInput { click() }
        compose.onNodeWithText("English SDH").assertDoesNotExist()
        compose.onNodeWithText("双语").assertIsDisplayed()
        compose.onNodeWithText("繁中版").assertIsDisplayed()
        compose.onNodeWithText("简中版").assertIsDisplayed()
        verify(exactly = 0) { player.onEvent(match { it is PlayerEvent.OnSelectSubtitleTrack || it is PlayerEvent.OnSelectAddonSubtitle }) }
        compose.onNodeWithText("简中版").performTouchInput { click() }
        verify(exactly = 1) { player.onEvent(PlayerEvent.OnSelectAddonSubtitle(online)) }
        compose.runOnIdle { video.value = video.value.copy(pendingSubtitleChoice = online) }
        compose.onNodeWithText("当前 · ", substring = true).assertIsDisplayed()
        compose.onNodeWithText("加载中…", substring = true).assertIsDisplayed()
        compose.runOnIdle { video.value = video.value.copy(pendingSubtitleChoice = null, failedSubtitleChoice = online) }
        compose.onNodeWithText("简中版").performTouchInput { click() }
        verify(exactly = 2) { player.onEvent(PlayerEvent.OnSelectAddonSubtitle(online)) }
        compose.onNodeWithText("双语").performTouchInput { click() }
        verify { player.onEvent(PlayerEvent.OnSelectSubtitleTrack(8)) }
        val local = Subtitle("a", LOCAL_SUBTITLE_PREFIX + "a.srt", "und", "本地", null, label = "双语.srt")
        compose.runOnIdle { video.value = video.value.copy(selectedAddonSubtitle = local, failedSubtitleChoice = null) }
        compose.onNodeWithText("当前 · 本地 · 双语.srt").assertIsDisplayed()
        compose.onNodeWithText("手动微调").performTouchInput { click() }
        verify { player.onEvent(PlayerEvent.OnShowSubtitleDelayOverlay) }
        compose.onNodeWithText("关闭字幕").performTouchInput { click() }
        verify { player.onEvent(PlayerEvent.OnDisableSubtitles) }
    }

    @Test fun playerButtonsDispatchPlaybackAndSubtitleActions() {
        val player = mockk<PlayerViewModel>(relaxed = true)
        every { player.playbackTimeline } returns MutableStateFlow(PlaybackTimelineState(duration = 90_000))
        val video = androidx.compose.runtime.mutableStateOf(PlayerUiState(isPlaying = true, isHdrVideo = true, seekable = true))
        compose.setContent {
            Box(Modifier.fillMaxSize()) {
                AndroidView({ android.view.View(it).apply { setOnTouchListener { _, _ -> true } } }, Modifier.fillMaxSize())
                PhoneVideoGestures(player, false, true)
                Box(Modifier.fillMaxSize().zIndex(1f)) {
                    PhonePlayerControls(video.value, player, {}, emptyList(), {}, null)
                }
                PhonePlayerPanels(video.value, player, {}) {}
            }
        }
        compose.onNodeWithText("HDR 片源").assertIsDisplayed()
        compose.runOnIdle { video.value = video.value.copy(isHdrVideo = false) }
        compose.onNodeWithText("HDR 片源").assertDoesNotExist()
        compose.onNodeWithContentDescription("暂停").performTouchInput { click() }
        compose.onNodeWithContentDescription("快进").performTouchInput { click() }
        compose.onNodeWithContentDescription("播放进度").performTouchInput { swipeRight() }
        compose.onNodeWithText("字幕").performTouchInput { click() }
        verify(exactly = 1) { player.onEvent(PlayerEvent.OnPlayPause) }
        verify(exactly = 1) { player.onEvent(PlayerEvent.OnSeekForward) }
        verify(exactly = 1) { player.onEvent(match { it is PlayerEvent.OnSeekTo && it.position > 45_000 }) }
        verify(exactly = 1) { player.onEvent(PlayerEvent.OnShowSubtitleOverlay) }
        verify(exactly = 0) { player.onEvent(PlayerEvent.OnToggleControls) }
        compose.runOnIdle { video.value = video.value.copy(showSpeedDialog = true) }
        compose.onNodeWithText("1.5×").performTouchInput { click() }
        verify { player.onEvent(PlayerEvent.OnSetPlaybackSpeed(1.5f)) }
        val sub = Subtitle("cn", "file:///cn.srt", "zh", "字幕", null, isStreamProvided = true, label = "长片名".repeat(60))
        compose.runOnIdle {
            video.value = video.value.copy(showSpeedDialog = false, showSubtitleOverlay = true,
                subtitleTracks = List(30) { TrackInfo(it, "字幕 $it", "zh") },
                selectedAddonSubtitle = sub, addonSubtitles = listOf(sub))
        }
        compose.onNodeWithText("自动对齐").assertIsDisplayed().performTouchInput { click() }
        verify { player.onEvent(PlayerEvent.OnAlignCurrentSubtitle(sub.url)) }
        compose.runOnIdle { video.value = video.value.copy(subtitleTimingPendingUrl = sub.url) }
        compose.onNodeWithText("取消对齐").assertIsDisplayed().performTouchInput { click() }
        verify { player.onEvent(PlayerEvent.OnCancelSubtitleAlignment) }
        compose.runOnIdle { video.value = video.value.copy(subtitleTimingPendingUrl = null, originalSubtitleTimingUrl = sub.url) }
        compose.onNodeWithText("按台词校准").assertIsDisplayed().performTouchInput { click() }
        verify { player.onEvent(PlayerEvent.OnShowSubtitleTimingDialog) }
        compose.onNodeWithText("在线搜索").assertIsDisplayed().performTouchInput { click() }
        verify { player.onEvent(PlayerEvent.OnSearchOnlineSubtitles) }
        compose.onNodeWithText("关闭字幕").performTouchInput { click() }
        verify { player.onEvent(PlayerEvent.OnDisableSubtitles) }
    }

    @Test
    @Config(qualifiers = "w740dp-h360dp-land")
    fun subtitleAdjustmentMovesInBothDirectionsAndCloses() {
        val events = mutableListOf<PlayerEvent>()
        compose.setContent { PhoneSubtitleDelay(PlayerUiState()) { events.add(it) } }
        compose.onNodeWithText("提前 0.05 秒").performTouchInput { click() }
        compose.onNodeWithText("延后 0.05 秒").performTouchInput { click() }
        compose.onNodeWithText("完成").performTouchInput { click() }
        assertEquals(listOf(PlayerEvent.OnAdjustSubtitleDelay(-50), PlayerEvent.OnAdjustSubtitleDelay(50),
            PlayerEvent.OnHideSubtitleDelayOverlay), events)
    }

    @Test
    @Config(qualifiers = "w800dp-h360dp-land")
    fun landscapePanelsSelectActualAudioEpisodeAndStreamItems() {
        val player = mockk<PlayerViewModel>(relaxed = true)
        val audio = TrackInfo(4, "粤语", "zh")
        val episode = Video("s1e2", "归来", null, null, season = 1, episode = 2, overview = null)
        val source = Stream("1080p", "测试片源", null, null, null, null, null, null, null, "测试源", null)
        val state = MutableStateFlow(PlayerUiState(showAudioOverlay = true, audioTracks = listOf(audio)))
        every { player.controller._uiState } returns state
        every { player.controller.sourceFilterFullList } returns listOf(source)
        compose.setContent { PhonePlayerPanels(state.collectAsState().value, player, {}) {} }
        compose.onNodeWithText("粤语").performTouchInput { click() }
        verify { player.onEvent(PlayerEvent.OnSelectAudioTrack(4)) }
        compose.runOnIdle { state.value = PlayerUiState(showEpisodesPanel = true, episodes = listOf(episode)) }
        compose.onNodeWithText("第 2 集 · 归来").performTouchInput { click() }
        verify { player.onEvent(PlayerEvent.OnEpisodeSelected(episode)) }
        compose.runOnIdle { state.value = PlayerUiState(showSourcesPanel = true, sourceFilteredStreams = listOf(source)) }
        compose.onNodeWithText("测试片源").performScrollTo().performTouchInput { click() }
        verify { player.onEvent(PlayerEvent.OnSourceStreamSelected(source)) }
    }

    @Test fun dolbyVisionTrackUpdatesKeepTheActiveSubtitlePipelineAndDecoder() {
        val controller = mockk<PlayerRuntimeController>(relaxed = true)
        every { controller._uiState } returns MutableStateFlow(PlayerUiState(isHdrVideo = true,
            libassRenderMode = LibassRenderMode.OVERLAY))
        every { controller.hdrSubtitleOverlayForCurrentStream } returns true
        every { controller.requestedUseLibassByUser } returns true
        every { controller.activePlayerUsesLibass } returns true
        every { controller.scope } returns kotlinx.coroutines.CoroutineScope(kotlinx.coroutines.Job().apply { cancel() })
        every { controller.isExperimentalDv7ToDv81ActiveForCurrentPlayback } returns true
        every { controller.activeAssVideoEffect } returns null
        every { controller._exoPlayer } returns mockk(relaxed = true)
        val format = Format.Builder().setSampleMimeType("video/dolby-vision").setCodecs("dvhe.07.06").build()
        val group = Tracks.Group(androidx.media3.common.TrackGroup(format), false,
            intArrayOf(C.FORMAT_HANDLED), booleanArrayOf(true))
        repeat(2) { controller.maybeAdjustLibassPipelineForTracks(Tracks(listOf(group))) }
        verify(exactly = 0) { controller.libassPipelineSwitchInFlight = true }
    }

    @Test fun savedTracksSurviveIndependentChangesAndProfileSwitches() = kotlinx.coroutines.runBlocking {
        val factory = com.nuvio.tv.data.local.ProfileDataStoreFactory(compose.activity)
        val profiles = mockk<com.nuvio.tv.core.profile.ProfileManager>()
        val active = MutableStateFlow(2)
        every { profiles.activeProfileId } returns active
        fun store() = com.nuvio.tv.data.local.TrackPreferenceDataStore(factory, profiles)
        val film = "test-film"
        val preference = com.nuvio.tv.data.local.PersistedTrackPreference(
            "INTERNAL", "zh", "简体中文", "s2", false, null, null, null, null, null, null)
        try {
            store().saveAudio(film, "ja", "日语", "a1")
            store().saveSubtitle(film, preference)
            store().saveSubtitleDelayMs(film, 100)
            store().saveAudio(film, "en", "英语", "a2")
            assertEquals("s2", store().load(film)?.subtitleTrackId)
            store().saveSubtitle(film, preference.copy(subtitleType = "DISABLED", subtitleTrackId = null,
                subtitleName = null, subtitleLanguage = null))
            assertEquals("a2", store().load(film)?.audioTrackId)
            assertEquals("DISABLED", store().load(film)?.subtitleType)
            store().saveSubtitle(film, preference.copy(subtitleType = "ADDON", addonSubtitleId = "zh-1",
                addonSubtitleUrl = "https://example.org/zh.srt", addonSubtitleAddonName = "字幕源"))
            val restored = requireNotNull(store().load(film)?.toTrackPreference())
            val online = restored.subtitle as PlayerRuntimeController.RememberedSubtitleSelection.Addon
            assertEquals("zh-1", online.id)
            assertEquals("a2", restored.audio?.trackId)
            assertEquals(100, store().loadSubtitleDelayMs(film))
            assertEquals(null, store().load("another-film"))
            active.value = 3
            assertEquals(null, store().load(film))
        } finally {
            factory.clearProfile(2)
            factory.clearProfile(3)
        }
    }

    @Test fun decoderHdrSignalSelectsTheSubtitleOverlayWithoutChangingSdrPreference() {
        val controller = mockk<PlayerRuntimeController>(relaxed = true)
        val state = MutableStateFlow(PlayerUiState(libassRenderMode = LibassRenderMode.VIDEO_EFFECT))
        every { controller._uiState } returns state
        every { controller._exoPlayer } returns mockk { every { currentTracks } returns Tracks.EMPTY }
        every { controller.hdrSubtitleOverlayForCurrentStream } returns false
        every { controller.activeAssVideoEffect } returns null
        val format = Format.Builder().setSampleMimeType("video/hevc")
        controller.onVideoInputFormatForHdr(format.setColorInfo(ColorInfo.SDR_BT709_LIMITED).build())
        assertEquals(LibassRenderMode.VIDEO_EFFECT, state.value.libassRenderMode)
        for (transfer in listOf(C.COLOR_TRANSFER_ST2084, C.COLOR_TRANSFER_HLG)) {
            state.value = state.value.copy(isHdrVideo = false, libassRenderMode = LibassRenderMode.VIDEO_EFFECT)
            controller.onVideoInputFormatForHdr(format.setColorInfo(ColorInfo.Builder().setColorTransfer(transfer).build()).build())
            assertEquals(true, state.value.isHdrVideo)
            assertEquals(LibassRenderMode.OVERLAY, state.value.libassRenderMode)
        }
    }

    @Test fun draggingAPlaybackPreferenceCommitsItsConfiguredStep() {
        val value = mutableStateOf(10)
        compose.setContent {
            com.nuvio.tv.ui.theme.NuvioTheme {
                com.nuvio.tv.ui.screens.settings.SliderSettingsItem("字幕字号", value.value, "${value.value}%", 10, 100, 10, { value.value = it })
            }
        }
        compose.onNodeWithContentDescription("字幕字号").performTouchInput { swipeDown() }
        compose.runOnIdle { assertEquals(10, value.value) }
        compose.onNodeWithContentDescription("字幕字号").performTouchInput { swipeRight() }
        compose.runOnIdle { assertEquals(100, value.value) }
    }

    @Test fun settingsForExternalPlaybackKeepMagnetControlsAndHideInternalPlayerOptions() {
        val mode = mutableStateOf(PlayerPreference.INTERNAL)
        compose.setContent {
            PlaybackSettingsSections(PlayerSettings(playerPreference = mode.value), P2pSettingsUi(),
                transparentLetterbox = false, onUpdate = {}, onOpenDialog = {},
                onMemorySettingChanged = {}, onClearTorrentCache = {})
        }
        val next = PlaybackSettingsTestTags.section(PlaybackSection.UP_NEXT)
        compose.onNodeWithTag(next).assertExists()
        compose.runOnIdle { mode.value = PlayerPreference.EXTERNAL }
        compose.onNodeWithTag(next).assertDoesNotExist()
        compose.onNodeWithText(compose.activity.getString(PlaybackSection.P2P.title)).performScrollTo().performClick()
        compose.onNodeWithText(compose.activity.getString(com.nuvio.tv.R.string.p2p_consent_enable)).assertExists()
    }

    @Test fun defaultDriveRestrictionPersistsAndAutomaticClearsIt() {
        val context = compose.activity
        CloudDrivePreferences.save(context, CloudDriveSelection())
        compose.setContent { Column { CloudDriveSettingsRows() } }
        fun choose(label: String) {
            compose.onNodeWithText("默认网盘").performClick()
            compose.onNode(isSelectable() and hasText(label)).performClick()
        }
        try {
            compose.onNodeWithText("只显示默认网盘").assertIsNotEnabled()
            choose("夸克网盘")
            compose.onNodeWithText("只显示默认网盘").performClick().assertIsOn()
            compose.runOnIdle {
                CloudDrivePreferences.initialize(context)
                assertEquals(CloudDriveSelection(CloudDrive.QUARK, true), CloudDrivePreferences.selection.value)
            }
            choose("自动")
            compose.onNodeWithText("只显示默认网盘").assertIsNotEnabled()
            compose.runOnIdle {
                CloudDrivePreferences.initialize(context)
                assertEquals(CloudDriveSelection(), CloudDrivePreferences.selection.value)
            }
        } finally {
            CloudDrivePreferences.save(context, CloudDriveSelection())
        }
    }

    @Test fun settingsTouchesReachPlayerPickerAndCloudAccount() {
        val mode = mutableStateOf(PlayerPreference.INTERNAL)
        var opened: String? = null
        compose.setContent {
            PhoneSettingsDirectory(emptyList(), mode.value, setOf("aliyun"), rememberLazyListState(),
                chooseMode = { mode.value = it }, connect = { opened = it }, select = {})
        }
        compose.onNodeWithText("默认播放器").performTouchInput { click() }
        compose.onNodeWithText("外部播放器").performTouchInput { click() }
        compose.runOnIdle { assertEquals(PlayerPreference.EXTERNAL, mode.value) }
        compose.onNodeWithText("阿里云盘").performTouchInput { click() }
        compose.runOnIdle { assertEquals("aliyun", opened) }
    }

    @Test fun specialsKeepLanguageFilenameSizeAndEpisodeAcrossPlayerEntryPoints() {
        val json = org.json.JSONObject("""{"id":"tt12345","name":"归来","original_language":"ja",
            "videos":[{"episode":1},{"season":0,"episode":2,"title":"幕后"},{"season":-1,"episode":3}]}""")
        val title = with(MediaCatalog) { requireNotNull(json.asTitle(Kind.SERIES, true, "")) }
        val target = title.target(title.episodes.single())
        assertEquals("归来 · 特别篇第 2 集", target.label)
        assertEquals(target, PlayTarget.from(target.json()))
        val candidate = CloudCandidate("", "quark", "归来 + S00E02.mkv", "4K", "HEVC", 5_000_000_000L, false, "a", false)
        val intent = PlaybackActivity.cloudIntent(compose.activity, target, "http://127.0.0.1:1234/video/test", candidate, 2)
        val extras = requireNotNull(intent.extras)
        val args = PlayerNavigationArgs.from(androidx.lifecycle.SavedStateHandle(extras.keySet().associateWith { extras.getString(it) }))
        assertEquals(candidate.fileName, args.filename)
        assertEquals(candidate.bytes, args.videoSize)
        assertEquals("ja", args.contentLanguage)
        assertEquals(0, args.initialSeason)
        assertEquals(2, args.initialEpisode)
        assertEquals("tt12345:0:2", args.videoId)
        val route = android.net.Uri.parse(target.streamRoute(manualSelection = false, startFromBeginning = true))
        assertEquals("true", route.getQueryParameter("startFromBeginning"))
        assertEquals("ja", route.getQueryParameter("contentLanguage"))
        assertEquals("0", route.getQueryParameter("season"))
    }

    @Test fun manualSelectionOverridesEveryAutomaticSourcePolicy() = kotlinx.coroutines.runBlocking {
        val base = PlayerSettings(streamReuseLastLinkEnabled = false, streamAutoPlayReuseBingeGroup = false)
        assertEquals(false, base.useAutoSelection(false) { error("group lookup disabled") })
        for (settings in listOf(
            base.copy(streamReuseLastLinkEnabled = true),
            base.copy(streamAutoPlayMode = StreamAutoPlayMode.FIRST_STREAM),
            base.copy(streamAutoPlayMode = StreamAutoPlayMode.REGEX_MATCH),
            base.copy(streamAutoPlayReuseBingeGroup = true, streamAutoPlayPreferBingeGroupForNextEpisode = true)
        )) {
            assertEquals(true, settings.useAutoSelection(false) { true })
            assertEquals(false, settings.useAutoSelection(true) { error("manual must never reuse a group") })
        }
    }

    @Test fun localFilesMatchOnlyReadableDownloadsForTheSelectedEpisode() {
        val files = CloudDownloadFiles(compose.activity)
        val key = CloudLocalSources.mediaKey("series", "tt12345:0:2", 0, 2)
        val request = CloudDownloadRequest(name = "SP02.mkv", provider = "quark", mediaKey = key)
        val task = CloudDownloadTask(request, null, "", CloudDownloadStatus.DONE)
        val file = files.completed(task)
        file.parentFile!!.mkdirs()
        try {
            file.writeBytes(byteArrayOf(1, 2, 3))
            fun matches(season: Int) = CloudLocalSources.streams(files, listOf(task, task.copy(status = CloudDownloadStatus.QUEUED)),
                CloudLocalSources.mediaKey("series", "tt12345", season, 2), emptyList())
            assertEquals(3L, matches(0).single().behaviorHints?.videoSize)
            assertEquals(emptyList<Stream>(), matches(1))
            file.delete()
            assertEquals(emptyList<Stream>(), matches(0))
        } finally {
            file.delete()
        }
    }

    @Test fun cuePickerLocatesTheNearestLineAfterManualDelayAndAllowsRecapture() {
        val rows = List(250) { SubtitleSyncCue(it * 4000L, it * 4000L + 1000, "台词 $it") }
        val state = PlayerUiState(subtitleAutoSyncCues = rows, subtitleDelayMs = 8000, subtitleAutoSyncCapturedVideoMs = 608000L)
        val events = mutableListOf<PlayerEvent>()
        compose.setContent { PhoneCuePicker(state, 0L) { events.add(it) } }
        compose.onNodeWithText("台词 150").assertIsDisplayed().performClick()
        compose.onNodeWithText("重新记时").assertIsDisplayed().performClick()
        compose.onNodeWithText("全部台词").performClick()
        compose.onNodeWithText("附近台词").assertIsDisplayed()
        assertEquals(listOf(PlayerEvent.OnApplySubtitleAutoSyncCue(600000), PlayerEvent.OnCaptureSubtitleAutoSyncTime), events)
    }

    @Test fun textColorPreservesOpacityAndOpacityKeepsTheColor() {
        val player = mockk<PlayerViewModel>(relaxed = true)
        val state = PlayerUiState(showSubtitleStylePanel = true)
        compose.setContent {
            PhonePlayerPanels(state.copy(subtitleStyle = state.subtitleStyle.copy(textColor = 0x80FFFFFF.toInt())), player, {}) {}
        }
        compose.onNodeWithContentDescription("减少文字透明度").performClick()
        verify { player.onEvent(PlayerEvent.OnSetSubtitleTextColor(0x66FFFFFF)) }
        compose.onNodeWithContentDescription("文字颜色 · 红色").performClick()
        verify { player.onEvent(match { it is PlayerEvent.OnSetSubtitleTextColor && it.color ushr 24 == 128 &&
            it.color != 0x80FFFFFF.toInt() }) }
    }

    @Test fun pausedTransportAllowsDetailsOnlyWhenEnabledAndPanelsAreClosed() {
        val controller = mockk<PlayerRuntimeController>(relaxed = true)
        val paused = PlayerUiState(isPlaying = false, showControls = true, pauseOverlayEnabled = true)
        val state = MutableStateFlow(paused)
        every { controller._uiState } returns state
        every { controller.scope } returns kotlinx.coroutines.CoroutineScope(kotlinx.coroutines.Dispatchers.Unconfined)
        every { controller.userPausedManually } returns true
        every { controller.hasRenderedFirstFrame } returns true
        every { controller.pauseOverlayDelayMs } returns 0
        every { controller.pauseOverlayJob } returns null
        state.value = paused.copy(pauseOverlayEnabled = false)
        controller.schedulePauseOverlay()
        assertEquals(false, state.value.showPauseOverlay)
        state.value = paused.copy(showSubtitleOverlay = true)
        controller.schedulePauseOverlay()
        assertEquals(false, state.value.showPauseOverlay)
        state.value = paused
        controller.schedulePauseOverlay()
        assertEquals(true, state.value.showPauseOverlay)
    }

    @Test fun pauseDetailsRespectVisibilityAndLeavePlayAvailable() {
        val player = mockk<PlayerViewModel>(relaxed = true)
        every { player.playbackTimeline } returns MutableStateFlow(PlaybackTimelineState(currentPosition = 61000))
        val state = mutableStateOf(PlayerUiState(isPlaying = false, description = "片段介绍", releaseYear = "2026",
            currentSeason = 0, currentEpisode = 2, castMembers = listOf(com.nuvio.tv.domain.model.MetaCastMember("演员甲"))))
        compose.setContent { PhonePlayerControls(state.value, player, {}, emptyList(), {}, null) }
        compose.onNodeWithText("片段介绍").assertDoesNotExist()
        compose.runOnIdle { state.value = state.value.copy(showPauseOverlay = true) }
        compose.onNodeWithText("片段介绍").assertIsDisplayed()
        compose.onNodeWithText("主演 · 演员甲").assertIsDisplayed()
        compose.onNodeWithContentDescription("播放").performClick()
        verify { player.onEvent(PlayerEvent.OnPlayPause) }
    }

    @Test fun recentSearchesSupportReuseRemovalAndClear() {
        val actions = mutableListOf<String>()
        compose.setContent {
            CompositionLocalProvider(LocalPhoneNav provides rememberNavController()) {
                SearchScreen("", { actions.add(it) }, mutableMapOf(), {}, listOf("归来", "长夜"),
                    { actions.add("保存$it") }, { actions.add("删除$it") }, { actions.add("清空") })
            }
        }
        compose.onNodeWithText("归来").performClick()
        compose.onNodeWithContentDescription("删除 长夜").performClick()
        compose.onNodeWithText("清除历史").performClick()
        assertEquals(listOf("归来", "保存归来", "删除长夜", "清空"), actions)
    }

    @Test fun nextUpPlaysTheNewSeasonButDismissesThePreviousEpisodeSeed() {
        val info = com.nuvio.tv.ui.screens.home.NextUpInfo(
            contentId = "tt12345", contentType = "series", name = "归来", poster = null, backdrop = null,
            logo = null, videoId = "tt12345:2:1", season = 2, episode = 1, episodeTitle = "新一季",
            thumbnail = null, lastWatched = 1L, sortTimestamp = 1L, seedSeason = 1, seedEpisode = 8, contentLanguage = "ja")
        val row = com.nuvio.tv.ui.screens.home.ContinueWatchingItem.NextUp(info).phoneProgress()
        assertEquals("tt12345:2:1", row.target.videoId)
        assertEquals("ja", row.target.contentLanguage)
        assertEquals(com.nuvio.tv.ui.screens.home.HomeEvent.OnRemoveContinueWatching("tt12345", 1, 8, true), row.removalEvent())
    }

    @Test fun extensionProgressKeepsTheProvidersEpisodeIdAndManagementActions() {
        val original = PlayTarget(TitleRef.fromLibrary("anime", "provider:12"), "归来", null, null, 2, 4, "", videoId = "custom:episode")
        val row = com.nuvio.tv.ui.screens.home.ContinueWatchingItem.InProgress(original.watchProgress(2000, 5000)).phoneProgress()
        assertEquals(original, row.target)
        assertEquals(false, row.target.ref.inCatalog)
        var selected = ""
        compose.setContent { ProgressActions(row, {}, {}, {}, { selected = "manual" }, {}, {}) }
        compose.onNodeWithText("从头播放").assertIsDisplayed()
        compose.onNodeWithText("标记已看").assertIsDisplayed()
        compose.onNodeWithText("从继续观看移除").assertIsDisplayed()
        compose.onNodeWithText("手动选源").performClick()
        assertEquals("manual", selected)
    }

    @Test fun incompleteSearchDoesNotClaimThereAreNoResults() {
        val results = mapOf<Kind, Result<List<Title>>>(
            Kind.MOVIE to Result.success(emptyList()),
            Kind.SERIES to Result.failure(IllegalStateException("offline"))
        ).toMutableMap()
        compose.setContent {
            CompositionLocalProvider(LocalPhoneNav provides rememberNavController()) {
                SearchScreen("归来", {}, results, {}, emptyList(), {}, {}, {})
            }
        }
        compose.onNodeWithText("剧集搜索失败").assertIsDisplayed()
        compose.onNodeWithText("没有找到相关影片").assertDoesNotExist()
        compose.onNodeWithText("重试").assertIsDisplayed()
    }

    @Test fun libraryResumeUsesTheRecordedEpisode() {
        val target = PlayTarget(TitleRef(Kind.SERIES, "tt12345"), "归来", null, null, 2, 4, "")
        var resumed: PlayTarget? = null
        compose.setContent {
            CompositionLocalProvider(LocalPhoneNav provides rememberNavController()) {
                LibraryScreen(emptyList(), listOf(com.nuvio.tv.ui.screens.home.ContinueWatchingItem.InProgress(target.watchProgress(20_000, 50_000)).phoneProgress()),
                    loaded = true, onTitle = { error("Unexpected details route") }, onResume = { resumed = it }, onManage = {})
            }
        }
        compose.onNodeWithText("继续观看").performClick()
        compose.onNodeWithText(target.label).performClick()
        compose.runOnIdle { assertEquals(target, resumed) }
    }

    @Test fun touchingDownloadOpensTheDownloadDestination() {
        // Android grants the merged manifest's app-signature permission on install.
        val app = org.robolectric.RuntimeEnvironment.getApplication()
        org.robolectric.Shadows.shadowOf(app).grantPermissions("${app.packageName}.DYNAMIC_RECEIVER_NOT_EXPORTED_PERMISSION")
        compose.setContent {
            val nav = rememberNavController()
            NavHost(nav, Screen.Home.route) {
                composable(Screen.Home.route) {
                    CompositionLocalProvider(LocalPhoneNav provides nav) {
                        LibraryScreen(emptyList(), emptyList(), loaded = true, onTitle = {}, onResume = {}, onManage = {})
                    }
                }
                composable(Screen.Downloads.route) {
                    com.nuvio.tv.ui.theme.NuvioTheme {
                        com.nuvio.tv.cloud.CloudDownloadsScreen(null, {}, { nav.popBackStack() }, {})
                    }
                }
            }
        }
        compose.onNodeWithText("下载").performClick()
        compose.onNodeWithText("切换存储位置").assertIsDisplayed()
    }
}
