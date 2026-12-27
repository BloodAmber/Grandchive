package main

import (
	"fmt"
	"log"
	"os"
	"runtime"
	"syscall"
	"time"
	"unsafe"
)

// The shell delivers notification icon callbacks on the thread that created
// the window. Keep all UI state on that thread, including Explorer restarts.
var (
	user32      = syscall.NewLazyDLL("user32.dll")
	shell32     = syscall.NewLazyDLL("shell32.dll")
	notifyIcon  = shell32.NewProc("Shell_NotifyIconW")
	postMessage = user32.NewProc("PostMessageW")
)

const (
	// Group 1 stays the Explorer icon. Group 2 is the high-contrast tray letter.
	trayIconResource = 2

	wmClose       = 0x0010
	wmEndSession  = 0x0016
	wmCommand     = 0x0111
	wmTimer       = 0x0113
	wmContextMenu = 0x007B
	wmDoubleClick = 0x0203
	ninKeySelect  = 0x0401
	wmTray        = 0x8001
	wmState       = 0x8002
	wmFinished    = 0x8003

	cmdOpen = 1
	cmdLogs = 2
	cmdExit = 3

	trayStarting = 0
	trayReady    = 1
	trayStopping = 2
)

type windowClass struct {
	style                              uint32
	proc                               uintptr
	classExtra, windowExtra            int32
	instance, icon, cursor, background uintptr
	menu, name                         *uint16
}

type point struct{ x, y int32 }
type message struct {
	window         uintptr
	id             uint32
	wparam, lparam uintptr
	time           uint32
	pt             point
	private        uint32
}

// NOTIFYICONDATAW, Windows 10/11 x64.
type iconData struct {
	size                uint32
	window              uintptr
	id, flags, callback uint32
	icon                uintptr
	tip                 [128]uint16
	state, mask         uint32
	info                [256]uint16
	version             uint32
	title               [64]uint16
	infoFlags           uint32
	guid                [16]byte
	balloonIcon         uintptr
}

type trayIcon struct {
	data           iconData
	taskbarCreated uintptr
	state          uintptr
	finished, done chan struct{}
}

func wide(s string) *uint16 {
	p, err := syscall.UTF16PtrFromString(s)
	check(err)
	return p
}

func showError(s string) {
	user32.NewProc("MessageBoxW").Call(0, uintptr(unsafe.Pointer(wide(s))),
		uintptr(unsafe.Pointer(wide("Grandchive"))), 0x10)
}

func openItem(target string) {
	ret, _, _ := shell32.NewProc("ShellExecuteW").Call(0, 0,
		uintptr(unsafe.Pointer(wide(target))), 0, 0, 1)
	if ret <= 32 {
		log.Printf("无法打开 %s (ShellExecute %d)", target, ret)
		if !quiet {
			showError("无法自动打开，请手动访问 " + target)
		}
	}
}

func startTray() (*trayIcon, error) {
	t := &trayIcon{finished: make(chan struct{}), done: make(chan struct{})}
	ready := make(chan error, 1)
	go func() {
		runtime.LockOSThread()
		defer close(t.done)
		if err := t.create(); err != nil {
			ready <- err
			return
		}
		ready <- nil
		defer user32.NewProc("DestroyWindow").Call(t.data.window)
		defer t.notify(2) // NIM_DELETE
		var msg message
		get := user32.NewProc("GetMessageW")
		dispatch := user32.NewProc("DispatchMessageW")
		for {
			r, _, _ := get.Call(uintptr(unsafe.Pointer(&msg)), 0, 0, 0)
			if int32(r) <= 0 {
				select {
				case <-t.finished:
				default:
					t.requestExit()
				}
				return
			}
			dispatch.Call(uintptr(unsafe.Pointer(&msg)))
		}
	}()
	if err := <-ready; err != nil {
		return nil, err
	}
	return t, nil
}

func (t *trayIcon) create() error {
	instance, _, _ := k.NewProc("GetModuleHandleW").Call(0)
	class := windowClass{instance: instance, name: wide("Grandchive.Portable.Tray"),
		proc: syscall.NewCallback(t.windowProc)}
	if ok, _, err := user32.NewProc("RegisterClassW").Call(uintptr(unsafe.Pointer(&class))); ok == 0 {
		return fmt.Errorf("无法创建托盘窗口类：%w", err)
	}
	t.taskbarCreated, _, _ = user32.NewProc("RegisterWindowMessageW").Call(uintptr(unsafe.Pointer(wide("TaskbarCreated"))))
	// A hidden top-level window receives TaskbarCreated and WM_ENDSESSION.
	// A message-only window would miss both broadcasts.
	hwnd, _, err := user32.NewProc("CreateWindowExW").Call(0x80, uintptr(unsafe.Pointer(class.name)),
		uintptr(unsafe.Pointer(wide("Grandchive"))), 0x80000000, 0, 0, 0, 0, 0, 0, instance, 0)
	if hwnd == 0 {
		return fmt.Errorf("无法创建托盘窗口：%w", err)
	}
	width, _, _ := user32.NewProc("GetSystemMetrics").Call(49) // SM_CXSMICON
	icon, _, _ := user32.NewProc("LoadImageW").Call(instance, trayIconResource, 1, width, width, 0x8000)
	if icon == 0 {
		// Also support test builds without the executable resource.
		icon, _, _ = user32.NewProc("LoadImageW").Call(0,
			uintptr(unsafe.Pointer(wide(path("app/web/favicon.ico")))), 1, 0, 0, 0x10)
	}
	if icon == 0 {
		icon, _, _ = user32.NewProc("LoadIconW").Call(0, 32512) // IDI_APPLICATION
	}
	t.data = iconData{size: uint32(unsafe.Sizeof(iconData{})), window: hwnd,
		id: 1, flags: 0x87, callback: wmTray, icon: icon, version: 4}
	if !t.add() {
		user32.NewProc("DestroyWindow").Call(hwnd)
		return fmt.Errorf("无法添加 Grandchive 托盘图标，请确认 Windows 资源管理器正在运行。")
	}
	return nil
}

