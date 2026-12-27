//go:build !windows

package utils

import "net/url"

func localProviderProxy() *url.URL { return nil }
