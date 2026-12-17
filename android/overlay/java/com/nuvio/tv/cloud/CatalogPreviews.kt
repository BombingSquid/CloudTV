package com.nuvio.tv.cloud

import com.nuvio.tv.data.mapper.TVCLOUD_CINEMETA_URL
import com.nuvio.tv.data.mapper.TVCLOUD_METADATA_URL
import com.nuvio.tv.domain.model.MetaPreview

internal object CatalogPreviews {
    private val previews = object : LinkedHashMap<Triple<String, String, String>, MetaPreview>(128, 0.75f, true) {
        override fun removeEldestEntry(eldest: MutableMap.MutableEntry<Triple<String, String, String>, MetaPreview>?) =
            size > 128
    }

    @Synchronized
    fun remember(source: String?, items: List<MetaPreview>) {
        val url = source ?: return
        if (url != TVCLOUD_METADATA_URL && url != TVCLOUD_CINEMETA_URL) return
        for (item in items) {
            previews[Triple(url, item.apiType, item.id)] = item
        }
    }

    @Synchronized
    fun get(source: String?, type: String, id: String): MetaPreview? =
        source?.let { previews[Triple(it, type, id)] }
}
