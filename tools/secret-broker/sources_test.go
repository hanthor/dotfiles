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
	val, err := s.bwGet(secretRef{Name: "kube", Item: "sm-kube"})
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
