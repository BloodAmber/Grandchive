//go:build windows && cgo

package portablefs

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestPortableWorkspaceVeto(t *testing.T) {
	if p := os.Getenv("WK_TEST_TMP"); p != "" {
		t.Setenv("TMP", p)
		t.Setenv("TEMP", p)
	}
	root := t.TempDir()
	t.Log(root)
	f := filepath.Join(root, "不删除.txt")
	if err := os.WriteFile(f, []byte("probe"), 0600); err != nil {
		t.Fatal(err)
	}
	if err := recycle(f, 1); err == nil || !strings.Contains(err.Error(), "0x00000001") {
		t.Fatalf("shell veto was not invoked: %v", err)
	}
	if data, err := os.ReadFile(f); err != nil || string(data) != "probe" {
		t.Fatal("veto failed")
	}
}
