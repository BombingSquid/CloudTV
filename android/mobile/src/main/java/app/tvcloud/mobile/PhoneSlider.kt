package app.tvcloud.mobile

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.semantics.ProgressBarRangeInfo
import androidx.compose.ui.semantics.progressBarRangeInfo
import androidx.compose.ui.semantics.setProgress
import androidx.compose.ui.semantics.disabled
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.foundation.layout.height
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.unit.dp
import kotlin.math.abs
import kotlin.math.roundToInt

@Composable
internal fun PhoneSlider(label: String, fraction: Float, enabled: Boolean, modifier: Modifier,
    steps: Int = 0, buffered: Float = 0f, accent: Color = MainText, onStart: () -> Unit = {},
    onPreview: (Float) -> Unit, onCommit: (Float) -> Unit, onFinish: () -> Unit) {
    val start by rememberUpdatedState(onStart)
    val preview by rememberUpdatedState(onPreview)
    val commit by rememberUpdatedState(onCommit)
    val finish by rememberUpdatedState(onFinish)
    fun snap(value: Float): Float {
        val clamped = value.coerceIn(0f, 1f)
        return if (steps > 0) (clamped * (steps + 1)).roundToInt().toFloat() / (steps + 1) else clamped
    }
    val input = if (!enabled) Modifier else Modifier.pointerInput(steps) {
        awaitEachGesture {
            val down = awaitFirstDown()
            down.consume()
            val inset = 6.dp.toPx()
            fun position(x: Float) = snap((x - inset) / (size.width - 2 * inset).coerceAtLeast(1f))
            start()
            preview(position(down.position.x))
            var dragging = false
            try {
                while (true) {
                    val touch = awaitPointerEvent().changes.singleOrNull()?.takeIf { it.id == down.id } ?: break
                    if (touch.isConsumed) break
                    if (touch.pressed && !dragging) {
                        val distance = touch.position - down.position
                        if (abs(distance.y) > viewConfiguration.touchSlop && abs(distance.y) > abs(distance.x)) break
                        if (abs(distance.x) < viewConfiguration.touchSlop) continue
                        dragging = true
                    }
                    val value = position(touch.position.x)
                    touch.consume()
                    if (!touch.pressed) { commit(value); break }
                    preview(value)
                }
            } finally {
                finish()
            }
        }
    }
    Canvas(modifier.height(48.dp).semantics {
        contentDescription = label
        progressBarRangeInfo = ProgressBarRangeInfo(fraction, 0f..1f, steps)
        if (enabled) setProgress { commit(snap(it)); true } else disabled()
    }.then(input)) {
        val inset = 6.dp.toPx()
        val width = (size.width - 2 * inset).coerceAtLeast(0f)
        val from = Offset(inset, center.y)
        fun track(to: Float, color: Color) = drawLine(color, from, Offset(inset + width * to, center.y), 4.dp.toPx(), StrokeCap.Round)
        track(1f, Color.DarkGray)
        if (buffered > 0f) track(buffered, Muted)
        track(fraction, accent)
        if (enabled) drawCircle(accent, inset, Offset(inset + width * fraction, center.y))
    }
}
