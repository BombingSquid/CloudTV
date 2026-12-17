package app.tvcloud.mobile

import android.media.AudioDeviceCallback
import android.media.AudioDeviceInfo
import android.media.AudioFormat
import android.media.AudioManager
import androidx.compose.ui.platform.LocalContext
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Remove
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import com.nuvio.tv.R
import com.nuvio.tv.ui.screens.settings.SettingsPickerOption
import com.nuvio.tv.ui.theme.NuvioTheme
import com.nuvio.tv.ui.util.rememberRawSvgPainter

@Composable
internal fun hasDigitalAudioOutput(): Boolean {
    val manager = LocalContext.current.getSystemService(AudioManager::class.java)
    val connected by produceState(false, manager) {
        fun refresh() {
            value = manager?.getDevices(AudioManager.GET_DEVICES_OUTPUTS).orEmpty().any { device ->
                device.type in setOf(AudioDeviceInfo.TYPE_LINE_DIGITAL, AudioDeviceInfo.TYPE_HDMI,
                    AudioDeviceInfo.TYPE_HDMI_ARC, AudioDeviceInfo.TYPE_HDMI_EARC) ||
                    device.encodings.any { it == AudioFormat.ENCODING_IEC61937 }
            }
        }
        val callback = object : AudioDeviceCallback() {
            override fun onAudioDevicesAdded(addedDevices: Array<out AudioDeviceInfo>) = refresh()
            override fun onAudioDevicesRemoved(removedDevices: Array<out AudioDeviceInfo>) = refresh()
        }
        manager?.registerAudioDeviceCallback(callback, null)
        refresh()
        awaitDispose { manager?.unregisterAudioDeviceCallback(callback) }
    }
    return connected
}

@Composable
internal fun PhonePreferenceRow(title: String, subtitle: String?, value: String?, enabled: Boolean, modifier: Modifier,
    checked: Boolean?, onClick: () -> Unit, onFocused: () -> Unit, trailing: ImageVector? = null,
    titleIcon: ImageVector? = null, titleTint: Color = ActionColor, leading: ImageVector? = null,
    rawIcon: Int? = null, artworkSize: Dp = 22.dp, valueColor: Color = ActionColor) {
    val colors = NuvioTheme.colors
    val action = if (checked == null) Modifier.clickable(enabled = enabled, role = Role.Button, onClick = onClick)
        else Modifier.toggleable(value = checked, enabled = enabled, role = Role.Switch) { onClick() }
    Row(modifier.fillMaxWidth().onFocusChanged { if (it.isFocused) onFocused() }
        .background(colors.BackgroundCard, RoundedCornerShape(12.dp)).then(action)
        .heightIn(min = 52.dp).alpha(if (enabled) 1f else .46f).padding(horizontal = 14.dp, vertical = 9.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        if (rawIcon != null) Image(rememberRawSvgPainter(rawIcon, artworkSize), null, Modifier.size(artworkSize))
        else if (leading != null) Icon(leading, null, tint = colors.Primary, modifier = Modifier.size(20.dp))
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(title, Modifier.weight(1f, fill = false), color = colors.TextPrimary, style = MaterialTheme.typography.titleSmall)
                if (titleIcon != null) Icon(titleIcon, null, Modifier.padding(start = 4.dp).size(16.dp), tint = titleTint)
            }
            if (!value.isNullOrBlank()) Text(value, color = valueColor, style = MaterialTheme.typography.labelLarge)
            if (!subtitle.isNullOrBlank()) Text(subtitle, color = colors.TextSecondary, style = MaterialTheme.typography.bodySmall)
        }
        if (checked != null) Switch(checked, onCheckedChange = null, enabled = enabled,
            colors = SwitchDefaults.colors(checkedTrackColor = colors.Primary, checkedThumbColor = colors.Background))
        else if (trailing != null) Icon(trailing, null, Modifier.size(18.dp), tint = colors.TextSecondary)
    }
}

