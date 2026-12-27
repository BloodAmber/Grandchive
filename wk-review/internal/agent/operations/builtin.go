package operations

import (
	"os"
	"slices"
	"strings"
	"sync"

	docs "github.com/Tencent/WeKnora/docs"
)

var (
	builtinOnce    sync.Once
	builtinCatalog *Catalog
	builtinErr     error
)

// Builtin returns the catalog compiled from the Swagger document embedded in
// the binary: every operation annotated with x-agent. It panics on an invalid
// declaration, which tests catch before release.
func Builtin() *Catalog {
	builtinOnce.Do(func() {
		var ops []Operation
		ops, builtinErr = FromSpec([]byte(docs.SwaggerInfo.ReadDoc()))
		if builtinErr == nil {
			// Keep the agent catalog aligned with the portable router. These
			// endpoints are intentionally absent in a personal workspace.
			if os.Getenv("WEKNORA_PORTABLE_SINGLE_USER") == "1" {
				ops = slices.DeleteFunc(ops, func(op Operation) bool {
					return strings.HasPrefix(op.Route, "/api/v1/system/admin/") ||
						op.Route == "/api/v1/tenants/current/members"
				})
			}
			builtinCatalog, builtinErr = NewCatalog(ops...)
		}
	})
	if builtinErr != nil {
		panic(builtinErr)
	}
	return builtinCatalog
}
