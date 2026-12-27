package utils

import (
	"net"
	"net/url"
	"strconv"
	"strings"

	"golang.org/x/sys/windows/registry"
)

// Only the current user's enabled, static loopback HTTP proxy. Don't
// evaluate scripts, import credentials or persist any machine settings.
func localProviderProxy() *url.URL {
	k, err := registry.OpenKey(registry.CURRENT_USER, `Software\Microsoft\Windows\CurrentVersion\Internet Settings`, registry.QUERY_VALUE)
	if err != nil {
		return nil
	}
	defer k.Close()
	on, _, err := k.GetIntegerValue("ProxyEnable")
	if err != nil || on != 1 {
		return nil
	}
	value, _, err := k.GetStringValue("ProxyServer")
	if err != nil {
		return nil
	}
	for _, part := range strings.Split(value, ";") {
		p := strings.TrimSpace(part)
		if proto, target, found := strings.Cut(p, "="); found {
			if !strings.EqualFold(proto, "https") {
				continue
			}
			p = target
		}
		host, port, err := net.SplitHostPort(strings.TrimPrefix(p, "http://"))
		if err != nil || (host != "127.0.0.1" && !strings.EqualFold(host, "localhost")) {
			continue
		}
		n, err := strconv.Atoi(port)
		if err != nil || n < 1 || n > 65535 {
			continue
		}
		return &url.URL{Scheme: "http", Host: net.JoinHostPort("127.0.0.1", strconv.Itoa(n))}
	}
	return nil
}
