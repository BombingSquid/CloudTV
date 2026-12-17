package com.nuvio.tv.cloud

import android.content.Context
import android.content.Intent
import android.net.Uri

internal fun externalVideoIntent(url: String): Intent =
    Intent(Intent.ACTION_VIEW).setDataAndType(Uri.parse(url), "video/*")

internal fun hasExternalVideoPlayer(context: Context): Boolean =
    externalVideoIntent("http://127.0.0.1:1/video.mp4").resolveActivity(context.packageManager) != null
