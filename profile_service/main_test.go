package main

import (
	"bytes"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"testing"
)

func testServer(t *testing.T) *server {
	t.Helper()
	s := &server{path: filepath.Join(t.TempDir(), "learner.json")}
	if err := s.ensureFile(); err != nil {
		t.Fatal(err)
	}
	return s
}

func TestGetAndPutProfile(t *testing.T) {
	s := testServer(t)
	req := httptest.NewRequest(http.MethodGet, "/profile", nil)
	rec := httptest.NewRecorder()
	s.getProfile(rec, req)
	if rec.Code != http.StatusOK {
		t.Fatalf("get status = %d", rec.Code)
	}
	var profile map[string]any
	if err := json.Unmarshal(rec.Body.Bytes(), &profile); err != nil {
		t.Fatal(err)
	}
	profile["name"] = "测试用户"
	body, _ := json.Marshal(profile)
	req = httptest.NewRequest(http.MethodPut, "/profile", bytes.NewReader(body))
	rec = httptest.NewRecorder()
	s.putProfile(rec, req)
	if rec.Code != http.StatusNoContent {
		t.Fatalf("put status = %d body=%s", rec.Code, rec.Body.String())
	}
}

func TestAddConceptAndPitfall(t *testing.T) {
	s := testServer(t)
	req := httptest.NewRequest(http.MethodPost, "/profile/concepts", bytes.NewBufferString(`{"concept":"数组"}`))
	rec := httptest.NewRecorder()
	s.addConcept(rec, req)
	if rec.Code != http.StatusOK {
		t.Fatalf("concept status = %d", rec.Code)
	}
	req = httptest.NewRequest(http.MethodPost, "/profile/pitfalls", bytes.NewBufferString(`{"error":"index out of range","cause":"越界"}`))
	rec = httptest.NewRecorder()
	s.addPitfall(rec, req)
	if rec.Code != http.StatusOK {
		t.Fatalf("pitfall status = %d", rec.Code)
	}
	profile, err := s.readProfileLocked()
	if err != nil {
		t.Fatal(err)
	}
	concepts := toStringSlice(profile["learned_concepts"])
	if !contains(concepts, "数组") {
		t.Fatalf("concept missing: %#v", concepts)
	}
	pitfalls := toMapSlice(profile["pitfalls_hit"])
	if len(pitfalls) != 1 || pitfalls[0]["error"] != "index out of range" {
		t.Fatalf("pitfall missing: %#v", pitfalls)
	}
}
