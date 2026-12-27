package service

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"io/fs"
	"mime/multipart"
	"os"
	"path"
	"path/filepath"
	"slices"
	"strings"
	"time"

	"github.com/Tencent/WeKnora/internal/portablefs"
	"github.com/Tencent/WeKnora/internal/types"
	"github.com/Tencent/WeKnora/internal/types/interfaces"
	"github.com/google/uuid"
)

type WorkspaceRequest struct {
	Action   string
	Path     string
	Target   string
	IDs      []string
	Token    string
	Revision string
	Cursor   string
}
type treeEntry struct {
	ID     string `json:"id"`
	Name   string `json:"name"`
	Folder string `json:"folder"`
	Status string `json:"status"`
	Source bool   `json:"source"`
}

func WorkspaceBound(svc interfaces.KnowledgeService, id string) bool {
	s, ok := svc.(*knowledgeService)
	return ok && s.workspace.get(id) != nil
}
func WorkspaceGuard(svc interfaces.KnowledgeService, kb string, ids []string) bool {
	if !WorkspaceBound(svc, kb) {
		return false
	}
	db := svc.(*knowledgeService).workspace.db
	q := db.Model(&portableEntry{}).Where("kb_id=?", kb)
	if len(ids) > 0 {
		q = q.Where("id IN ?", ids)
	}
	var n int64
	return q.Count(&n).Error != nil || n > 0
}

func WorkspaceAction(ctx context.Context, svc interfaces.KnowledgeService, kb *types.KnowledgeBase, req WorkspaceRequest) (any, error) {
	s, ok := svc.(*knowledgeService)
	if !ok || s.workspace == nil || kb.Type != types.KnowledgeBaseTypeDocument {
		return nil, errors.New("仅单人版文档知识库支持文件同步")
	}
	m := s.workspace
	if req.Action == "status" {
		var err error
		req.Cursor, err = m.events.listen(ctx, req.Cursor)
		if err != nil {
			return nil, err
		}
	}
	w := m.get(kb.ID)
	if req.Action == "enable" || req.Action == "pick" {
		var chosen string
		var err error
		if req.Action == "pick" {
			chosen, err = portablefs.PickFolder()
			if err != nil {
				return nil, err
			}
		}
		w, err = m.bind(ctx, kb, chosen)
		if err != nil {
			return nil, err
		}
		req.Action = "sync"
	}
	if w == nil {
		if req.Action != "status" {
			return nil, errors.New("请先启用本地文件夹同步")
		}
		w = &workspace{m: m, portableFolder: portableFolder{ID: kb.ID, TenantID: kb.TenantID}}
	}
	w.mu.Lock()
	defer w.mu.Unlock()
	if req.Action == "status" {
		return w.status(ctx, req.Revision, req.Cursor)
	}
	if err := w.check(); err != nil {
		w.issue = err.Error()
		return nil, err
	}
	switch req.Action {
	case "sync":
		if err := w.reconcile(true); err != nil {
			return nil, err
		}
	case "open":
		dir := w.root()
		if req.Path != "" {
			var e error
			dir, e = localPath(dir, req.Path, true)
			if e != nil {
				return nil, e
			}
			if !safeRoot(dir) {
				return nil, errors.New("目录不可用")
			}
		}
		return nil, portablefs.Show(dir)
	case "mkdir":
		p, e := localPath(w.root(), req.Path, true)
		if e != nil {
			return nil, e
		}
		if e = os.Mkdir(p, 0700); e != nil {
			return nil, fmt.Errorf("不能新建此目录，请检查重名和权限。%w", e)
		}
		w.dirs = append(w.dirs, req.Path)
		slices.Sort(w.dirs)
		w.dirs = slices.Compact(w.dirs)
		w.signal()
	case "move":
		if len(req.IDs) > 0 {
			if len(req.IDs) != 1 {
				return nil, errors.New("一次只能重命名一个文件")
			}
			k, e := s.repo.GetKnowledgeByID(ctx, kb.TenantID, req.IDs[0])
			if e != nil {
				return nil, e
			}
			if k.KnowledgeBaseID != w.ID || !isSource(k) || sourcePath(k) != req.Path {
				return nil, errors.New("文件已变化，请刷新")
			}
			if e = w.moveFile(ctx, k, req.Target); e != nil {
				return nil, e
			}
		} else if _, e := w.moveDir(ctx, req.Path, req.Target); e != nil {
			return nil, e
		}
	case "inspect", "recycle":
		return w.recycle(ctx, req)
	default:
		return nil, errors.New("不支持的操作")
	}
	return map[string]bool{"ok": true}, nil
}

