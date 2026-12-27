package handler

import (
	"crypto/rand"
	"encoding/base64"
	"fmt"
	"net"
	"net/http"
	"os"
	"strings"
	"sync"

	"github.com/gin-gonic/gin"

	"github.com/Tencent/WeKnora/internal/config"
	"github.com/Tencent/WeKnora/internal/handler/dto"
	"github.com/Tencent/WeKnora/internal/logger"
	"github.com/Tencent/WeKnora/internal/types"
)

// PortableSingleUser is an explicit opt-in by the Windows launcher. A normal
// Lite server and the native desktop bridge retain their own auth policies.
func PortableSingleUser() bool {
	return Edition == "lite" && os.Getenv("WEKNORA_PORTABLE_SINGLE_USER") == "1"
}

func PortableOrigin(cfg *config.Config) string {
	if cfg == nil || cfg.Server == nil || cfg.Server.Host != "127.0.0.1" || cfg.Server.Port < 1 || cfg.Server.Port > 65535 {
		panic("portable single-user mode requires a 127.0.0.1 listener")
	}
	return fmt.Sprintf("http://127.0.0.1:%d", cfg.Server.Port)
}

// PortableSession trusts the local machine, not other web origins. Use the
// socket address (never proxy headers) and require a same-origin JSON POST.
// All subsequent API calls still use ordinary WeKnora authorization.
func (h *AuthHandler) PortableSession() gin.HandlerFunc {
	origin := PortableOrigin(h.configInfo)
	var mu sync.Mutex
	return func(c *gin.Context) {
		r := c.Request
		peer, _, err := net.SplitHostPort(r.RemoteAddr)
		site := r.Header.Get("Sec-Fetch-Site")
		c.Header("Cache-Control", "no-store")
		if !PortableSingleUser() || err != nil || peer != "127.0.0.1" ||
			r.Method != http.MethodPost || "http://"+r.Host != origin || r.Header.Get("Origin") != origin ||
			(site != "" && site != "same-origin") || c.ContentType() != "application/json" ||
			r.Header.Get("X-WeKnora-Portable") != "1" {
			c.AbortWithStatus(http.StatusForbidden)
			return
		}

		// Two simultaneous first tabs must never create separate workspaces.
		mu.Lock()
		defer mu.Unlock()
		ctx := r.Context()
		failed := func(stage string, err error) {
			logger.Errorf(ctx, "Portable workspace: %s: %v", stage, err)
			c.AbortWithStatusJSON(http.StatusInternalServerError, gin.H{"success": false, "message": "本地工作区初始化失败，请检查 logs/Grandchive.log。"})
		}
		incompatible := func() {
			c.AbortWithStatusJSON(http.StatusConflict, gin.H{"success": false, "message": "此数据目录不符合单人模式。请用原版打开，多账号或多工作区数据不会自动合并。"})
		}
		users, more, err := h.userService.ListAllUsers(ctx, "", 0, 1)
		if err != nil {
			failed("read local workspace", err)
			return
		}
		if more || len(users) > 1 {
			incompatible()
			return
		}
		var user *types.User
		if len(users) == 0 {
			secret := make([]byte, 32)
			if _, err := rand.Read(secret); err != nil {
				failed("initialize workspace", err)
				return
			}
			user, err = h.userService.Register(ctx, &types.RegisterRequest{
				Username: "Local", Email: "admin@weknora.local",
				Password: base64.RawURLEncoding.EncodeToString(secret),
			})
			if err != nil {
				failed("create workspace", err)
				return
			}
		} else {
			user = users[0]
		}
		if user == nil || !user.IsActive || user.TenantID == 0 || user.IsSystemAdmin || user.CanAccessAllTenants {
			incompatible()
			return
		}
		tenant, err := h.tenantService.GetTenantByID(ctx, user.TenantID)
		if err != nil || tenant == nil {
			failed("load workspace", err)
			return
		}
		members := h.userService.BuildLoginMemberships(ctx, user, tenant)
		if len(members) != 1 || members[0].TenantID != user.TenantID || members[0].Role != types.TenantRoleOwner {
			incompatible()
			return
		}
		// Reuse a valid local session on refresh. Never trust a cached identity
		// from another portable installation served on the same loopback port.
		var access, refresh string
		if raw, ok := strings.CutPrefix(r.Header.Get("Authorization"), "Bearer "); ok {
			if who, tid, err := h.userService.ValidateToken(ctx, raw); err == nil && who != nil && who.ID == user.ID && tid == user.TenantID {
				access = raw
			}
		}
		if access == "" {
			access, refresh, err = h.userService.GenerateTokens(ctx, user)
			if err != nil {
				failed("start session", err)
				return
			}
		}
		c.JSON(http.StatusOK, dto.NewAuthLoginResponse(&types.LoginResponse{
			Success: true, User: user, ActiveTenant: tenant, Memberships: members,
			Token: access, RefreshToken: refresh,
		}))
	}
}
