package main

import (
	"net/http"
	"testing"
	"time"
)

func TestIdleTimeoutAboveGateway(t *testing.T) {
	const gatewayIdle = 60 * time.Second
	if got := newServer(":0", http.NotFoundHandler()).IdleTimeout; got <= gatewayIdle {
		t.Errorf("newServer().IdleTimeout = %v, want > %v (Cilium proxy-idle-timeout-seconds, the Gateway Envoy's upstream idle timeout)", got, gatewayIdle)
	}
}
