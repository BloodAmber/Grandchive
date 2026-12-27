package service

import (
	"context"
	"crypto/md5"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"mime/multipart"
	"os"
	"path"
	"path/filepath"
	"strings"
	"time"

	"github.com/Tencent/WeKnora/internal/portablefs"
	"github.com/Tencent/WeKnora/internal/types"
	"github.com/Tencent/WeKnora/internal/utils"
)

type diskFile struct {
	rel, hash, identity string
	size, mtime         int64
}

func readDiskFile(full, rel string) (diskFile, error) {
	var d diskFile
	f, e := portablefs.OpenSnapshot(full)
	if e != nil {
		return d, e
	}
	defer f.Close()
	info, e := f.Stat()
	if e != nil {
		return d, e
	}
	if !info.Mode().IsRegular() || info.Size() > utils.GetMaxFileSize() {
		return d, fmt.Errorf("%s 不是常规文件或超过上传大小限制", rel)
	}
	h := md5.New() // match existing Knowledge.FileHash for change detection
	size, e := io.Copy(h, io.LimitReader(f, utils.GetMaxFileSize()+1))
	if e != nil {
		return d, e
	}
	after, e := f.Stat()
	if e != nil || size != info.Size() || !after.ModTime().Equal(info.ModTime()) {
		return d, fmt.Errorf("%s 仍在写入", rel)
	}
	return diskFile{rel, fmt.Sprintf("%x", h.Sum(nil)), portablefs.Identity(f), size, info.ModTime().UnixNano()}, nil
}

// Stream the same multipart input consumed by the normal parser pipeline.
// Large documents spill into the launcher's private cache/tmp directory.
func headerForFile(full string, d diskFile) (*multipart.FileHeader, func(), error) {
	f, e := portablefs.OpenSnapshot(full)
	if e != nil {
		return nil, nil, e
	}
	pr, pw := io.Pipe()
	writer := multipart.NewWriter(pw)
	boundary := writer.Boundary()
	go func() {
		defer f.Close()
		p, e := writer.CreateFormFile("file", path.Base(d.rel))
		if e == nil {
			_, e = io.Copy(p, io.LimitReader(f, d.size+1))
		}
		if e == nil {
			e = writer.Close()
		}
		pw.CloseWithError(e)
	}()
	defer pr.Close()
	form, e := multipart.NewReader(pr, boundary).ReadForm(2 << 20)
	if e != nil {
		return nil, nil, e
	}
	cleanup := func() { _ = form.RemoveAll() }
	files := form.File["file"]
	if len(files) != 1 || files[0].Size != d.size {
		cleanup()
		return nil, nil, errors.New("文件仍在写入，请稍后重试")
	}
	h, e := calculateFileHash(files[0])
	if e != nil || h != d.hash {
		cleanup()
		return nil, nil, errors.New("文件发生变化，请稍后再同步")
	}
	return files[0], cleanup, nil
}

