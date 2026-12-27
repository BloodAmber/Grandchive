package service

import (
	"context"
	"errors"
	"fmt"
	"io"
	"os"
	"path"
	"path/filepath"
	"strings"
	"sync"
	"time"

	"github.com/Tencent/WeKnora/internal/application/access"
	"github.com/Tencent/WeKnora/internal/logger"
	"github.com/Tencent/WeKnora/internal/portablefs"
	"github.com/Tencent/WeKnora/internal/types"
	"github.com/Tencent/WeKnora/internal/types/interfaces"
	"github.com/Tencent/WeKnora/internal/utils"
	"github.com/google/uuid"
	"gorm.io/gorm"
)

// The source tree is user data. The existing storage engine still owns the
// parser's snapshots. Never pass a workspace path to storage cleanup.
type portableFolder struct {
	ID       string `gorm:"primaryKey"`
	TenantID uint64
	Root     string
	Token    string
}
type portableEntry struct {
	ID       string `gorm:"primaryKey"`
	KBID     string `gorm:"index"`
	Identity string
}
type workspaceManager struct {
	s        *knowledgeService
	db       *gorm.DB
	ctx      context.Context
	bindings sync.Map
	bindMu   sync.Mutex
	workers  sync.WaitGroup
	events   *workspaceEvents
}
type workspace struct {
	portableFolder
	m           *workspaceManager
	mu          sync.Mutex
	ctx         context.Context
	cancel      context.CancelFunc
	dirty       chan struct{}
	dirs        []string
	issue       string
	last        time.Time
	cache       map[string]diskFile
	missing     map[string]time.Time
	writing     bool
	confirm     string
	fingerprint string
	deadline    time.Time
}

type workspaceOperation struct{}

const marker = ".weknora-sync"

func StartPortableWorkspaces(svc interfaces.KnowledgeService, db *gorm.DB, cleaner interfaces.ResourceCleaner) error {
	s := svc.(*knowledgeService)
	if err := db.AutoMigrate(&portableFolder{}, &portableEntry{}); err != nil {
		return err
	}
	var roots []portableFolder
	if err := db.Find(&roots).Error; err != nil {
		return err
	}
	events, ok := db.Plugins[workspacePlugin].(*workspaceEvents)
	if !ok {
		return errors.New("missing workspace database callbacks")
	}
	ctx, cancel := context.WithCancel(context.Background())
	m := &workspaceManager{s: s, db: db, ctx: ctx, events: events}
	s.workspace = m
	s.kbService.(*knowledgeBaseService).workspace = m
	for _, r := range roots {
		m.start(r)
	}
	cleaner.RegisterWithName("portable workspace", func() error { events.stop(); cancel(); m.workers.Wait(); return nil })
	return nil
}

func (m *workspaceManager) get(id string) *workspace {
	if m == nil {
		return nil
	}
	v, _ := m.bindings.Load(id)
	w, _ := v.(*workspace)
	return w
}

func (m *workspaceManager) start(r portableFolder) *workspace {
	ctx, cancel := context.WithCancel(m.ctx)
	w := &workspace{portableFolder: r, m: m, ctx: ctx, cancel: cancel, dirty: make(chan struct{}, 1), missing: map[string]time.Time{}}
	m.bindings.Store(r.ID, w)
	m.workers.Add(2)
	go func() { defer m.workers.Done(); portablefs.Watch(ctx, w.root(), w.signal) }()
	go func() {
		defer m.workers.Done()
		tick := time.NewTicker(45 * time.Second)
		defer tick.Stop()
		delay := time.NewTimer(0)
		defer delay.Stop()
		var firstChange time.Time
		retryBusy := 150 * time.Millisecond
		for {
			select {
			case <-ctx.Done():
				return
			case <-tick.C:
				delay.Reset(0)
			case <-w.dirty:
				if firstChange.IsZero() {
					firstChange = time.Now()
				}
				delay.Reset(min(90*time.Millisecond, 450*time.Millisecond-time.Since(firstChange)))
				retryBusy = 150 * time.Millisecond
			case <-delay.C:
				firstChange = time.Time{}
				w.mu.Lock()
				if ctx.Err() == nil {
					w.reconcile(false)
				}
				writing, retry := w.writing, len(w.missing) > 0 && w.issue == ""
				w.mu.Unlock()
				if writing {
					delay.Reset(retryBusy)
					retryBusy = min(3*time.Second, 2*retryBusy)
				} else if retry {
					delay.Reset(2500 * time.Millisecond)
				}
			}
		}
	}()
	return w
}
func (w *workspace) signal() {
	select {
	case w.dirty <- struct{}{}:
	default:
	}
}

