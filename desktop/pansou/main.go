// The desktop clients run one short-lived process per title. Unlike Android,
// there is no running engine to poll after the final JSON line is returned.
package main

import (
	"encoding/json"
	"log"
	"os"
	"strings"
	"time"

	"pansou/model"
)

func main() {
	if len(os.Args) != 4 || (os.Args[1] != "search" && os.Args[1] != "snapshot") {
		os.Exit(2)
	}
	cache, title := os.Args[2], strings.TrimSpace(os.Args[3])
	if cache == "" || title == "" || len(title) > 500 {
		os.Exit(2)
	}
	if err := os.MkdirAll(cache, 0700); err != nil {
		os.Exit(1)
	}

	// Upstream plugins print diagnostic messages, including search terms.
	out := os.Stdout
	null, err := os.OpenFile(os.DevNull, os.O_WRONLY, 0)
	if err != nil {
		os.Exit(1)
	}
	os.Stdout = null
	log.SetOutput(null)
	cached := os.Args[1] == "snapshot"
	started := time.Now()
	result := snapshot(cache, title, cached)
	for !cached && result.Pending && time.Since(started) < 20*time.Second {
		if len(result.MergedByType["quark"]) >= 5 && len(result.MergedByType["aliyun"]) >= 5 && time.Since(started) >= 2*time.Second {
			break
		}
		time.Sleep(200 * time.Millisecond)
		result = snapshot(cache, title, true)
	}
	result.Pending = false
	selected := model.MergedLinks{}
	total := 0
	for _, provider := range []string{"quark", "aliyun"} {
		links := result.MergedByType[provider]
		if links == nil {
			links = []model.MergedLink{}
		}
		selected[provider] = links
		total += len(links)
	}
	result.SearchResponse = model.SearchResponse{Total: total, MergedByType: selected}
	if json.NewEncoder(out).Encode(result) != nil {
		os.Exit(1)
	}
}
