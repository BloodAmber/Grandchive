package service

import (
	"context"
	"testing"
	"time"
)

func TestPortableEventBroadcast(t *testing.T) {
	e := newWorkspaceEvents()
	defer e.stop()
	ctx, cancel := context.WithTimeout(t.Context(), 3*time.Second)
	defer cancel()
	cursor, err := e.listen(ctx, "")
	if err != nil || cursor == "" {
		t.Fatal(cursor, err)
	}
	replies := make(chan string, 2)
	for range 2 {
		go func() {
			next, _ := e.listen(ctx, cursor)
			replies <- next
		}()
	}
	e.notify()
	first, second := <-replies, <-replies
	if first == "" || first == cursor || first != second {
		t.Fatal(first, second)
	}
	// A change between snapshot and resubscription must also be delivered.
	next, err := e.listen(ctx, cursor)
	if err != nil || next != first {
		t.Fatal(next, err)
	}
}

func TestPortableEventCancelAndDrain(t *testing.T) {
	e := newWorkspaceEvents()
	cursor, _ := e.listen(t.Context(), "")
	ctx, cancel := context.WithCancel(t.Context())
	cancel()
	if _, err := e.listen(ctx, cursor); err != context.Canceled {
		t.Fatal(err)
	}
	ctx, cancel = context.WithTimeout(t.Context(), 2*time.Second)
	defer cancel()
	done := make(chan error, 1)
	go func() { _, err := e.listen(ctx, cursor); done <- err }()
	e.stop()
	e.stop()
	if err := <-done; err != context.Canceled {
		t.Fatal(err)
	}
}
