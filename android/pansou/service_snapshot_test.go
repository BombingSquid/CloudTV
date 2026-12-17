package service

import (
	"testing"
	"time"

	"pansou/config"
	"pansou/model"
	"pansou/plugin"
)

type snapshotSource struct {
	*plugin.BaseAsyncPlugin
	result model.PluginSearchResult
	cached bool
}

func (p *snapshotSource) Search(string, map[string]interface{}) ([]model.SearchResult, error) {
	panic("a snapshot must only read cached results")
}

func (p *snapshotSource) CachedSearchResult(string) (model.PluginSearchResult, bool) {
	return p.result, p.cached
}

func TestTVCloudSnapshotMergesProgress(t *testing.T) {
	previousConfig, previousCache := config.AppConfig, enhancedTwoLevelCache
	config.AppConfig = &config.Config{PluginTimeout: time.Minute, AsyncResponseTimeoutDur: 5 * time.Second}
	enhancedTwoLevelCache = nil
	t.Cleanup(func() { config.AppConfig, enhancedTwoLevelCache = previousConfig, previousCache })
	row := model.SearchResult{UniqueID: "film", Title: "Example Film 2160p", Content: "Example Film 2160p",
		Links: []model.Link{{Type: "quark", URL: "https://pan.quark.cn/s/film"}}}
	first := &snapshotSource{BaseAsyncPlugin: plugin.NewBaseAsyncPlugin("first", 1), cached: true,
		result: model.PluginSearchResult{Results: []model.SearchResult{row}, IsFinal: true, Timestamp: time.Now()}}
	second := &snapshotSource{BaseAsyncPlugin: plugin.NewBaseAsyncPlugin("second", 1), cached: true,
		result: model.PluginSearchResult{IsFinal: false, Timestamp: time.Now()}}
	manager := plugin.NewPluginManager()
	manager.RegisterPlugin(first)
	manager.RegisterPlugin(second)
	search := &SearchService{pluginManager: manager}
	assertState := func(complete, pending bool) {
		t.Helper()
		result := search.Snapshot("Example Film")
		if result.Complete != complete || result.Pending != pending || len(result.MergedByType["quark"]) != 1 {
			t.Fatalf("unexpected snapshot: %+v", result)
		}
	}
	assertState(false, true)
	second.result = first.result
	assertState(true, false)
	second.cached = false
	assertState(false, false)
	second.cached = true
	second.result.IsFinal = false
	second.result.Timestamp = time.Now().Add(-time.Minute - 2*time.Second)
	assertState(false, true)
	second.result.Timestamp = time.Now().Add(-2 * time.Minute)
	assertState(false, false)
}

func TestTVCloudNormalizedKeyword(t *testing.T) {
	for _, pair := range [][2]string{{"The.Grand_Budapest.Hotel.2014", "The Grand Budapest Hotel"}, {"F1: 狂飙飞车", "F1：狂飙飞车"}, {"狂飙飞车 F1", "F1 狂飙飞车"}} {
		if !tvKeyword(pair[0], pair[1]) {
			t.Fatal(pair)
		}
	}
	if tvKeyword("The Hotel", "The Grand Budapest Hotel") {
		t.Fatal("partial match")
	}
}
