package app.tvcloud.mobile

import com.nuvio.tv.data.local.PlayerPreference

import com.nuvio.tv.R

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.rememberCoroutineScope
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import com.nuvio.tv.cloud.externalVideoIntent
import org.json.JSONObject

internal val PlayerPreference.label: String get() = when (this) {
    PlayerPreference.INTERNAL -> "内置"
    PlayerPreference.EXTERNAL -> "外部"
    PlayerPreference.ASK_EVERY_TIME -> "每次询问"
}

internal fun missingExternalPlayer(context: Context) {
    Toast.makeText(context, "没有可用的外部播放器，可安装 VLC 或选择内置播放。", Toast.LENGTH_LONG).show()
}

@Composable
internal fun rememberExternalPlayback(
    allowPlayerUrl: (String) -> Boolean = { false }, onReturn: () -> Unit = {},
    onProgress: (Long) -> Unit = {}
): (PlayTarget, String, Long) -> Boolean {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val service = Intent(context, ExternalPlaybackService::class.java)
    var pending by rememberSaveable { mutableStateOf<String?>(null) }
    val launcher = rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) { result ->
        context.stopService(service)
        onReturn()
        val launch = pending?.let(::JSONObject)
        pending = null
        val data = result.data
        if (launch != null && data != null) scope.launch {
            val target = PlayTarget.from(launch)
            val profile = launch.getInt("profileId")
            val history = context.phoneServices.history()
            val saved = if (target.episode > 0) history.getEpisodeProgress(target.ref.id, target.season, target.episode, profile)
                else history.getProgress(target.ref.id, profile)
            val duration = data.positiveExtra("extra_duration", "duration") ?: saved.first()?.duration ?: 0L
            val position = data.positiveExtra("extra_position", "position")
            val ended = data.getStringExtra("end_by") == "playback_completion"
            if (ended || position != null) {
                val progress = target.watchProgress(position ?: duration, duration)
                val complete = ended || progress.isCompleted()
                attempt {
                    if (complete) history.markAsCompleted(progress, profile)
                    else history.saveProgress(progress, profile)
                }.onFailure { Toast.makeText(context, "未能保存播放进度", Toast.LENGTH_SHORT).show() }
                onProgress(if (complete) 0L else progress.position)
            }
        }
    }
    return launch@{ target, url, position ->
        if (pending != null || (!url.isCloudPlayback() && !allowPlayerUrl(url))) return@launch false
        pending = target.json().put("profileId", context.phoneServices.profiles().activeProfileId.value).toString()
        try {
            ContextCompat.startForegroundService(context, service)
            launcher.launch(externalVideoIntent(url).apply {
                putExtra(Intent.EXTRA_TITLE, target.label)
                putExtra("title", target.label)
                putExtra("return_result", true)
                if (position > 0) {
                    putExtra("position", position.coerceAtMost(Int.MAX_VALUE.toLong()).toInt())
                    putExtra("extra_position", position)
                }
            })
            true
        } catch (error: Exception) {
            pending = null
            context.stopService(service)
            if (error is ActivityNotFoundException) missingExternalPlayer(context)
            else Toast.makeText(context, "暂时无法打开外部播放器。", Toast.LENGTH_SHORT).show()
            false
        }
    }
}

private fun Intent.positiveExtra(vararg keys: String): Long? = keys.firstNotNullOfOrNull { key ->
    getLongExtra(key, -1L).takeIf { it > 0 } ?: getIntExtra(key, -1).toLong().takeIf { it > 0 }
}

class ExternalPlaybackService : Service() {
    private val handler = Handler(Looper.getMainLooper())
    private val stop = Runnable { stopSelf() }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val channel = "external_playback"
        if (Build.VERSION.SDK_INT >= 26) {
            getSystemService(NotificationManager::class.java).createNotificationChannel(
                NotificationChannel(channel, "外部播放", NotificationManager.IMPORTANCE_LOW)
            )
        }
        startForeground(1541, NotificationCompat.Builder(this, channel)
            .setSmallIcon(R.drawable.ic_tvcloud_notification)
            .setContentTitle(getString(R.string.app_name))
            .setContentText("正在为外部播放器提供视频")
            .setOngoing(true)
            .setSilent(true)
            .build())
        handler.removeCallbacks(stop)
        handler.postDelayed(stop, 8 * 60 * 60 * 1000L)
        return START_NOT_STICKY
    }

    override fun onDestroy() {
        handler.removeCallbacks(stop)
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null
}