func (w *workspace) ingest(ctx context.Context, d diskFile, k *types.Knowledge) (*types.Knowledge, error) {
	full, e := localPath(w.root(), d.rel, false)
	if e != nil {
		return nil, e
	}
	file, cleanup, e := headerForFile(full, d)
	if e != nil {
		return nil, e
	}
	defer cleanup()
	if err := ValidateJSONUploadContent(file.Filename, file); err != nil {
		return nil, err
	}
	if k != nil {
		return w.m.s.ReplaceKnowledgeFile(ctx, k.ID, file, path.Base(d.rel), nil)
	}
	return w.m.s.createKnowledgeFromFile(ctx, w.ID, file, nil, nil, d.rel, nil, types.ChannelWeb, nil, nil)
}
func (w *workspace) readTree(force bool) (map[string]diskFile, error) {
	files := map[string]diskFile{}
	dirs := []string{}
	root := w.root()
	var first error
	err := filepath.WalkDir(root, func(p string, entry fs.DirEntry, err error) error {
		if err != nil {
			return err
		}
		if p == root {
			return nil
		}
		if e := w.ctx.Err(); e != nil {
			return e
		}
		rel, e := filepath.Rel(root, p)
		if e != nil {
			return e
		}
		rel = filepath.ToSlash(rel)
		info, e := entry.Info()
		if e != nil {
			return e
		}
		hidden, link := portablefs.Flags(info)
		if link || hidden || strings.HasPrefix(entry.Name(), ".") || strings.HasPrefix(entry.Name(), "~$") {
			if entry.IsDir() {
				return filepath.SkipDir
			}
			return nil
		}
		if entry.IsDir() {
			if _, e := os.Lstat(filepath.Join(p, marker)); e == nil {
				return fmt.Errorf("目录 %s 包含另一同步根目录，已暂停", rel)
			} else if !errors.Is(e, os.ErrNotExist) {
				return e
			}
			if e := validRel(rel, true); e != nil {
				if first == nil {
					first = e
				}
				return filepath.SkipDir
			}
			dirs = append(dirs, rel)
			return nil
		}
		if !info.Mode().IsRegular() || !isValidFileType(entry.Name()) || IsVideoType(getFileType(entry.Name())) {
			return nil
		}
		if e := validRel(rel, false); e != nil {
			if first == nil {
				first = e
			}
			return nil
		}
		d, ok := w.cache[rel]
		if force || !ok || info.Size() != d.size || info.ModTime().UnixNano() != d.mtime {
			d, e = readDiskFile(p, rel)
			if e != nil {
				if first == nil {
					first = e
				}
				return nil
			}
		}
		files[rel] = d
		return nil
	})
	if err != nil {
		return nil, err
	}
	w.dirs = dirs
	w.cache = files
	return files, first
}

func (w *workspace) rows(ctx context.Context) ([]*types.Knowledge, error) {
	var rows []*types.Knowledge
	e := w.m.db.WithContext(ctx).Model(&types.Knowledge{}).
		Select("id", "knowledge_base_id", "file_name", "file_path", "file_hash", "folder_path", "title", "type", "parse_status", "source", "channel").
		Where("tenant_id=? AND knowledge_base_id=?", w.TenantID, w.ID).Order("id").Find(&rows).Error
	return rows, e
}

