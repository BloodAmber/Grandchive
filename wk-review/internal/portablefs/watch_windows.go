//go:build windows && cgo

package portablefs

import (
	"context"
	"fmt"
	"os"
	"time"
	"unsafe"

	"golang.org/x/sys/windows"
)

var (
	kernel     = windows.NewLazySystemDLL("kernel32.dll")
	first      = kernel.NewProc("FindFirstChangeNotificationW")
	next       = kernel.NewProc("FindNextChangeNotification")
	closeWatch = kernel.NewProc("FindCloseChangeNotification")
)

// One recursive wait handle per root. A periodic reconciliation in the caller
// covers disconnects, queue overflow and volumes without notifications.
func Watch(ctx context.Context, root string, dirty func()) {
	name, err := windows.UTF16PtrFromString(root)
	if err != nil {
		return
	}
	for ctx.Err() == nil {
		h, _, _ := first.Call(uintptr(unsafe.Pointer(name)), 1, windows.FILE_NOTIFY_CHANGE_FILE_NAME|windows.FILE_NOTIFY_CHANGE_DIR_NAME|windows.FILE_NOTIFY_CHANGE_LAST_WRITE|windows.FILE_NOTIFY_CHANGE_SIZE|windows.FILE_NOTIFY_CHANGE_ATTRIBUTES)
		if windows.Handle(h) != windows.InvalidHandle {
			dirty()
			for ctx.Err() == nil {
				r, e := windows.WaitForSingleObject(windows.Handle(h), 750)
				if e != nil {
					break
				}
				if r == uint32(windows.WAIT_TIMEOUT) {
					continue
				}
				ok, _, _ := next.Call(h)
				dirty()
				if ok == 0 {
					break
				}
			}
			closeWatch.Call(h)
		}
		select {
		case <-ctx.Done():
			return
		case <-time.After(6 * time.Second):
		}
	}
}

func Identity(f *os.File) string {
	var i windows.ByHandleFileInformation
	if windows.GetFileInformationByHandle(windows.Handle(f.Fd()), &i) != nil {
		return ""
	}
	return fmt.Sprintf("%x-%x-%x-%x-%x", i.VolumeSerialNumber, i.FileIndexHigh, i.FileIndexLow, i.CreationTime.HighDateTime, i.CreationTime.LowDateTime)
}
