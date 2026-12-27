//go:build !windows || !cgo

package portablefs

import (
	"context"
	"errors"
	"os"
)

var unsupported = errors.New("需要 Windows 便携版")

func PickFolder() (string, error)                { return "", unsupported }
func Recycle(string) error                       { return unsupported }
func Show(string) error                          { return unsupported }
func Flags(fi os.FileInfo) (bool, bool)          { return false, fi.Mode()&os.ModeSymlink != 0 }
func Move(string, string) error                  { return unsupported }
func MarkHidden(string)                          {}
func Watch(context.Context, string, func())      {}
func Identity(*os.File) string                   { return "" }
func OpenSnapshot(name string) (*os.File, error) { return os.Open(name) }
func WriterBusy(error) bool                      { return false }