func (w *workspace) scan(force bool) error {
	if err := w.check(); err != nil {
		return err
	}
	ctx, err := w.workerContext()
	if err != nil {
		return err
	}
	files, issue := w.readTree(force)
	if files == nil {
		return issue
	}
	rows, err := w.rows(ctx)
	if err != nil {
		return err
	}
	var links []portableEntry
	if err = w.m.db.Where("kb_id=?", w.ID).Find(&links).Error; err != nil {
		return err
	}
	ids := map[string]string{}
	for _, l := range links {
		ids[l.ID] = l.Identity
	}
	byPath := map[string]*types.Knowledge{}
	byID := map[string]*types.Knowledge{}
	for _, k := range rows {
		if !isSource(k) {
			continue
		}
		rel := sourcePath(k)
		if _, ok := byPath[rel]; ok {
			return fmt.Errorf("知识库中有重名文件 %s", rel)
		}
		byPath[rel] = k
		byID[k.ID] = k
		if _, tracked := ids[k.ID]; !tracked {
			// A crash between saving the object and recording the binding, or an
			// older upload, must never turn into a delete on the next startup.
			if d, ok := files[rel]; ok {
				if d.hash != k.FileHash {
					return fmt.Errorf("检测到未关联的同名文件 %s，已停止同步", rel)
				}
			} else {
				if issue != nil {
					return issue
				}
				reader, _, e := w.m.s.GetKnowledgeFile(ctx, k.ID)
				if e != nil {
					return e
				}
				e = copySource(w.root(), rel, reader)
				reader.Close()
				if e != nil {
					return e
				}
				w.signal()
				continue
			}
		}
	}
	// Reserve unchanged paths first, so a copy with the same content is a new
	// document. NTFS identity survives moves. Fall back to unique content on
	// another volume or after unpacking the portable directory elsewhere.
	identity := map[string][]*types.Knowledge{}
	hashes := map[string][]*types.Knowledge{}
	missing := map[string]*types.Knowledge{}
	for rel, k := range byPath {
		if _, ok := files[rel]; ok {
			delete(w.missing, k.ID)
			continue
		}
		// An unreadable file (e.g. an open writer) still owns its path.
		// Preserve rename detection for unrelated files in the same batch.
		if issue != nil {
			if _, err := os.Lstat(filepath.Join(w.root(), filepath.FromSlash(rel))); !errors.Is(err, os.ErrNotExist) {
				continue
			}
		}
		if id, ok := ids[k.ID]; ok {
			missing[k.ID] = k
			if id != "" {
				identity[id] = append(identity[id], k)
			}
			hashes[k.FileHash] = append(hashes[k.FileHash], k)
		}
	}
	assignments := map[string]*types.Knowledge{}
	for rel, d := range files {
		if k := byPath[rel]; k != nil {
			assignments[rel] = k
			continue
		}
		if a := identity[d.identity]; len(a) == 1 && missing[a[0].ID] != nil {
			assignments[rel] = a[0]
			delete(missing, a[0].ID)
		}
	}
	for rel, d := range files {
		if assignments[rel] == nil {
			if a := hashes[d.hash]; len(a) == 1 && missing[a[0].ID] != nil {
				assignments[rel] = a[0]
				delete(missing, a[0].ID)
			}
		}
	}
	for rel, d := range files {
		if err := ctx.Err(); err != nil {
			return err
		}
		k := assignments[rel]
		if k != nil {
			delete(w.missing, k.ID)
			if sourcePath(k) != rel {
				if err = w.relabel(ctx, k, rel); err != nil {
					return err
				}
			}
		}
		if k == nil || k.FileHash != d.hash {
			if err = w.check(); err != nil {
				return err
			}
			k, err = w.ingest(ctx, d, k)
			if err != nil {
				if issue == nil {
					issue = fmt.Errorf("%s 同步失败，%w", rel, err)
				}
				continue
			}
		}
		if id, ok := ids[k.ID]; !ok || id != d.identity {
			if err = w.m.db.Save(&portableEntry{ID: k.ID, KBID: w.ID, Identity: d.identity}).Error; err != nil {
				return err
			}
		}
	}
	for id := range w.missing {
		if missing[id] == nil {
			delete(w.missing, id)
		}
	}
	if issue != nil {
		return issue
	} // never infer removals from an incomplete inventory
	var remove []string
	for id, k := range missing {
		p, e := localPath(w.root(), sourcePath(k), false)
		if e != nil {
			return e
		}
		if _, e = os.Lstat(p); !errors.Is(e, os.ErrNotExist) {
			return fmt.Errorf("请检查 %s 的属性或占用状态", sourcePath(k))
		}
		// Explorer and Office may replace a file via a transient remove/create.
		if since, ok := w.missing[id]; !ok {
			w.missing[id] = time.Now()
		} else if time.Since(since) >= 2*time.Second {
			remove = append(remove, id)
		}
	}
	if len(remove) > 0 {
		if err = w.check(); err != nil {
			return err
		}
		if err = w.removeIndex(ctx, remove); err != nil {
			return err
		}
	}
	for id := range ids {
		if byID[id] == nil {
			w.m.db.Delete(&portableEntry{}, "id=?", id)
		}
	}
	return nil
}
func (w *workspace) removeIndex(ctx context.Context, ids []string) error {
	if len(ids) == 0 {
		return nil
	}
	if err := w.m.s.DeleteKnowledgeList(context.WithValue(ctx, workspaceOperation{}, true), ids); err != nil {
		return err
	}
	for _, id := range ids {
		delete(w.missing, id)
	}
	return w.m.db.Delete(&portableEntry{}, "id IN ? AND kb_id=?", ids, w.ID).Error
}
func (w *workspace) relabel(ctx context.Context, k *types.Knowledge, rel string) error {
	folder, name := types.SplitKnowledgeRelativePath(rel)
	cols := map[string]any{"folder_path": folder, "file_name": name, "file_type": getFileType(name)}
	if k.Title == k.FileName {
		cols["title"] = name
	}
	if e := w.m.s.repo.UpdateKnowledgeColumns(ctx, k.ID, cols); e != nil {
		return e
	}
	k.FolderPath = folder
	k.FileName = name
	return nil
}
