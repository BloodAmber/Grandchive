//go:build windows && cgo

package portablefs

import (
	"context"
	"os"
	"path/filepath"
	"testing"
	"time"
)

func TestPortableWorkspaceOpenWriter(t *testing.T) {
	file := filepath.Join(t.TempDir(), "正在复制.txt")
	f, err := os.Create(file)
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	if _, err := f.WriteString("partial"); err != nil {
		t.Fatal(err)
	}
	if r, err := OpenSnapshot(file); !WriterBusy(err) {
		if r != nil {
			r.Close()
		}
		t.Fatalf("open writer accepted or unexpected error: %v", err)
	}
	if err := f.Close(); err != nil {
		t.Fatal(err)
	}
	r, err := OpenSnapshot(file)
	if err != nil {
		t.Fatal(err)
	}
	r.Close()
}

func TestPortableWorkspaceWatchStop(t *testing.T) {
	dir := t.TempDir()
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	dirty := make(chan struct{}, 1)
	done := make(chan struct{})
	go func() {
		defer close(done)
		Watch(ctx, dir, func() {
			select {
			case dirty <- struct{}{}:
			default:
			}
		})
	}()
	changed := func() {
		select {
		case <-dirty:
		case <-time.After(3 * time.Second):
			t.Fatal("no directory notification")
		}
	}
	changed()
	if err := os.WriteFile(filepath.Join(dir, "probe.txt"), []byte("hello"), 0600); err != nil {
		t.Fatal(err)
	}
	changed()
	cancel()
	select {
	case <-done:
	case <-time.After(2 * time.Second):
		t.Fatal("watch did not stop")
	}
}