func (m *workspaceManager) forget(id string) {
	if m == nil {
		return
	}
	m.bindMu.Lock()
	defer m.bindMu.Unlock()
	if w := m.get(id); w != nil {
		w.cancel()
		w.mu.Lock()
		defer w.mu.Unlock()
		m.bindings.Delete(id)
		m.db.Delete(&portableFolder{}, "id = ?", id)
		m.db.Delete(&portableEntry{}, "kb_id = ?", id)
	}
}
func (w *workspace) root() string { a, _ := filepath.Abs(w.Root); return a }
func (w *workspace) check() error {
	if w.ctx.Err() != nil {
		return errors.New("同步设置已变化，请刷新")
	}
	root := w.root()
	if !safeRoot(root) {
		return errors.New("同步已暂停，目录不可用或路径发生了变化。请恢复原目录后立即同步")
	}
	name := filepath.Join(root, marker)
	fi, err := os.Lstat(name)
	if err == nil && fi.Mode().IsRegular() && fi.Size() == int64(len(w.Token)) {
		if _, link := portablefs.Flags(fi); !link {
			if data, e := os.ReadFile(name); e == nil && string(data) == w.Token {
				return nil
			}
		}
	}
	return errors.New("同步已暂停，未找到匹配的目录标记。请恢复原目录及 .weknora-sync")
}
func safeRoot(root string) bool {
	if len(filepath.VolumeName(root)) != 2 || !filepath.IsAbs(root) || filepath.Dir(root) == root {
		return false
	}
	for p := root; filepath.Dir(p) != p; p = filepath.Dir(p) {
		fi, e := os.Lstat(p)
		if e != nil || !fi.IsDir() {
			return false
		}
		if _, link := portablefs.Flags(fi); link {
			return false
		}
	}
	return true
}
func validRel(rel string, dir bool) error {
	folder, name := types.SplitKnowledgeRelativePath(rel)
	if dir {
		folder = rel
	}
	ok := rel != "" && filepath.IsLocal(rel) && !strings.ContainsAny(rel, "\\:*?\"<>|") && types.NormalizeKnowledgeFolderPath(folder) == folder
	if !dir {
		ok = ok && name != "" && path.Join(folder, name) == rel && isValidFileType(name) && !IsVideoType(getFileType(name))
	}
	for _, p := range strings.Split(rel, "/") {
		clean, valid := utils.ValidateInput(p)
		if !valid || clean != p || !filepath.IsLocal(p) || strings.HasPrefix(p, ".") || strings.HasPrefix(p, "~$") || strings.HasSuffix(p, ".") || p == "" {
			ok = false
		}
	}
	if !ok {
		return fmt.Errorf("不支持的路径、名称或文件类型 %q", rel)
	}
	return nil
}

// Reject junctions, symlinks and hidden components, including intermediate
// directories, before any filesystem operation. Never normalize traversal.
func localPath(root, rel string, dir bool) (string, error) {
	if err := validRel(rel, dir); err != nil {
		return "", err
	}
	p := root
	for _, c := range strings.Split(rel, "/") {
		p = filepath.Join(p, c)
		fi, err := os.Lstat(p)
		if errors.Is(err, os.ErrNotExist) {
			continue
		}
		if err != nil {
			return "", err
		}
		if skip, link := portablefs.Flags(fi); link || skip {
			return "", fmt.Errorf("不操作隐藏项目或链接 %s", rel)
		}
	}
	return p, nil
}
func under(a, b string) bool {
	a, b = strings.ToLower(filepath.Clean(a)), strings.ToLower(filepath.Clean(b))
	return a == b || strings.HasPrefix(b, a+string(filepath.Separator))
}
func sourcePath(k *types.Knowledge) string {
	if k.FolderPath == "" {
		return k.FileName
	}
	return k.FolderPath + "/" + k.FileName
}
func copySource(root, rel string, r io.Reader) error {
	dst, e := localPath(root, rel, false)
	if e != nil {
		return e
	}
	dir := filepath.Dir(dst)
	if e = os.MkdirAll(dir, 0700); e != nil {
		return e
	}
	tmp, e := os.CreateTemp(dir, ".weknora-part-*")
	if e != nil {
		return e
	}
	published := false
	defer func() {
		if !published {
			_ = os.Remove(tmp.Name())
		}
	}() // only our unpublished staging file
	_, e = io.Copy(tmp, r)
	if err := tmp.Close(); e == nil {
		e = err
	}
	if e != nil {
		return e
	}
	if err := portablefs.Move(tmp.Name(), dst); err != nil {
		return fmt.Errorf("写入 %s 失败，可能有同名文件或文件被占用，未覆盖原件。%w", rel, err)
	}
	published = true
	return nil
}

