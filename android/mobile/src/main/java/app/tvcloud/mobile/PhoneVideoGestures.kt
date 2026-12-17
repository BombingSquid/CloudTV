package app.tvcloud.mobile

import android.media.AudioManager
import android.provider.Settings
import androidx.activity.compose.LocalActivity
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.awaitTouchSlopOrCancellation
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.unit.dp
import androidx.compose.ui.zIndex
import com.nuvio.tv.ui.screens.player.PlayerEvent
import com.nuvio.tv.ui.screens.player.PlayerViewModel
import kotlin.math.abs
import kotlin.math.roundToInt
import kotlin.math.roundToLong

private enum class VideoDrag { Seek, Volume, Brightness }

@Composable
internal fun PhoneVideoGestures(vm: PlayerViewModel, pausedOverlay: Boolean, seekable: Boolean) {
    val activity = LocalActivity.current ?: return
    val audio = remember(activity) { requireNotNull(activity.getSystemService(AudioManager::class.java)) }
    var feedback by remember { mutableStateOf<String?>(null) }
    val input = Modifier.pointerInput(vm, pausedOverlay, seekable) {
        detectTapGestures(
            onTap = { vm.onEvent(if (pausedOverlay) PlayerEvent.OnDismissPauseOverlay else PlayerEvent.OnToggleControls) },
            onDoubleTap = { point ->
                when {
                    point.x < size.width / 3 -> if (seekable) vm.onEvent(PlayerEvent.OnSeekBackward)
                    point.x > size.width * 2 / 3 -> if (seekable) vm.onEvent(PlayerEvent.OnSeekForward)
                    else -> vm.onEvent(PlayerEvent.OnPlayPause)
                }
            })
    }.pointerInput(activity, vm, seekable) {
        awaitEachGesture {
            val down = awaitFirstDown(requireUnconsumed = false)
            val start = awaitTouchSlopOrCancellation(down.id) { change, _ -> change.consume() }
                ?: return@awaitEachGesture
            val delta = start.position - down.position
            val mode = when {
                abs(delta.x) >= abs(delta.y) -> VideoDrag.Seek
                down.position.x < size.width / 2f -> VideoDrag.Volume
                else -> VideoDrag.Brightness
            }
            val timeline = vm.playbackTimeline.value
            if (mode == VideoDrag.Seek && (!seekable || timeline.isLive || timeline.duration <= 0)) return@awaitEachGesture
            val window = activity.window
            val stream = AudioManager.STREAM_MUSIC
            val maxVolume = if (mode == VideoDrag.Volume) audio.getStreamMaxVolume(stream) else 0
            val volume = if (mode == VideoDrag.Volume) audio.getStreamVolume(stream) else 0
            val brightness = if (mode == VideoDrag.Brightness) {
                window.attributes.screenBrightness.takeIf { it >= 0f } ?: (Settings.System.getInt(
                    activity.contentResolver, Settings.System.SCREEN_BRIGHTNESS, 128) / 255f).coerceIn(0f, 1f)
            } else 0f

            var touch = start
            try {
                while (true) {
                    val offset = touch.position - down.position
                    val rise = -offset.y / size.height
                    when (mode) {
                        VideoDrag.Seek -> {
                            val span = minOf(timeline.duration, 120_000L)
                            val target = (timeline.currentPosition + (span * (offset.x / size.width)).roundToLong())
                                .coerceIn(0, timeline.duration)
                            feedback = "进度  ${phoneTime(target)} / ${phoneTime(timeline.duration)}"
                            if (!touch.pressed) vm.onEvent(PlayerEvent.OnSeekTo(target))
                        }
                        VideoDrag.Volume -> {
                            val level = (volume + rise * maxVolume).roundToInt().coerceIn(0, maxVolume)
                            if (!audio.isVolumeFixed && audio.getStreamVolume(stream) != level) {
                                audio.setStreamVolume(stream, level, 0)
                            }
                            feedback = "音量  ${audio.getStreamVolume(stream)} / $maxVolume"
                        }
                        VideoDrag.Brightness -> {
                            val level = (brightness + rise).coerceIn(.01f, 1f)
                            window.attributes = window.attributes.apply { screenBrightness = level }
                            feedback = "亮度  ${(level * 100).roundToInt()}%"
                        }
                    }
                    touch.consume()
                    if (!touch.pressed) break
                    val event = awaitPointerEvent()
                    touch = event.changes.singleOrNull { it.id == down.id && !it.isConsumed }
                        ?.takeIf { event.changes.size == 1 } ?: break
                }
            } finally {
                feedback = null
            }
        }
    }
    Box(Modifier.fillMaxSize().zIndex(.5f).then(input), contentAlignment = Alignment.Center) {
        feedback?.let {
            Text(it, Modifier.offset(y = (-56).dp).background(Color.Black.copy(alpha = .76f), RoundedCornerShape(8.dp))
                .padding(horizontal = 14.dp, vertical = 8.dp), color = Color.White)
        }
    }
}
