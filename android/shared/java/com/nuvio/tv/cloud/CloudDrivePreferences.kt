package com.nuvio.tv.cloud

import android.content.Context
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow

internal enum class CloudDrive(val key: String?, val label: String) {
    AUTO(null, "自动"),
    ALIYUN("aliyun", "阿里云盘"),
    QUARK("quark", "夸克网盘")
}

internal data class CloudDriveSelection(
    val preferred: CloudDrive = CloudDrive.AUTO,
    val onlyDefault: Boolean = false,
    private val temporarilyExpanded: Boolean = false
) {
    val onlyKey: String? get() = preferred.key.takeIf { onlyDefault && !temporarilyExpanded }

    fun forSearch(showOthers: Boolean) =
        if (onlyDefault && showOthers != temporarilyExpanded) copy(temporarilyExpanded = showOthers) else this

    fun <T> prioritize(items: List<T>, provider: (T) -> String?): List<T> {
        val key = preferred.key ?: return items
        return items.sortedByDescending { provider(it) == key }
    }
}

internal object CloudDrivePreferences {
    private val current = MutableStateFlow(CloudDriveSelection())
    val selection = current.asStateFlow()

    private fun store(context: Context) =
        context.getSharedPreferences("cloud_drive_selection", Context.MODE_PRIVATE)

    fun initialize(context: Context) {
        val settings = store(context)
        val key = settings.getString("preferred", null)
        val drive = CloudDrive.entries.firstOrNull { it.key == key } ?: CloudDrive.AUTO
        current.value = CloudDriveSelection(drive, drive != CloudDrive.AUTO && settings.getBoolean("only", false))
    }

    fun save(context: Context, selection: CloudDriveSelection) {
        val value = if (selection.preferred == CloudDrive.AUTO) CloudDriveSelection() else selection.forSearch(false)
        store(context).edit()
            .putString("preferred", value.preferred.key)
            .putBoolean("only", value.onlyDefault)
            .apply()
        current.value = value
    }
}
