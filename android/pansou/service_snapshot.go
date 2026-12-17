package service

import (
	"slices"
	"strings"
	"time"
	"unicode"

	"pansou/config"
	"pansou/model"
	"pansou/plugin"
	"pansou/util/cache"
)

type SearchSnapshot struct {
	model.SearchResponse
	Complete bool           `json:"complete"`
	Pending  bool           `json:"pending"`
	Missing  []string       `json:"-"`
	Sources  map[string]int `json:"sources"`
}

func (s *SearchService) Snapshot(keyword string) SearchSnapshot {
	var results []model.SearchResult
	if enhancedTwoLevelCache != nil {
		key := cache.GeneratePluginCacheKey(keyword, nil, "noext")
		if data, hit, err := enhancedTwoLevelCache.Get(key); err == nil && hit {
			_ = enhancedTwoLevelCache.GetSerializer().Deserialize(data, &results)
		}
	}
	snapshot := SearchSnapshot{Complete: true, Sources: make(map[string]int)}
	for _, source := range s.pluginManager.GetPlugins() {
		reader, ok := source.(interface {
			CachedSearchResult(string) (model.PluginSearchResult, bool)
		})
		if !ok {
			snapshot.Missing = append(snapshot.Missing, source.Name())
			snapshot.Complete = false
			continue
		}
		result, cached := reader.CachedSearchResult(keyword)
		snapshot.Sources[source.Name()] = len(result.Results)
		failed := plugin.RecentFailure(source.Name(), keyword)
		if failed {
			snapshot.Sources[source.Name()] = -1
		}
		pending := cached && !result.IsFinal && !failed && time.Since(result.Timestamp) < config.AppConfig.PluginTimeout+config.AppConfig.AsyncResponseTimeoutDur
		if !failed && (!cached || !result.IsFinal) {
			snapshot.Complete = false
			if pending {
				snapshot.Pending = true
			} else {
				snapshot.Missing = append(snapshot.Missing, source.Name())
			}
		}
		if cached {
			results = mergeSearchResults(results, result.Results)
		}
	}
	if len(snapshot.Sources) > 0 {
		allFailed := true
		for _, count := range snapshot.Sources {
			if count >= 0 {
				allFailed = false
				break
			}
		}
		if allFailed {
			snapshot.Complete = false
		}
	}
	snapshot.MergedByType = mergeResultsByType(results, keyword, []string{"aliyun", "quark"})
	return snapshot
}

func tvKeyword(title, keyword string) bool {
	fields := func(s string) []string {
		return strings.FieldsFunc(strings.ToLower(s), func(c rune) bool { return !unicode.IsLetter(c) && !unicode.IsNumber(c) })
	}
	text := strings.Join(fields(title), "")
	words := fields(keyword)
	if len(words) == 0 {
		return false
	}
	if strings.Contains(text, strings.Join(words, "")) {
		return true
	}
	for _, word := range words {
		if !strings.Contains(text, word) {
			return false
		}
	}
	return true
}

func mergeNotes(primary, other model.MergedLink) []string {
	notes := primary.Notes
	for _, text := range append(other.Notes, other.Note) {
		if text != "" && text != primary.Note && !slices.Contains(notes, text) {
			notes = append(notes, text)
		}
	}
	return notes
}
