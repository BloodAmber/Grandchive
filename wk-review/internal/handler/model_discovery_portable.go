package handler

import (
	"encoding/json"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"strings"
	"time"
	"unicode"

	"github.com/Tencent/WeKnora/internal/types"
	"github.com/Tencent/WeKnora/internal/utils"
	"github.com/gin-gonic/gin"
)

// PortableModelDiscovery uses only the new draft's credentials. Never read a
// saved model's API key or pass upstream error bodies back to the browser.
func PortableModelDiscovery(origin string) gin.HandlerFunc {
	client := utils.NewModelProviderClient(utils.SSRFSafeHTTPClientConfig{
		Timeout: 15 * time.Second, SameOriginRedirectsOnly: true, MaxRedirects: 0, DisableKeepAlives: true,
	}, nil)
	return func(c *gin.Context) {
		r := c.Request
		peer, _, err := net.SplitHostPort(r.RemoteAddr)
		site := r.Header.Get("Sec-Fetch-Site")
		c.Header("Cache-Control", "no-store")
		if !PortableSingleUser() || err != nil || peer != "127.0.0.1" || "http://"+r.Host != origin ||
			r.Header.Get("Origin") != origin || (site != "" && site != "same-origin") ||
			c.ContentType() != "application/json" || r.Header.Get("X-WeKnora-Portable") != "1" ||
			r.Header.Get("X-API-Key") != "" || types.CallerFromContext(r.Context()).UserID == "" {
			c.AbortWithStatus(http.StatusForbidden)
			return
		}
		fail := func(message string) {
			c.JSON(http.StatusOK, gin.H{"success": false, "message": message})
		}
		var form struct {
			BaseURL string `json:"base_url"`
			Key     string `json:"api_key"`
		}
		r.Body = http.MaxBytesReader(c.Writer, r.Body, 32<<10)
		if c.ShouldBindJSON(&form) != nil {
			fail("请检查接口地址和 API Key。")
			return
		}
		base := strings.TrimRight(strings.TrimSpace(form.BaseURL), "/")
		key := strings.TrimSpace(form.Key)
		u, err := url.Parse(base)
		if err != nil || len(base) > 2048 || u.Hostname() == "" || u.User != nil || u.Fragment != "" ||
			u.RawQuery != "" || u.ForceQuery || (u.Scheme != "http" && u.Scheme != "https") || strings.ContainsAny(key, "\r\n") {
			fail("请填写完整的接口地址，API Key 单独填写。")
			return
		}
		if err := utils.ValidateModelProviderURL(base); err != nil {
			fail("无法使用此地址。请检查域名和网络，公网接口请使用 HTTPS。")
			return
		}
		req, err := http.NewRequestWithContext(r.Context(), http.MethodGet, base+"/models", nil)
		if err != nil {
			fail("接口地址无效。")
			return
		}
		req.Header.Set("Accept", "application/json")
		if key != "" {
			req.Header.Set("Authorization", "Bearer "+key)
		}
		resp, err := client.Do(req)
		if err != nil {
			fail("连接失败或超时，请检查网络和地址。")
			return
		}
		defer resp.Body.Close()
		switch resp.StatusCode {
		case http.StatusOK:
		case http.StatusUnauthorized, http.StatusForbidden:
			fail("鉴权失败，请检查 API Key 和访问权限。")
			return
		case http.StatusNotFound, http.StatusMethodNotAllowed:
			fail("接口未提供模型列表，请核对地址或手动填写模型 ID。")
			return
		case http.StatusTooManyRequests:
			fail("请求过于频繁，请稍后重试。")
			return
		default:
			fail(fmt.Sprintf("获取模型失败（HTTP %d），请核对接口地址。", resp.StatusCode))
			return
		}
		const limit = 8 << 20
		body, err := io.ReadAll(io.LimitReader(resp.Body, limit+1))
		if err != nil || len(body) > limit {
			fail("模型列表过大或读取失败，请手动填写模型 ID。")
			return
		}
		ids := portableModelIDs(body, key)
		if len(ids) == 0 {
			fail("未找到可用模型，请检查权限或手动填写模型 ID。")
			return
		}
		c.JSON(http.StatusOK, gin.H{"success": true, "data": ids})
	}
}

func portableModelIDs(body []byte, key string) []string {
	var result struct{ Data, Models []json.RawMessage }
	var rows []json.RawMessage
	if json.Unmarshal(body, &result) == nil {
		rows = result.Data
		if len(rows) == 0 {
			rows = result.Models
		}
	} else if json.Unmarshal(body, &rows) != nil {
		return nil
	}
	var ids []string
	seen := make(map[string]bool)
	for _, raw := range rows {
		var row struct{ ID string }
		if json.Unmarshal(raw, &row) != nil && json.Unmarshal(raw, &row.ID) != nil {
			continue
		}
		id := strings.TrimSpace(row.ID)
		if id == "" || len([]rune(id)) > 100 || seen[id] || strings.IndexFunc(id, unicode.IsControl) >= 0 ||
			id == key || (len(key) >= 8 && strings.Contains(id, key)) {
			continue
		}
		seen[id] = true
		ids = append(ids, id)
		if len(ids) >= 10000 {
			break
		}
	}
	return ids
}