func (w *workspace) status(ctx context.Context, revision, cursor string) (any, error) {
	rows, err := w.rows(ctx)
	if err != nil {
		return nil, err
	}
	entries := make([]treeEntry, 0, len(rows))
	for _, k := range rows {
		name := k.Title
		if isSource(k) || name == "" {
			name = k.FileName
		}
		entries = append(entries, treeEntry{k.ID, name, k.FolderPath, string(k.ParseStatus), isSource(k)})
	}
	root := ""
	if w.Root != "" {
		root = w.root()
		if err := w.check(); err != nil {
			w.issue = err.Error()
		}
	}
	data, _ := json.Marshal([]any{root, w.dirs, entries})
	rev := fmt.Sprintf("%x", sha256.Sum256(data))
	out := map[string]any{"root": root, "issue": w.issue, "revision": rev, "pending": len(w.missing), "last": w.last.Unix()}
	out["cursor"] = cursor
	if w.writing {
		out["pending"] = len(w.missing) + 1
	}
	if revision != rev {
		out["dirs"] = w.dirs
		out["files"] = entries
	}
	return out, nil
}

func (w *workspace) upload(ctx context.Context, file *multipart.FileHeader, name string, create func(context.Context) (*types.Knowledge, error)) (*types.Knowledge, error) {
	w.mu.Lock()
	defer w.mu.Unlock()
	if err := w.check(); err != nil {
		return nil, err
	}
	if name == "" {
		name = file.Filename
	}
	if err := validRel(name, false); err != nil {
		return nil, err
	}
	r, err := file.Open()
	if err != nil {
		return nil, err
	}
	defer r.Close()
	if err = copySource(w.root(), name, r); err != nil {
		return nil, err
	}
	w.signal()
	k, err := create(context.WithValue(ctx, workspaceOperation{}, true))
	if err != nil && k == nil {
		return nil, fmt.Errorf("原件已保存到同步目录，暂未完成入库。%w", err)
	}
	if k != nil && isSource(k) {
		if e := w.m.db.Save(&portableEntry{ID: k.ID, KBID: w.ID}).Error; e != nil {
			return k, e
		}
	}
	return k, err
}

func (w *workspace) moveFile(ctx context.Context, k *types.Knowledge, target string) error {
	from := sourcePath(k)
	if target == from {
		return nil
	}
	if !strings.EqualFold(path.Ext(from), path.Ext(target)) {
		return errors.New("重命名时请保留原扩展名")
	}
	a, e := localPath(w.root(), from, false)
	if e != nil {
		return e
	}
	b, e := localPath(w.root(), target, false)
	if e != nil {
		return e
	}
	if fi, e := os.Lstat(a); e != nil || !fi.Mode().IsRegular() {
		return errors.New("文件已移动，请刷新")
	}
	if e = os.MkdirAll(filepath.Dir(b), 0700); e != nil {
		return e
	}
	if e = portablefs.Move(a, b); e != nil {
		return fmt.Errorf("移动失败，请检查同名文件或文件占用。%w", e)
	}
	w.signal()
	if e = w.relabel(ctx, k, target); e != nil {
		_ = portablefs.Move(b, a)
	}
	return e
}
func (w *workspace) moveRows(ctx context.Context, rows []*types.Knowledge, folder string) (int64, error) {
	w.mu.Lock()
	defer w.mu.Unlock()
	if e := w.check(); e != nil {
		return 0, e
	}
	var count int64
	for _, k := range rows {
		if isSource(k) {
			if e := w.moveFile(ctx, k, path.Join(folder, k.FileName)); e != nil {
				return count, e
			}
		} else if _, e := w.m.s.repo.UpdateKnowledgeFolderPath(ctx, w.TenantID, w.ID, []string{k.ID}, folder); e != nil {
			return count, e
		}
		count++
	}
	return count, nil
}
func (w *workspace) moveDir(ctx context.Context, from, to string) (int64, error) {
	if e := w.check(); e != nil {
		return 0, e
	}
	a, e := localPath(w.root(), from, true)
	if e != nil {
		return 0, e
	}
	b, e := localPath(w.root(), to, true)
	if e != nil {
		return 0, e
	}
	if !safeRoot(a) || under(a, b) && !strings.EqualFold(a, b) {
		return 0, errors.New("文件夹已变化，或目标位于其子目录内")
	}
	if e = filepath.WalkDir(a, func(p string, d fs.DirEntry, err error) error {
		if err != nil {
			return err
		}
		info, err := d.Info()
		if err != nil {
			return err
		}
		if _, link := portablefs.Flags(info); link || strings.EqualFold(d.Name(), marker) {
			return errors.New("不能移动包含链接或同步根目录的文件夹")
		}
		if d.IsDir() {
			return validRel(to+filepath.ToSlash(p[len(a):]), true)
		}
		return nil
	}); e != nil {
		return 0, e
	}
	if e = portablefs.Move(a, b); e != nil {
		return 0, fmt.Errorf("无法移动，目标重名或有文件被占用。%w", e)
	}
	w.signal()
	n, e := w.m.s.repo.RenameKnowledgeFolderPath(ctx, w.TenantID, w.ID, from, to)
	if e != nil {
		_ = portablefs.Move(b, a)
	} else {
		for i, p := range w.dirs {
			if p == from || strings.HasPrefix(p, from+"/") {
				w.dirs[i] = to + p[len(from):]
			}
		}
		slices.Sort(w.dirs)
	}
	return n, e
}

