package service

import (
	"context"
	"reflect"
	"strconv"
	"sync"
	"time"

	"github.com/Tencent/WeKnora/internal/types"
	"github.com/Tencent/WeKnora/internal/types/interfaces"
	"gorm.io/gorm"
)

// A single-user installation has one event stream. Only the generation is
// shared. Each subscriber still reads its own authorized workspace snapshot.
type workspaceEvents struct {
	mu      sync.Mutex
	seq     uint64
	changed chan struct{}
	done    chan struct{}
	pending bool
}

func newWorkspaceEvents() *workspaceEvents {
	return &workspaceEvents{changed: make(chan struct{}), done: make(chan struct{})}
}

// Batch bursts without postponing delivery indefinitely during a long import.
func (e *workspaceEvents) notify() {
	e.mu.Lock()
	defer e.mu.Unlock()
	if e.pending {
		return
	}
	e.pending = true
	time.AfterFunc(60*time.Millisecond, func() {
		e.mu.Lock()
		defer e.mu.Unlock()
		e.seq++
		close(e.changed)
		e.changed = make(chan struct{})
		e.pending = false
	})
}

func (e *workspaceEvents) listen(ctx context.Context, cursor string) (string, error) {
	e.mu.Lock()
	current, changed := strconv.FormatUint(e.seq, 10), e.changed
	e.mu.Unlock()
	if cursor == current {
		timer := time.NewTimer(20 * time.Second)
		defer timer.Stop()
		select {
		case <-ctx.Done():
			return "", ctx.Err()
		case <-e.done:
			return "", context.Canceled
		case <-changed:
		case <-timer.C: // Reconcile after a missed event or an external write.
		}
		e.mu.Lock()
		current = strconv.FormatUint(e.seq, 10)
		e.mu.Unlock()
	}
	// Capture before querying. Writes during the snapshot must wake the next request.
	return current, nil
}

// GORM mutates the callback registry in place. Register before the database
// is shared with background workers.
func RegisterWorkspaceEvents(db *gorm.DB) error {
	return db.Use(newWorkspaceEvents())
}

const workspacePlugin = "grandchive:workspace"

func (e *workspaceEvents) Name() string { return workspacePlugin }

func (e *workspaceEvents) Initialize(db *gorm.DB) error {
	onWrite := func(tx *gorm.DB) {
		if tx.Error == nil && tx.RowsAffected > 0 && tx.Statement.Schema != nil &&
			tx.Statement.Schema.ModelType == reflect.TypeOf(types.Knowledge{}) {
			e.notify()
		}
	}
	const after = "gorm:commit_or_rollback_transaction"
	if err := db.Callback().Create().After(after).Register(workspacePlugin, onWrite); err != nil {
		return err
	}
	if err := db.Callback().Update().After(after).Register(workspacePlugin, onWrite); err != nil {
		return err
	}
	return db.Callback().Delete().After(after).Register(workspacePlugin, onWrite)
}

// Release long polls before HTTP drain. Keep processing ordinary in-flight requests.
func StopWorkspaceNotifications(svc interfaces.KnowledgeService) {
	if s, ok := svc.(*knowledgeService); ok && s.workspace != nil {
		s.workspace.events.stop()
	}
}

func (e *workspaceEvents) stop() {
	e.mu.Lock()
	defer e.mu.Unlock()
	select {
	case <-e.done:
	default:
		close(e.done)
	}
}