func (m *workspaceManager) bind(ctx context.Context, kb *types.KnowledgeBase, chosen string) (*workspace, error) {
	m.bindMu.Lock()
	defer m.bindMu.Unlock()
	old := m.get(kb.ID)
	if old != nil {
		old.mu.Lock()
		defer old.mu.Unlock()
		if chosen == "" {
			return old, nil
		}
		if err := old.check(); err != nil {
			// A missing root may be reconnected only by presenting the
			// original marker, never by treating a new empty disk as a mirror.
			moved := old.portableFolder
			moved.Root = chosen
			candidate := &workspace{portableFolder: moved, ctx: m.ctx}
			if candidate.check() != nil {
				return nil, errors.New("原目录不可用。请选择包含原 .weknora-sync 标记的文件夹，或恢复原目录")
			}
			app, _ := os.Getwd()
			conflict := under(app, chosen) || under(chosen, app)
			m.bindings.Range(func(_, v any) bool {
				other := v.(*workspace)
				if other != old && (under(chosen, other.root()) || under(other.root(), chosen)) {
					conflict = true
				}
				return !conflict
			})
			if conflict {
				return nil, errors.New("此目录与程序或另一同步目录重叠")
			}
			if e := m.db.Save(&moved).Error; e != nil {
				return nil, e
			}
			old.cancel()
			return m.start(moved), nil
		}
		if err := old.reconcile(true); err != nil {
			return nil, err
		}
		if len(old.missing) > 0 {
			return nil, errors.New("还有文件变更待确认，请稍后再试")
		}
	}
	root := chosen
	if root == "" {
		name := strings.Map(func(c rune) rune {
			if c < 32 || strings.ContainsRune("\\/:*?\"<>|", c) {
				return '_'
			}
			return c
		}, kb.Name)
		name = strings.Trim(name, ". ")
		if !filepath.IsLocal(name) || name == "" {
			name = "知识库"
		}
		parent := filepath.Join("data", "workspace")
		if e := os.MkdirAll(parent, 0700); e != nil {
			return nil, e
		}
		base, _ := filepath.Abs(parent)
		if !safeRoot(base) {
			return nil, errors.New("便携包目录不可用")
		}
		root = filepath.Join(parent, name)
		for i := 2; ; i++ {
			err := os.Mkdir(root, 0700)
			if err == nil {
				break
			}
			if !errors.Is(err, os.ErrExist) {
				return nil, err
			}
			root = filepath.Join(parent, fmt.Sprintf("%s (%d)", name, i))
		}
	} else {
		app, _ := os.Getwd()
		conflict := under(app, root) || under(root, app) || !safeRoot(root)
		m.bindings.Range(func(_, v any) bool {
			other := v.(*workspace).root()
			conflict = conflict || under(root, other) || under(other, root)
			return !conflict
		})
		if conflict {
			return nil, errors.New("请选择独立的本地文件夹，不能选择盘符根目录、链接、程序目录或已同步目录及其父子目录")
		}
	}
	r := portableFolder{ID: kb.ID, TenantID: kb.TenantID, Root: root, Token: uuid.NewString()}
	abs, _ := filepath.Abs(root)
	mark := filepath.Join(abs, marker)
	if _, e := os.Lstat(mark); !errors.Is(e, os.ErrNotExist) {
		return nil, errors.New("此目录已有同步标记或无法访问，请选择其他目录")
	}
	rows, err := m.s.repo.ListKnowledgeByKnowledgeBaseID(ctx, kb.TenantID, kb.ID)
	if err != nil {
		return nil, err
	}
	var export []*types.Knowledge
	seen := map[string]bool{}
	for _, k := range rows {
		if !isSource(k) {
			continue
		}
		rel := sourcePath(k)
		dest, e := localPath(abs, rel, false)
		if e != nil {
			return nil, e
		}
		key := strings.ToLower(rel)
		if seen[key] {
			return nil, fmt.Errorf("库中有重名文件，请先整理 %s", rel)
		}
		seen[key] = true
		if _, e := os.Lstat(dest); e == nil {
			df, e := readDiskFile(dest, rel)
			if e != nil || df.hash != k.FileHash {
				return nil, fmt.Errorf("目标已有不同内容的文件 %s，已停止，未覆盖", rel)
			}
		} else if !errors.Is(e, os.ErrNotExist) {
			return nil, e
		} else {
			export = append(export, k)
		}
	}
	for _, k := range export {
		file, _, e := m.s.GetKnowledgeFile(ctx, k.ID)
		if e != nil {
			return nil, e
		}
		e = copySource(abs, sourcePath(k), file)
		file.Close()
		if e != nil {
			return nil, e
		}
	}
	if old != nil {
		for _, dir := range old.dirs {
			p, e := localPath(abs, dir, true)
			if e != nil {
				return nil, e
			}
			if e = os.MkdirAll(p, 0700); e != nil {
				return nil, e
			}
		}
	}
	f, e := os.OpenFile(mark, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
	if e != nil {
		return nil, e
	}
	_, e = f.WriteString(r.Token)
	if ce := f.Close(); e == nil {
		e = ce
	}
	if e != nil {
		return nil, e
	}
	portablefs.MarkHidden(mark)
	if err = m.db.Transaction(func(tx *gorm.DB) error {
		if e := tx.Save(&r).Error; e != nil {
			return e
		}
		for _, k := range rows {
			if isSource(k) {
				if e := tx.Save(&portableEntry{ID: k.ID, KBID: kb.ID}).Error; e != nil {
					return e
				}
			}
		}
		return nil
	}); err != nil {
		return nil, err
	}
	if old != nil {
		old.cancel()
	}
	return m.start(r), nil
}

func isSource(k *types.Knowledge) bool {
	return k.Type == "file" && k.FilePath != "" && (k.Channel == "" || k.Channel == types.ChannelWeb) && k.Source == ""
}

func (w *workspace) workerContext() (context.Context, error) {
	ctx := w.ctx
	tenant, err := w.m.s.tenantRepo.GetTenantByID(ctx, w.TenantID)
	if err != nil {
		return nil, err
	}
	ctx = context.WithValue(ctx, types.TenantIDContextKey, tenant.ID)
	ctx = context.WithValue(ctx, types.TenantInfoContextKey, tenant)
	kb, err := w.m.s.kbService.GetKnowledgeBaseByID(ctx, w.ID)
	if err != nil {
		return nil, err
	}
	var members []types.TenantMember
	if err := w.m.db.WithContext(ctx).Limit(2).Find(&members).Error; err != nil {
		return nil, err
	}
	if len(members) != 1 || members[0].TenantID != tenant.ID || members[0].Role != types.TenantRoleOwner || members[0].Status != "active" ||
		kb.TenantID != tenant.ID || kb.ID != w.ID || kb.Type != types.KnowledgeBaseTypeDocument || (kb.CreatorID != "" && kb.CreatorID != members[0].UserID) {
		return nil, errors.New("知识库信息不匹配，已停止同步")
	}
	ctx = types.TaskInitiator{UserID: members[0].UserID, Role: members[0].Role}.Apply(ctx)
	return access.WithKBTaskWrite(context.WithValue(ctx, workspaceOperation{}, true), kb, w.TenantID)
}
func (w *workspace) reconcile(force bool) error {
	defer w.m.events.notify()
	err := w.scan(force)
	w.writing = portablefs.WriterBusy(err)
	issue := ""
	// A writer may pause for seconds. Do not report a permanent failure.
	if err == nil {
		w.last = time.Now()
	} else if !w.writing {
		issue = err.Error()
		if issue != w.issue {
			logger.Warnf(w.ctx, "Workspace %s: %v", w.ID, err)
		}
	}
	w.issue = issue
	return err
}
