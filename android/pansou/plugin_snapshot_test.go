package plugin

import (
	"context"
	"errors"
	"testing"
	"time"

	"pansou/model"
)

func TestTVCloudCachedProgress(t *testing.T) {
	source := NewBaseAsyncPlugin("tvcloud_snapshot", 1)
	key := pluginCacheKey(source, "Example Film", nil)
	t.Cleanup(func() { apiResponseCache.Delete(key) })
	if _, cached := source.CachedSearchResult("Example Film"); cached {
		t.Fatal("uncached search reported complete")
	}
	for _, complete := range []bool{false, true} {
		apiResponseCache.Store(key, cachedResponse{
			Results: []model.SearchResult{{UniqueID: "film"}}, Timestamp: time.Now(), Complete: complete,
		})
		result, cached := source.CachedSearchResult("Example Film")
		if !cached || result.IsFinal != complete || len(result.Results) != 1 {
			t.Fatalf("unexpected cached progress: %+v %t", result, cached)
		}
	}
	apiResponseCache.Store(key, cachedResponse{
		Results: []model.SearchResult{{UniqueID: "film"}}, Timestamp: time.Now().Add(-2 * source.getCacheTTL()), Complete: true,
	})
	if result, _ := source.CachedSearchResult("Example Film"); result.IsFinal || len(result.Results) != 1 {
		t.Fatalf("expired results lost their partial state: %+v", result)
	}
}

func TestTVCloudFailureIsolation(t *testing.T) {
	noteFailure("source", "title", context.DeadlineExceeded)
	if RecentFailure("source", "title") {
		t.Fatal("deadline should remain retryable")
	}
	noteFailure("source", "title", errors.New("offline"))
	if !RecentFailure("source", "title") || RecentFailure("other", "title") {
		t.Fatal("failure scope")
	}
	noteFailure("source", "title", nil)
	if RecentFailure("source", "title") {
		t.Fatal("completed result must replace negative entry")
	}
}
