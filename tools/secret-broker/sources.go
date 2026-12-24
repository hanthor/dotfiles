package main

import (
	"context"
	"errors"
	"log"
	"os"
	"os/exec"
	"strings"
	"sync"
	"time"
)

// secretRef names a secret the broker may hand out and where it lives in the
// regular Bitwarden vault (accessed via the `bw` CLI).
//
//	Item — bw item id or name
//	Get  — which part of the item to read: notes|password|username|uri|totp
//	       (default "notes"; secure notes hold things like kubeconfig/talosconfig)
type secretRef struct {
	Name string `json:"name"`
	Item string `json:"item"`
	Get  string `json:"get,omitempty"`
}

func (r secretRef) getObject() string {
	if r.Get == "" {
		return "notes"
	}
	return r.Get
}

// policy is the least-privilege map: which secrets a given node may receive.
// Authorization is by StableID; a node gets ONLY the refs listed for it (plus
// any defaults). Pure and unit-tested — no network.
type policy struct {
	byStableID map[string][]secretRef
	def        []secretRef // handed to every authorized node
}

func (p policy) refsFor(id identity) []secretRef {
	out := append([]secretRef(nil), p.def...)
	out = append(out, p.byStableID[id.StableID]...)
	return out
}

// ── stubSource ────────────────────────────────────────────────────────────
// Spike/test source: returns placeholder values for whatever the policy allows.
// No real secret material ever.

type stubSource struct{ pol policy }

func (s stubSource) SecretsFor(id identity) (map[string]string, error) {
	refs := s.pol.refsFor(id)
	out := map[string]string{}
	for _, r := range refs {
		out[r.Name] = "STUB:" + r.Item + ":" + r.getObject() + ":not-a-real-secret"
	}
	return out, nil
}

// ── bwSource ──────────────────────────────────────────────────────────────
// Production source: reads from the regular Bitwarden vault via the `bw` CLI.
//
// Freshness: `bw get` reads a local cache, so each request runs `bw sync` first
// to pick up added and rotated items. A failed sync is logged and the cache is
// served, so onboarding still works while Bitwarden is unreachable.
//
// Auth: the broker process holds a BW_SESSION (from the env). For unattended
// operation, if a `bw sync` or `bw get` fails while BW_PASSWORD is set, the
// source re-unlocks (`bw unlock --passwordenv BW_PASSWORD --raw`) once and
// retries — so an expired session self-heals. Every call is non-interactive, so
// a locked vault fails, and an empty value is an error rather than a secret.
// This means a standing master password lives on the broker
// host; scope the blast radius by pointing the broker's `bw` account at a
// dedicated read-only collection (see the README runbook). Compile-verified here;
// needs a logged-in `bw` to run.

type bwSource struct {
	pol     policy
	bwBin   string
	timeout time.Duration

	vault   sync.Mutex // one request at a time: `bw` shares one data file
	mu      sync.Mutex // guards session
	session string     // cached; refreshed on lock
}

func newBwSource(pol policy, bwBin string, timeout time.Duration) *bwSource {
	if bwBin == "" {
		bwBin = "bw"
	}
	if timeout == 0 {
		timeout = 15 * time.Second
	}
	return &bwSource{pol: pol, bwBin: bwBin, timeout: timeout, session: os.Getenv("BW_SESSION")}
}

func (s *bwSource) SecretsFor(id identity) (map[string]string, error) {
	refs := s.pol.refsFor(id)
	out := map[string]string{}
	if len(refs) == 0 {
		return out, nil
	}
	s.vault.Lock()
	defer s.vault.Unlock()
	if _, err := s.run("sync"); err != nil {
		log.Printf("bw sync failed, serving the cached vault: %v", err)
	}
	for _, r := range refs {
		val, err := s.fetch(r)
		if err != nil {
			return nil, &brokerError{status: 502, msg: "fetch " + r.Name + ": " + err.Error()}
		}
		out[r.Name] = val
	}
	return out, nil
}

func (s *bwSource) fetch(r secretRef) (string, error) {
	return s.run("get", r.getObject(), r.Item)
}

// run executes a `bw` command, and self-heals an expired/locked session once if
// we have a master password.
func (s *bwSource) run(args ...string) (string, error) {
	val, err := s.bw(args...)
	if err != nil && os.Getenv("BW_PASSWORD") != "" {
		if rerr := s.refresh(); rerr == nil {
			val, err = s.bw(args...)
		}
	}
	return val, err
}

func (s *bwSource) bw(args ...string) (string, error) {
	s.mu.Lock()
	session := s.session
	s.mu.Unlock()
	val, err := s.exec(session, args...)
	if err == nil && val == "" && args[0] == "get" {
		return "", errors.New("bw returned an empty value")
	}
	return val, err
}

// exec runs `bw` once. BW_NOINTERACTION makes a locked vault fail: without it
// `bw get` prompts for the master password and, with no terminal, exits 0 with
// no output.
func (s *bwSource) exec(session string, args ...string) (string, error) {
	ctx, cancel := context.WithTimeout(context.Background(), s.timeout)
	defer cancel()
	cmd := exec.CommandContext(ctx, s.bwBin, args...)
	// When the same key appears twice, exec keeps the last value.
	cmd.Env = append(os.Environ(), "BW_NOINTERACTION=true")
	if session != "" {
		// Pass the session in the environment, not argv: argv is readable by
		// other local users via /proc/<pid>/cmdline and ps while bw runs.
		cmd.Env = append(cmd.Env, "BW_SESSION="+session)
	}
	out, err := cmd.Output()
	if err != nil {
		return "", err
	}
	return strings.TrimRight(string(out), "\r\n"), nil
}

func (s *bwSource) refresh() error {
	// Reads the master password from BW_PASSWORD; requires the account to be
	// logged in already (`bw login` / `bw login --apikey` done once on the host).
	session, err := s.exec("", "unlock", "--passwordenv", "BW_PASSWORD", "--raw")
	if err != nil {
		return err
	}
	if session == "" {
		return errors.New("bw unlock returned no session")
	}
	s.mu.Lock()
	s.session = session
	s.mu.Unlock()
	return nil
}
