package main

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func TestGraphConfig(t *testing.T) {
	const key = "internal.dbms.bolt.netty_server_shutdown_quiet_period"
	orig := "# " + key + "=5\r\nserver.directories.data=../../data"
	if got := graphConfig(orig); !strings.HasSuffix(got, "data=data\n"+key+"=0\n") {
		t.Fatal(got)
	}
	explicit := "  " + key + " = 2\r\n"
	if got := graphConfig(explicit); got != explicit {
		t.Fatal(got)
	}
}

func TestWaitForEveryService(t *testing.T) {
	allow := make(chan struct{})
	seen := make(chan struct{}, 2)
	handler := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		seen <- struct{}{}
		<-allow
	})
	srv := httptest.NewServer(handler)
	defer srv.Close()
	a, b := &run{addr: srv.URL}, &run{addr: srv.URL}
	ready := make(chan bool, 1)
	go func() { ready <- waitAll(5*time.Second, a, b) }()
	for range 2 {
		select {
		case <-seen:
		case <-time.After(time.Second):
			close(allow)
			t.Fatal("probes did not start together")
		}
	}
	select {
	case <-ready:
		close(allow)
		t.Fatal("opened before dependencies responded")
	default:
	}
	close(allow)
	if !<-ready || !a.started || !b.started {
		t.Fatal("incomplete startup")
	}
}
