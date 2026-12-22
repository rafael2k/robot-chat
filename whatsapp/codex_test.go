package main

import (
	"context"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func TestCodexWake(t *testing.T) {
	const profile = "chat = sample 123@s.whatsapp.net ro\ncodex_wake_chats = sample\n"
	for _, bad := range []string{profile, "codex_thread = Inbox\ncodex_wake_chats = unknown\n"} {
		if _, err := loadConfig(writeConf(t, bad)); err == nil {
			t.Fatalf("accepted %q", bad)
		}
	}
	cfg, err := loadConfig(writeConf(t, profile+"codex_thread = Test inbox\ncodex_mcp_server = wa-test\n"))
	if err != nil {
		t.Fatal(err)
	}
	b := bridge{cfg: cfg, wakes: make(chan codexWake, 6)}
	for _, e := range []entry{{Chat: "other"}, {Chat: "sample", FromMe: true}, {Chat: "sample", Edited: true}, {Chat: "sample", History: true}, {Chat: "sample", Agent: "bot"}} {
		b.wakeCodex(e)
	}
	if len(b.wakes) > 0 {
		t.Fatal("unexpected wake")
	}
	dir := t.TempDir()
	t.Setenv("PATH", dir)
	t.Setenv("CALLS", filepath.Join(dir, "calls"))
	if err := os.WriteFile(filepath.Join(dir, "codex"), []byte("#!/bin/sh\nprintf '%s\\n' \"$@\" > \"$CALLS\"\n"), 0700); err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	defer cancel()
	done := make(chan struct{})
	go func() { defer close(done); b.runCodex(ctx) }()
	b.wakeCodex(entry{Chat: "sample", ID: 42, Time: "2026-01-02T03:04:05.000Z", Text: "private text", From: "private sender"})
	for {
		data, _ := os.ReadFile(os.Getenv("CALLS"))
		if strings.HasSuffix(string(data), "change files.\n") {
			got := string(data)
			if !strings.HasPrefix(got, "queue\n--thread\nTest inbox\n--message\n") || !strings.Contains(got, "wa-test") || !strings.Contains(got, "after_id=41") || strings.Contains(got, "private") {
				t.Fatal(got)
			}
			break
		}
		if ctx.Err() != nil {
			t.Fatal(ctx.Err())
		}
		time.Sleep(10 * time.Millisecond)
	}
	cancel()
	<-done
}
