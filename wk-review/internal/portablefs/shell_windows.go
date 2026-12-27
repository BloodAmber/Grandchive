//go:build windows && cgo

// Package portablefs contains the Windows shell operations of the portable build.
package portablefs

/*
#cgo LDFLAGS: -lshell32 -lole32 -luuid
#include <windows.h>
HRESULT recycle(const WCHAR *, int);
HRESULT pickFolder(WCHAR **);
*/
import "C"

import (
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"syscall"
	"unsafe"

	"golang.org/x/sys/windows"
)

func Recycle(filename string) error { return recycle(filename, 0) }

func recycle(filename string, probe int) error {
	p, err := windows.UTF16PtrFromString(filename)
	if err != nil {
		return err
	}
	hr := C.recycle((*C.WCHAR)(unsafe.Pointer(p)), C.int(probe))
	if hr != 0 {
		return fmt.Errorf("未能移入 Windows 回收站，已停止操作。请检查文件占用、回收站设置及磁盘空间 (0x%08X)", uint32(hr))
	}
	return nil
}

func PickFolder() (string, error) {
	var p *C.WCHAR
	hr := C.pickFolder(&p)
	if hr != 0 || p == nil {
		return "", fmt.Errorf("未选择文件夹")
	}
	defer C.CoTaskMemFree(C.LPVOID(unsafe.Pointer(p)))
	return windows.UTF16PtrToString((*uint16)(unsafe.Pointer(p))), nil
}

func Show(dir string) error {
	cmd := exec.Command(filepath.Join(os.Getenv("SystemRoot"), "explorer.exe"), dir)
	if err := cmd.Start(); err != nil {
		return err
	}
	return cmd.Process.Release()
}

func Flags(fi os.FileInfo) (skip, link bool) {
	if attr, ok := fi.Sys().(*syscall.Win32FileAttributeData); ok {
		return attr.FileAttributes&(windows.FILE_ATTRIBUTE_HIDDEN|windows.FILE_ATTRIBUTE_SYSTEM) != 0, attr.FileAttributes&windows.FILE_ATTRIBUTE_REPARSE_POINT != 0
	}
	return false, fi.Mode()&os.ModeSymlink != 0
}

func Move(src, dst string) error {
	a, e := windows.UTF16PtrFromString(src)
	if e != nil {
		return e
	}
	b, e := windows.UTF16PtrFromString(dst)
	if e != nil {
		return e
	}
	return windows.MoveFile(a, b)
}

func MarkHidden(file string) {
	p, e := windows.UTF16PtrFromString(file)
	if e == nil {
		_ = windows.SetFileAttributes(p, windows.FILE_ATTRIBUTE_HIDDEN)
	}
}
