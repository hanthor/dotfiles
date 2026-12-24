package main

import (
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
	"time"
)

// A fake `bw` records its argv and the BW_SESSION it sees, then prints a value.
// It proves where the session travels without needing a logged-in vault.
func TestBwGetKeepsSessionOutOfArgv(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("fake bw is a POSIX shell script")
	}
	dir := t.TempDir()
	bin := filepath.Join(dir, "bw")
	script := fmt.Sprintf("#!/bin/sh\nprintf '%%s\\n' \"$@\" > '%[1]s/argv'\nprintf '%%s' \"$BW_SESSION\" > '%[1]s/env'\nprintf 'secret-value'\n", dir)
	if err := os.WriteFile(bin, []byte(script), 0o700); err != nil {
		t.Fatal(err)
	}

	s := newBwSource(policy{}, bin, 5*time.Second)
	s.session = "tok-SESSION-123"
	val, err := s.fetch(secretRef{Name: "kube", Item: "sm-kube"})
	if err != nil {
		t.Fatal(err)
	}
	if val != "secret-value" {
		t.Fatalf("value = %q, want %q", val, "secret-value")
	}

	argv, err := os.ReadFile(filepath.Join(dir, "argv"))
	if err != nil {
		t.Fatal(err)
	}
	if strings.Contains(string(argv), "tok-SESSION-123") {
		t.Fatalf("session token leaked into bw argv (visible via /proc): %q", argv)
	}

	env, err := os.ReadFile(filepath.Join(dir, "env"))
	if err != nil {
		t.Fatal(err)
	}
	if string(env) != "tok-SESSION-123" {
		t.Fatalf("BW_SESSION seen by bw = %q, want the cached session", env)
	}
}

// cachingBw is a fake `bw` that behaves like the real one where it matters here:
// `get` reads a local cache, and only `sync` refreshes that cache from the
// server. A file named "offline" makes `sync` fail. A file named "valid" holds
// the only session that unlocks the vault, and `unlock` hands it out. As with
// the real CLI, `sync` works on a locked vault, and `get` on a locked vault
// prompts for the master password: with no terminal it exits 0 and prints
// nothing, unless BW_NOINTERACTION=true makes it fail.
func cachingBw(t *testing.T) (bin, dir string) {
	t.Helper()
	if runtime.GOOS == "windows" {
		t.Skip("fake bw is a POSIX shell script")
	}
	t.Setenv("BW_SESSION", "")
	t.Setenv("BW_PASSWORD", "")
	t.Setenv("BW_NOINTERACTION", "")
	dir = t.TempDir()
	bin = filepath.Join(dir, "bw")
	script := fmt.Sprintf(`#!/bin/sh
cd '%s' || exit 1
case "$1" in
unlock) cat valid ;;
sync) [ -f offline ] && exit 1; cp server cache ;;
get)
	if [ -f valid ] && [ "$BW_SESSION" != "$(cat valid)" ]; then
		[ "$BW_NOINTERACTION" = true ] && exit 1
		exit 0
	fi
	cat cache ;;
esac
`, dir)
	if err := os.WriteFile(bin, []byte(script), 0o700); err != nil {
		t.Fatal(err)
	}
	writeFile(t, dir, "cache", "old-value")
	writeFile(t, dir, "server", "rotated-value")
	return bin, dir
}

func writeFile(t *testing.T, dir, name, content string) {
	t.Helper()
	if err := os.WriteFile(filepath.Join(dir, name), []byte(content), 0o600); err != nil {
		t.Fatal(err)
	}
}

func kubePolicy() policy {
	return policy{def: []secretRef{{Name: "kube", Item: "kube-item"}}}
}

func wantKube(t *testing.T, s *bwSource, want string) {
	t.Helper()
	got, err := s.SecretsFor(identity{StableID: "n1"})
	if err != nil {
		t.Fatal(err)
	}
	if got["kube"] != want {
		t.Fatalf("kube = %q, want %q", got["kube"], want)
	}
}

