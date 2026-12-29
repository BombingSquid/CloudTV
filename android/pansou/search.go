package main

import (
	"encoding/json"
	"os"
	"strconv"
	"strings"
	"sync"

	"pansou/config"
	"pansou/plugin"
	"pansou/service"
	"pansou/util"

	_ "pansou/plugin/aipan"
	_ "pansou/plugin/erxiaopan"
	_ "pansou/plugin/gaoqing888"
	_ "pansou/plugin/huban"
	_ "pansou/plugin/labi"
	_ "pansou/plugin/miosou"
	_ "pansou/plugin/muou"
	_ "pansou/plugin/ouge"
	_ "pansou/plugin/pan365"
	_ "pansou/plugin/quark4k"
	_ "pansou/plugin/shandian"
	_ "pansou/plugin/susu"
	_ "pansou/plugin/wanou"
	_ "pansou/plugin/xiaokupan"
)

const plugins = "susu,wanou,aipan,muou,quark4k,shandian,gaoqing888,pan365,labi,huban,miosou,ouge,xiaokupan,erxiaopan"

var initialize sync.Once
var engine *service.SearchService
var running sync.Map

func snapshot(path, keyword string, cachedOnly bool) service.SearchSnapshot {
	initialize.Do(func() {
		os.Setenv("ENABLED_PLUGINS", plugins)
		os.Setenv("ASYNC_PLUGIN_ENABLED", "true")
		os.Setenv("ASYNC_RESPONSE_TIMEOUT", "4")
		// Four concurrent keyword lookups must all receive the full-request client.
		os.Setenv("ASYNC_MAX_BACKGROUND_WORKERS", strconv.Itoa(len(strings.Split(plugins, ","))*4))
		os.Setenv("CACHE_ENABLED", "true")
		os.Setenv("CACHE_PATH", path)
		os.Setenv("AUTH_ENABLED", "false")
		config.Init()
		util.InitHTTPClient()
		plugin.InitAsyncPluginSystem()
		manager := plugin.NewPluginManager()
		manager.RegisterGlobalPluginsWithFilter(strings.Split(plugins, ","))
		config.UpdateDefaultConcurrency(len(manager.GetPlugins()))
		engine = service.NewSearchService(manager)
	})
	result := engine.Snapshot(keyword)
	missing := result.Missing
	if !cachedOnly && len(missing) > 0 {
		result.Complete = false
		result.Pending = true
		if _, active := running.LoadOrStore(keyword, true); !active {
			go func() {
				defer running.Delete(keyword)
				_, _ = engine.Search(keyword, nil, len(missing), false, "merge", "plugin", missing, []string{"aliyun", "quark"}, nil)
			}()
		}
	}
	if _, active := running.Load(keyword); active {
		result.Complete = false
		result.Pending = true
	}
	return result
}

func search(path, keyword string, cachedOnly bool) string {
	if keyword == "" || len(keyword) > 500 {
		return `{"merged_by_type":{},"complete":true,"pending":false}`
	}
	payload, err := json.Marshal(snapshot(path, keyword, cachedOnly))
	if err != nil {
		return `{"error":"search_failed"}`
	}
	return string(payload)
}
