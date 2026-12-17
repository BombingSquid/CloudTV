package plugin

import (
	"context"
	"errors"
	"net"
	"sync"
	"time"

	"pansou/model"
)

// CachedSearchResult reads progress without starting another upstream request.
func (p *BaseAsyncPlugin) CachedSearchResult(keyword string) (model.PluginSearchResult, bool) {
	value, ok := apiResponseCache.Load(pluginCacheKey(p, keyword, nil))
	if !ok {
		return model.PluginSearchResult{}, false
	}
	result := value.(cachedResponse)
	return model.PluginSearchResult{
		Results: result.Results, Timestamp: result.Timestamp,
		IsFinal: result.Complete && time.Since(result.Timestamp) < p.getCacheTTL(),
	}, true
}

var failedLookups sync.Map

func noteFailure(name, keyword string, err error) {
	if err == nil {
		failedLookups.Delete([2]string{name, keyword})
		return
	}
	var network net.Error
	if errors.Is(err, context.Canceled) || errors.Is(err, context.DeadlineExceeded) || (errors.As(err, &network) && network.Timeout()) {
		return
	}
	key := [2]string{name, keyword}
	stamp := time.Now()
	failedLookups.Store(key, stamp)
	time.AfterFunc(time.Minute, func() { failedLookups.CompareAndDelete(key, stamp) })
}

func RecentFailure(name, keyword string) bool {
	_, ok := failedLookups.Load([2]string{name, keyword})
	return ok
}
