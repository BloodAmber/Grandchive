package utils

import (
	"context"
	"errors"
	"fmt"
	"net"
	"net/http"
	"net/url"
	"os"
	"time"
)

// This policy applies to dedicated model clients only. File import, tools,
// images and web fetches keep the deployment's normal outbound policy.
func portableProviderHTTPS() bool {
	return os.Getenv("WEKNORA_PORTABLE_SINGLE_USER") == "1" &&
		os.Getenv("WEKNORA_PORTABLE_MODEL_HTTPS") == "true" && SSRFWhitelistOnlyEnabled()
}

func ValidateModelProviderURL(raw string) error {
	if raw == "" || !portableProviderHTTPS() {
		return ValidateURLForSSRF(raw)
	}
	u, err := url.Parse(raw)
	if err != nil || u.Hostname() == "" || u.User != nil || u.Opaque != "" {
		return errors.New("invalid model provider URL")
	}
	if IsSSRFWhitelisted(u.Hostname()) {
		return ValidateURLForSSRF(raw)
	}
	if u.Scheme != "https" {
		return errors.New("公网模型服务请使用 HTTPS 地址")
	}
	_, err = publicProviderRoute(raw)
	return err
}

// Some desktop DNS proxies map public hostnames into the RFC 2544 range.
// Never dial such an answer. Only use the original HTTPS hostname through
// a configured loopback CONNECT proxy, with normal TLS verification.
func publicProviderRoute(raw string) (*url.URL, error) {
	var proxy *url.URL
	safe, reason := validateOutboundURL(raw, func(ip net.IP) bool {
		v := ip.To4()
		if v == nil || v[0] != 198 || (v[1] != 18 && v[1] != 19) {
			return false
		}
		if proxy == nil {
			proxy = localProviderProxy()
		}
		return proxy != nil
	})
	if !safe {
		return nil, fmt.Errorf("model provider URL rejected: %s", reason)
	}
	return proxy, nil
}

// Keep public provider connections separate from both the local pool and
// the whitelist-only validation cache. No redirects, including key-bearing GETs.
var publicProviderTransport = &http.Transport{
	TLSHandshakeTimeout: 10 * time.Second,
	IdleConnTimeout:     90 * time.Second,
	MaxIdleConnsPerHost: 5,
	DialContext: func(ctx context.Context, network, address string) (net.Conn, error) {
		host, port, err := net.SplitHostPort(address)
		if err != nil {
			return nil, err
		}
		return dialValidatedPublicHost(ctx, network, host, port)
	},
}

type providerTransport struct{ local http.RoundTripper }

func (t providerTransport) RoundTrip(req *http.Request) (*http.Response, error) {
	if !portableProviderHTTPS() || IsSSRFWhitelisted(req.URL.Hostname()) {
		return t.local.RoundTrip(req)
	}
	if req.URL.Scheme != "https" || req.URL.User != nil {
		return nil, errors.New("expected HTTPS model URL")
	}
	proxy, err := publicProviderRoute(req.URL.String())
	if err != nil {
		return nil, err
	}
	if proxy != nil {
		tr := &http.Transport{
			Proxy:               http.ProxyURL(proxy),
			DisableKeepAlives:   true,
			TLSHandshakeTimeout: 10 * time.Second,
			DialContext: func(ctx context.Context, network, addr string) (net.Conn, error) {
				if addr != proxy.Host {
					return nil, errors.New("unexpected model proxy destination")
				}
				return (&net.Dialer{Timeout: OutboundDialTimeout()}).DialContext(ctx, network, addr)
			},
		}
		return tr.RoundTrip(req)
	}
	return publicProviderTransport.RoundTrip(req)
}

// The launcher sets SINGLE_USER before process startup. The model HTTPS
// setting itself is loaded later, so evaluate it on every request.
func NewModelProviderClient(cfg SSRFSafeHTTPClientConfig, base http.RoundTripper) *http.Client {
	client := NewSSRFSafeHTTPClientWithTransport(cfg, base)
	if os.Getenv("WEKNORA_PORTABLE_SINGLE_USER") == "1" {
		client.Transport = providerTransport{local: client.Transport}
		client.CheckRedirect = func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }
	}
	return client
}
