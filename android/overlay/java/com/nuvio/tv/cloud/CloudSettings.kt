package com.nuvio.tv.cloud

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.tv.material3.Icon
import androidx.tv.material3.LocalContentColor
import androidx.compose.material.icons.automirrored.filled.KeyboardArrowRight
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.tv.material3.Border
import androidx.tv.material3.Card
import androidx.tv.material3.CardDefaults
import androidx.tv.material3.ExperimentalTvMaterial3Api
import androidx.tv.material3.MaterialTheme
import androidx.tv.material3.Text
import com.nuvio.tv.ui.screens.settings.SettingsActionRow
import com.nuvio.tv.ui.screens.settings.SettingsPickerOption
import com.nuvio.tv.ui.screens.settings.SettingsSingleChoiceDialog
import com.nuvio.tv.ui.screens.settings.SettingsToggleRow
import com.nuvio.tv.ui.theme.NuvioTheme

@OptIn(ExperimentalTvMaterial3Api::class)
@Composable
internal fun CloudSettings(initialFocus: FocusRequester?) {
    val context = LocalContext.current
    val lifecycle = LocalLifecycleOwner.current.lifecycle
    var refresh by remember { mutableIntStateOf(0) }
    DisposableEffect(lifecycle) {
        val observer = LifecycleEventObserver { _, event ->
            if (event == Lifecycle.Event.ON_RESUME) refresh++
        }
        lifecycle.addObserver(observer)
        onDispose { lifecycle.removeObserver(observer) }
    }

    val providers = listOf(
        Triple("aliyun", "阿里云盘", "先扫码登录，再授权原画播放"),
        Triple("quark", "夸克网盘", "扫码后可转存并播放原画")
    )

    Column(
        modifier = Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(NuvioTheme.spacing.settings.outer),
        verticalArrangement = Arrangement.spacedBy(18.dp)
    ) {
        Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text("片源与网盘", style = MaterialTheme.typography.headlineLarge, color = NuvioTheme.colors.TextPrimary)
            Text(
                "连接或管理账号，并设置选源时优先使用的网盘。",
                style = MaterialTheme.typography.bodyMedium,
                color = NuvioTheme.extendedColors.textSecondary
            )
        }

        Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
            providers.forEachIndexed { index, (id, title, summary) ->
                val connected = remember(id, refresh) { CloudEngine.isConnectedLocally(id) }
                val shape = RoundedCornerShape(16.dp)
                Card(
                    onClick = { CloudLoginActivity.open(context, id) },
                    modifier = Modifier
                        .fillMaxWidth()
                        .then(if (index == 0 && initialFocus != null) Modifier.focusRequester(initialFocus) else Modifier),
                    shape = CardDefaults.shape(shape = shape),
                    colors = CardDefaults.colors(
                        containerColor = NuvioTheme.colors.BackgroundElevated,
                        contentColor = NuvioTheme.colors.TextPrimary,
                        focusedContainerColor = Color.White, focusedContentColor = Color.Black
                    ),
                    scale = CardDefaults.scale(focusedScale = 1.01f),
                    border = CardDefaults.border(
                        border = Border(BorderStroke(1.dp, Color(0x1FFFFFFF)), shape = shape),
                        focusedBorder = Border(BorderStroke(2.dp, NuvioTheme.colors.FocusRing), shape = shape)
                    )
                ) {
                    val ink = LocalContentColor.current
                    Row(
                        modifier = Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 16.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.SpaceBetween
                    ) {
                        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                            Text(title, color = ink, style = MaterialTheme.typography.titleLarge)
                            Text(if (connected) "管理已授权的账号或断开连接" else summary, color = ink.copy(alpha = .75f), style = MaterialTheme.typography.bodySmall)
                        }
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            Spacer(Modifier.size(7.dp).background(
                                if (connected) Color(0xFF57CA8B) else ink.copy(alpha = .55f), CircleShape))
                            Text(if (connected) "已连接" else "连接网盘", style = MaterialTheme.typography.labelMedium,
                                color = ink.copy(alpha = .75f))
                            Icon(
                                imageVector = Icons.AutoMirrored.Filled.KeyboardArrowRight,
                                contentDescription = null, modifier = Modifier.size(20.dp), tint = ink.copy(alpha = .75f)
                            )
                        }
                    }
                }
            }
            CloudDriveSettingsRows()
        }
    }
    LaunchedEffect(initialFocus) { initialFocus?.requestFocus() }
}

@Composable
internal fun CloudDriveSettingsRows() {
    val context = LocalContext.current
    val selection by CloudDrivePreferences.selection.collectAsStateWithLifecycle()
    var picking by remember { mutableStateOf(false) }
    SettingsActionRow(
        title = "默认网盘",
        subtitle = "指定后优先列出该网盘的片源，仍可手动选择其他网盘。",
        value = selection.preferred.label,
        onClick = { picking = true }
    )
    SettingsToggleRow(
        title = "只显示默认网盘",
        subtitle = if (selection.preferred == CloudDrive.AUTO) "请先指定默认网盘。"
            else "仅搜索该网盘，保留其他网盘的授权、历史和本机下载。",
        checked = selection.onlyDefault,
        enabled = selection.preferred != CloudDrive.AUTO,
        onToggle = { CloudDrivePreferences.save(context, selection.copy(onlyDefault = !selection.onlyDefault)) }
    )
    if (picking) SettingsSingleChoiceDialog(
        title = "默认网盘",
        options = CloudDrive.entries.map { SettingsPickerOption(it, it.label) },
        selectedValue = selection.preferred,
        onOptionSelected = {
            CloudDrivePreferences.save(context, selection.copy(preferred = it))
            picking = false
        },
        onDismiss = { picking = false }
    )
}
