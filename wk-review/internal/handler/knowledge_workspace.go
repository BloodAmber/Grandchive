package handler

import (
	"github.com/Tencent/WeKnora/internal/application/service"
	"github.com/Tencent/WeKnora/internal/types"
	"github.com/gin-gonic/gin"
	"net"
	"net/http"
)

func (h *KnowledgeHandler) PortableWorkspaceEnabled() bool { return PortableSingleUser() }
func (h *KnowledgeHandler) PortableWorkspace(c *gin.Context) {
	r := c.Request
	peer, _, err := net.SplitHostPort(r.RemoteAddr)
	origin := PortableOrigin(h.cfg)
	site := r.Header.Get("Sec-Fetch-Site")
	c.Header("Cache-Control", "no-store")
	if !PortableSingleUser() || err != nil || peer != "127.0.0.1" || "http://"+r.Host != origin || r.Header.Get("Origin") != origin ||
		(site != "" && site != "same-origin") || c.ContentType() != "application/json" || r.Header.Get("X-WeKnora-Portable") != "1" || r.Header.Get("X-API-Key") != "" {
		c.AbortWithStatus(http.StatusForbidden)
		return
	}
	ctx := r.Context()
	kb, err := h.kbService.GetKnowledgeBaseByID(ctx, c.Param("id"))
	if err != nil || kb == nil || kb.TenantID != types.CallerFromContext(ctx).TenantID || types.CallerFromContext(ctx).UserID == "" {
		c.AbortWithStatus(http.StatusForbidden)
		return
	}
	var req service.WorkspaceRequest
	if c.ShouldBindJSON(&req) != nil {
		c.AbortWithStatus(http.StatusBadRequest)
		return
	}
	data, err := service.WorkspaceAction(ctx, h.kgService, kb, req)
	if err != nil {
		c.JSON(http.StatusOK, gin.H{"success": false, "message": err.Error()})
		return
	}
	c.JSON(http.StatusOK, gin.H{"success": true, "data": data})
}