func (t *trayIcon) notify(action uintptr) bool {
	ok, _, _ := notifyIcon.Call(action, uintptr(unsafe.Pointer(&t.data)))
	return ok != 0
}

func (t *trayIcon) label() string {
	switch t.state {
	case trayReady:
		return "Grandchive · 已就绪"
	case trayStopping:
		return "Grandchive · 正在安全退出…"
	default:
		return "Grandchive · 正在启动…"
	}
}

func (t *trayIcon) add() bool {
	copy(t.data.tip[:], syscall.StringToUTF16(t.label()))
	if !t.notify(0) { // NIM_ADD
		return false
	}
	t.notify(4) // NIM_SETVERSION
	return true
}

func (t *trayIcon) update(state uintptr) {
	if t != nil {
		postMessage.Call(t.data.window, wmState, state, 0)
	}
}

func (t *trayIcon) close() {
	if t != nil {
		close(t.finished)
		postMessage.Call(t.data.window, wmFinished, 0, 0)
		<-t.done
	}
}

func (t *trayIcon) setState(state uintptr) {
	if state <= t.state || state > trayStopping {
		return
	}
	t.state = state
	copy(t.data.tip[:], syscall.StringToUTF16(t.label()))
	t.notify(1) // NIM_MODIFY
}

func (t *trayIcon) requestExit() {
	if t.state == trayStopping {
		return
	}
	t.setState(trayStopping)
	select {
	case cancel <- os.Interrupt:
	default:
	}
}

func (t *trayIcon) command(id uintptr) {
	switch id {
	case cmdOpen:
		if t.state == trayReady {
			openItem(url + "/")
		}
	case cmdLogs:
		openItem(path("logs"))
	case cmdExit:
		t.requestExit()
	}
}

func (t *trayIcon) buildMenu() uintptr {
	h, _, _ := user32.NewProc("CreatePopupMenu").Call()
	if h == 0 {
		return 0
	}
	add := func(id uintptr, text string, enabled bool) {
		var flags uintptr
		if !enabled {
			flags = 1
		} // MF_GRAYED
		user32.NewProc("AppendMenuW").Call(h, flags, id, uintptr(unsafe.Pointer(wide(text))))
	}
	add(0, t.label(), false)
	user32.NewProc("AppendMenuW").Call(h, 0x800, 0, 0)
	add(cmdOpen, "打开 Grandchive", t.state == trayReady)
	add(cmdLogs, "打开日志文件夹", true)
	user32.NewProc("AppendMenuW").Call(h, 0x800, 0, 0)
	add(cmdExit, "安全退出", t.state != trayStopping)
	user32.NewProc("SetMenuDefaultItem").Call(h, cmdOpen, 0)
	return h
}

func (t *trayIcon) menu(x, y int32) {
	h := t.buildMenu()
	if h == 0 {
		return
	}
	defer user32.NewProc("DestroyMenu").Call(h)
	user32.NewProc("SetForegroundWindow").Call(t.data.window)
	user32.NewProc("TrackPopupMenu").Call(h, 2, uintptr(x), uintptr(y), 0, t.data.window, 0)
	t.notify(3) // NIM_SETFOCUS
	postMessage.Call(t.data.window, 0, 0, 0)
}

func (t *trayIcon) windowProc(hwnd, msg, wp, lp uintptr) uintptr {
	switch msg {
	case wmTray:
		switch lp & 0xffff {
		case wmDoubleClick, ninKeySelect:
			t.command(cmdOpen)
		case wmContextMenu:
			t.menu(int32(int16(wp)), int32(int16(wp>>16)))
		}
	case wmCommand:
		t.command(wp & 0xffff)
	case wmState:
		t.setState(wp)
	case wmClose:
		t.requestExit()
	case wmEndSession:
		if wp != 0 {
			t.requestExit()
			select {
			case <-t.finished:
			case <-time.After(4 * time.Second):
			}
		}
	case wmFinished:
		user32.NewProc("EndMenu").Call()
		user32.NewProc("PostQuitMessage").Call(0)
	case wmTimer:
		if wp == 1 && (t.notify(1) || t.add()) {
			user32.NewProc("KillTimer").Call(hwnd, 1)
		}
	default:
		if msg != 0 && msg == t.taskbarCreated {
			if !t.notify(1) && !t.add() {
				user32.NewProc("SetTimer").Call(hwnd, 1, 1500, 0)
			}
			return 0
		}
		ret, _, _ := user32.NewProc("DefWindowProcW").Call(hwnd, msg, wp, lp)
		return ret
	}
	return 0
}
