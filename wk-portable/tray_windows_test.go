package main

import (
	"runtime"
	"syscall"
	"testing"
	"unsafe"
)

func TestNativeTrayResources(t *testing.T) {
	if unsafe.Sizeof(iconData{}) != 976 || unsafe.Sizeof(windowClass{}) != 72 || unsafe.Sizeof(message{}) != 48 {
		t.Fatal("unexpected Windows x64 structure size")
	}
	instance, _, _ := k.NewProc("GetModuleHandleW").Call(0)
	for _, size := range []uintptr{16, 20, 24, 32, 40, 48, 64, 96, 128, 256} {
		var desktop uintptr
		for _, group := range []uintptr{1, trayIconResource} {
			icon, _, err := user32.NewProc("LoadImageW").Call(instance, group, 1, size, size, 0x8000)
			if icon == 0 || icon == desktop {
				t.Fatalf("icon group %d size %d: %v", group, size, err)
			}
			desktop = icon
		}
	}
}

func TestNativeTrayMenu(t *testing.T) {
	runtime.LockOSThread()
	defer runtime.UnlockOSThread()
	for _, tt := range []struct {
		state            uintptr
		label            string
		canOpen, canExit bool
	}{
		{trayStarting, "Grandchive · 正在启动…", false, true},
		{trayReady, "Grandchive · 已就绪", true, true},
		{trayStopping, "Grandchive · 正在安全退出…", false, false},
	} {
		tray := trayIcon{state: tt.state}
		h := tray.buildMenu()
		if h == 0 {
			t.Fatal("no tray menu")
		}
		defer user32.NewProc("DestroyMenu").Call(h)
		for id, expected := range []string{tt.label, "打开 Grandchive", "打开日志文件夹", "安全退出"} {
			var text [128]uint16
			user32.NewProc("GetMenuStringW").Call(h, uintptr(id), uintptr(unsafe.Pointer(&text[0])), 128, 0)
			if label := syscall.UTF16ToString(text[:]); label != expected {
				t.Fatalf("menu item %d: %q instead of %q", id, label, expected)
			}
			flags, _, _ := user32.NewProc("GetMenuState").Call(h, uintptr(id), 0)
			want := []bool{false, tt.canOpen, true, tt.canExit}[id]
			if (flags&3 == 0) != want {
				t.Fatalf("menu item %d: enabled state mismatch in %s", id, tt.label)
			}
		}
	}
}
