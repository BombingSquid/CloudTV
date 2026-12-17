package cache

import (
	"sync/atomic"
	"testing"
	"time"
)

func TestTVCloud32BitCache(t *testing.T) {
	c := NewShardedMemoryCache(256, 4)
	c.Set("play", []byte("one"), time.Minute)
	if got, ok := c.Get("play"); !ok || string(got) != "one" {
		t.Fatalf("unexpected initial cache read: %q %t", got, ok)
	}
	c.Set("play", []byte("two"), time.Minute)
	c.Delete("play")
	if _, ok := c.Get("play"); ok {
		t.Fatal("deleted item remains in cache")
	}
	c.Clear()
	stats := &GlobalBufferStats{}
	atomic.StoreInt64(&stats.MemoryUsage, 123)
	if atomic.LoadInt64(&stats.MemoryUsage) != 123 {
		t.Fatal("memory counter was not saved")
	}
}