// A value rotated in the web vault must reach the next request.
func TestBwSourceSyncsBeforeReading(t *testing.T) {
	bin, _ := cachingBw(t)
	wantKube(t, newBwSource(kubePolicy(), bin, 5*time.Second), "rotated-value")
}

// An expired session must not leave the broker serving the old cache.
func TestBwSourceSyncsAfterSessionExpired(t *testing.T) {
	bin, dir := cachingBw(t)
	t.Setenv("BW_PASSWORD", "pw")
	writeFile(t, dir, "valid", "fresh-session")
	s := newBwSource(kubePolicy(), bin, 5*time.Second)
	s.session = "expired-session"
	wantKube(t, s, "rotated-value")
}

// A broker started with no session must unlock rather than issue nothing.
func TestBwSourceUnlocksWithoutSession(t *testing.T) {
	bin, dir := cachingBw(t)
	t.Setenv("BW_PASSWORD", "pw")
	writeFile(t, dir, "valid", "fresh-session")
	wantKube(t, newBwSource(kubePolicy(), bin, 5*time.Second), "rotated-value")
}

func wantFetchError(t *testing.T, s *bwSource) {
	t.Helper()
	got, err := s.SecretsFor(identity{StableID: "n1"})
	if err == nil {
		t.Fatalf("issued %q, want an error", got)
	}
}

// With no master password to re-unlock, a locked vault is an error.
func TestBwSourceLockedVaultIsAnError(t *testing.T) {
	bin, dir := cachingBw(t)
	writeFile(t, dir, "valid", "fresh-session")
	wantFetchError(t, newBwSource(kubePolicy(), bin, 5*time.Second))
}

// An empty secret is never issued, even when `bw` exits 0.
func TestBwSourceRefusesEmptyValue(t *testing.T) {
	bin, dir := cachingBw(t)
	writeFile(t, dir, "server", "")
	wantFetchError(t, newBwSource(kubePolicy(), bin, 5*time.Second))
}

// An unlock that prints nothing must not replace the cached session.
func TestBwRefreshKeepsSessionOnEmptyOutput(t *testing.T) {
	bin, dir := cachingBw(t)
	writeFile(t, dir, "valid", "")
	s := newBwSource(kubePolicy(), bin, 5*time.Second)
	s.session = "cached-session"
	if err := s.refresh(); err == nil {
		t.Fatal("refresh succeeded with no session, want an error")
	}
	if s.session != "cached-session" {
		t.Fatalf("session = %q, want the cached one", s.session)
	}
}

// Every `bw` call must be non-interactive, with or without a session: otherwise
// a locked vault prompts and exits 0 instead of failing.
func TestBwCallsAreNonInteractive(t *testing.T) {
	bin, dir := cachingBw(t)
	script := fmt.Sprintf("#!/bin/sh\nprintf '%%s %%s\\n' \"$1\" \"$BW_NOINTERACTION\" >> '%s/calls'\nprintf 'x'\n", dir)
	if err := os.WriteFile(bin, []byte(script), 0o700); err != nil {
		t.Fatal(err)
	}
	for _, session := range []string{"", "tok"} {
		s := newBwSource(kubePolicy(), bin, 5*time.Second)
		s.session = session
		wantKube(t, s, "x")
		if err := s.refresh(); err != nil {
			t.Fatal(err)
		}
	}
	calls, err := os.ReadFile(filepath.Join(dir, "calls"))
	if err != nil {
		t.Fatal(err)
	}
	want := strings.Repeat("sync true\nget true\nunlock true\n", 2)
	if string(calls) != want {
		t.Fatalf("bw calls = %q, want %q", calls, want)
	}
}

// Bitwarden being unreachable must not stop onboarding: serve the cache.
func TestBwSourceServesCacheWhenSyncFails(t *testing.T) {
	bin, dir := cachingBw(t)
	writeFile(t, dir, "offline", "")
	wantKube(t, newBwSource(kubePolicy(), bin, 5*time.Second), "old-value")
}