// A confirmation authorizes one exact inventory for two minutes. Count even
// unsupported and hidden items, and refuse to traverse a nested mount.
func (w *workspace) recycle(ctx context.Context, req WorkspaceRequest) (any, error) {
	rows, e := w.rows(ctx)
	if e != nil {
		return nil, e
	}
	var targets, ids []string
	if len(req.IDs) > 0 {
		ids = slices.Clone(req.IDs)
		slices.Sort(ids)
		ids = slices.Compact(ids)
		for _, k := range rows {
			if !slices.Contains(ids, k.ID) || !isSource(k) {
				continue
			}
			if req.Path != "" && sourcePath(k) != req.Path {
				return nil, errors.New("文件位置已变化，请刷新")
			}
			p, e := localPath(w.root(), sourcePath(k), false)
			if e != nil {
				return nil, e
			}
			if fi, e := os.Lstat(p); e != nil || !fi.Mode().IsRegular() {
				return nil, errors.New("原文件已变化，请同步后重试")
			}
			targets = append(targets, p)
		}
		if len(targets) != len(ids) {
			return nil, errors.New("选中内容有变化，请同步后重试")
		}
	} else {
		p, e := localPath(w.root(), req.Path, true)
		if e != nil {
			return nil, e
		}
		if !safeRoot(p) {
			return nil, errors.New("文件夹已移动，请刷新")
		}
		targets = []string{p}
		for _, k := range rows {
			if k.FolderPath == req.Path || strings.HasPrefix(k.FolderPath, req.Path+"/") {
				if !isSource(k) {
					return nil, errors.New("请先移出此目录中的在线文档或笔记")
				}
				file, err := localPath(w.root(), sourcePath(k), false)
				if err != nil {
					return nil, err
				}
				if fi, err := os.Lstat(file); err != nil || !fi.Mode().IsRegular() {
					return nil, errors.New("目录内容已变化，请先同步再确认")
				}
				ids = append(ids, k.ID)
			}
		}
	}
	count, dirs := 0, 0
	h := sha256.New()
	fmt.Fprintln(h, ids)
	for _, p := range targets {
		e = filepath.WalkDir(p, func(file string, d fs.DirEntry, err error) error {
			if err != nil {
				return err
			}
			info, e := d.Info()
			if e != nil {
				return e
			}
			if _, link := portablefs.Flags(info); link || strings.EqualFold(d.Name(), marker) {
				return errors.New("目录中含有链接或其他同步目录，无法删除")
			}
			if d.IsDir() {
				dirs++
			} else {
				count++
			}
			fmt.Fprintf(h, "%q %d %d %v\n", file, info.Size(), info.ModTime().UnixNano(), info.Mode())
			return nil
		})
		if e != nil {
			return nil, e
		}
	}
	fp := fmt.Sprintf("%x", h.Sum(nil))
	if req.Action == "inspect" {
		w.confirm = uuid.NewString()
		w.fingerprint = fp
		w.deadline = time.Now().Add(2 * time.Minute)
		return map[string]any{"token": w.confirm, "count": count, "folders": dirs, "name": filepath.Base(targets[0]), "extra": count - len(ids)}, nil
	}
	if req.Token == "" || req.Token != w.confirm || time.Now().After(w.deadline) || fp != w.fingerprint {
		return nil, errors.New("文件已变化或确认超时，请重新确认删除")
	}
	w.confirm = ""
	if err := w.check(); err != nil {
		return nil, err
	}
	defer w.signal()
	for i, p := range targets {
		if err := portablefs.Recycle(p); err != nil {
			return nil, fmt.Errorf("已移入 %d 项，其余操作停止。%w", i, err)
		}
	}
	if len(req.IDs) == 0 {
		w.dirs = slices.DeleteFunc(w.dirs, func(p string) bool { return p == req.Path || strings.HasPrefix(p, req.Path+"/") })
	}
	if err := w.removeIndex(ctx, ids); err != nil {
		return nil, fmt.Errorf("已移入回收站，知识库待重新同步。%w", err)
	}
	return map[string]int{"count": count}, nil
}
