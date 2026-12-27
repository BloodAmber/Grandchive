//go:build windows && cgo

package portablefs

import (
	"context"
	"errors"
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

// Wait on both directory changes and cancellation. Periodic reconciliation
// covers disconnects, queue overflow and volumes without notifications.
func Watch(ctx context.Context, root string, dirty func()) {
	name, err := windows.UTF16PtrFromString(root)
	if err != nil {
		return
	}
	stop, err := windows.CreateEvent(nil, 1, 0, nil)
	if err != nil {
		return
	}
	cancelled := make(chan struct{})
	unregister := context.AfterFunc(ctx, func() {
		windows.SetEvent(stop)
		close(cancelled)
	})
	defer func() {
		if !unregister() {
			<-cancelled
		}
		windows.CloseHandle(stop)
	}()
	for ctx.Err() == nil {
		h, _, _ := first.Call(uintptr(unsafe.Pointer(name)), 1, windows.FILE_NOTIFY_CHANGE_FILE_NAME|windows.FILE_NOTIFY_CHANGE_DIR_NAME|windows.FILE_NOTIFY_CHANGE_LAST_WRITE|windows.FILE_NOTIFY_CHANGE_SIZE|windows.FILE_NOTIFY_CHANGE_ATTRIBUTES)
		if windows.Handle(h) != windows.InvalidHandle {
			dirty()
			for ctx.Err() == nil {
				r, e := windows.WaitForMultipleObjects([]windows.Handle{stop, windows.Handle(h)}, false, windows.INFINITE)
				if e != nil || r != windows.WAIT_OBJECT_0+1 {
					break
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

// A stalled copy can have a stable size while the writer is still open.
func OpenSnapshot(name string) (*os.File, error) {
	p, err := windows.UTF16PtrFromString(name)
	if err != nil {
		return nil, err
	}
	h, err := windows.CreateFile(p, windows.GENERIC_READ, windows.FILE_SHARE_READ|windows.FILE_SHARE_DELETE,
		nil, windows.OPEN_EXISTING, windows.FILE_ATTRIBUTE_NORMAL, 0)
	if err != nil {
		return nil, &os.PathError{Op: "open", Path: name, Err: err}
	}
	return os.NewFile(uintptr(h), name), nil
}

func WriterBusy(err error) bool { return errors.Is(err, windows.ERROR_SHARING_VIOLATION) }

func Identity(f *os.File) string {
	var i windows.ByHandleFileInformation
	if windows.GetFileInformationByHandle(windows.Handle(f.Fd()), &i) != nil {
		return ""
	}
	return fmt.Sprintf("%x-%x-%x-%x-%x", i.VolumeSerialNumber, i.FileIndexHigh, i.FileIndexLow, i.CreationTime.HighDateTime, i.CreationTime.LowDateTime)
}