@Composable
internal fun PhonePreferenceSlider(title: String, subtitle: String?, valueText: String, value: Float,
    range: ClosedFloatingPointRange<Float>, steps: Int, enabled: Boolean, modifier: Modifier,
    setValue: (Float) -> Unit, decrease: () -> Unit, increase: () -> Unit, onFocused: () -> Unit) {
    val colors = NuvioTheme.colors
    var drag by remember { mutableStateOf<Float?>(null) }
    Column(modifier.fillMaxWidth().onFocusChanged { if (it.hasFocus) onFocused() }
        .background(colors.BackgroundCard, RoundedCornerShape(12.dp)).padding(horizontal = 14.dp, vertical = 8.dp)) {
        Text(title, color = colors.TextPrimary, style = MaterialTheme.typography.titleSmall)
        Text(valueText, color = colors.Primary, style = MaterialTheme.typography.labelLarge)
        if (!subtitle.isNullOrBlank()) Text(subtitle, color = colors.TextSecondary, style = MaterialTheme.typography.bodySmall)
        Row(verticalAlignment = Alignment.CenterVertically) {
            IconButton(decrease, enabled = enabled && value > range.start) {
                Icon(Icons.Default.Remove, stringResource(R.string.cd_decrease), tint = colors.TextSecondary)
            }
            val span = range.endInclusive - range.start
            val fraction = if (span > 0f) ((drag ?: value) - range.start) / span else 0f
            PhoneSlider(title, fraction.coerceIn(0f, 1f), enabled && span > 0f, Modifier.weight(1f).semantics { stateDescription = valueText }, steps,
                accent = colors.Primary, onPreview = { drag = range.start + span * it },
                onCommit = { setValue(range.start + span * it) }, onFinish = { drag = null })
            IconButton(increase, enabled = enabled && value < range.endInclusive) {
                Icon(Icons.Default.Add, stringResource(R.string.cd_increase), tint = colors.TextSecondary)
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun <T> PhoneChoiceSheet(title: String, subtitle: String?, options: List<SettingsPickerOption<T>>,
    selected: List<T>, dismiss: () -> Unit, choose: (List<T>) -> Unit, multiple: Boolean, limit: Int? = null) {
    var draft by rememberSaveable(selected, options) {
        mutableStateOf(options.indices.filter { options[it].value in selected })
    }
    val list = rememberLazyListState(initialFirstVisibleItemIndex = draft.firstOrNull() ?: 0)
    ModalBottomSheet(onDismissRequest = dismiss, containerColor = SurfaceInk, contentColor = MainText,
        sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(Modifier.fillMaxWidth().padding(bottom = 8.dp)) {
            Text(title, Modifier.padding(horizontal = 20.dp), style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.Bold)
            if (!subtitle.isNullOrBlank()) Text(subtitle, Modifier.padding(horizontal = 20.dp, vertical = 4.dp),
                color = Muted, style = MaterialTheme.typography.bodySmall)
            LazyColumn(state = list, modifier = Modifier.fillMaxWidth().weight(1f, fill = false),
                contentPadding = PaddingValues(vertical = 8.dp)) {
                itemsIndexed(options) { index, option ->
                    val current = index in draft
                    val allowed = current || limit == null || draft.size < limit
                    val action = if (multiple) Modifier.toggleable(current, enabled = allowed, role = Role.Checkbox) {
                        draft = if (current) draft - index else draft + index
                    } else Modifier.selectable(current, role = Role.RadioButton) { choose(listOf(option.value)) }
                    Row(Modifier.fillMaxWidth().then(action).heightIn(min = 52.dp).padding(horizontal = 20.dp, vertical = 8.dp),
                        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                        Column(Modifier.weight(1f)) {
                            Text(option.title, color = if (allowed) MainText else Subtle, fontFamily = option.titleFontFamily)
                            option.description?.let { Text(it, color = Muted, style = MaterialTheme.typography.bodySmall) }
                            option.trailing?.let { Text(it, color = MainText, style = MaterialTheme.typography.labelMedium) }
                        }
                        if (multiple) Checkbox(current, onCheckedChange = null, enabled = allowed,
                            colors = CheckboxDefaults.colors(checkedColor = ActionColor, checkmarkColor = Ink, uncheckedColor = Muted))
                        else RadioButton(current, onClick = null,
                            colors = RadioButtonDefaults.colors(selectedColor = ActionColor, unselectedColor = Muted))
                    }
                }
            }
            if (multiple) Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp), horizontalArrangement = Arrangement.SpaceBetween) {
                TextButton({ draft = emptyList() }) { Text(stringResource(R.string.action_clear), color = Muted) }
                Button({ choose(options.filterIndexed { i, _ -> i in draft }.map { it.value }) },
                    colors = ButtonDefaults.buttonColors(containerColor = ActionColor, contentColor = Ink)) { Text(stringResource(R.string.action_save)) }
            }
        }
    }
}
