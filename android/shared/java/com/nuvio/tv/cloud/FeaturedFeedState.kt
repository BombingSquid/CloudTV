package com.nuvio.tv.cloud

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch
import java.io.IOException

internal class FeaturedFeedState(private val list: FeaturedList, filter: String) {
    var feed by mutableStateOf(FeaturedFeed(filter.ifEmpty { list.types.singleOrNull() ?: "all" }))
        private set
    var loading by mutableStateOf(false)
        private set
    var failed by mutableStateOf(false)
        private set

    fun load(scope: CoroutineScope, retry: Boolean = false) {
        if (loading || !feed.hasMore || failed && !retry) return
        loading = true
        failed = false
        scope.launch {
            try {
                feed = feed.next(list, refresh = retry)
            } catch (e: CancellationException) {
                throw e
            } catch (_: IOException) {
                failed = true
            } finally {
                loading = false
            }
        }
    }
}
