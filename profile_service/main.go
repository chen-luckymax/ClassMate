package main

import (
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"log"
	"net/http"
	"os"
	"path/filepath"
	"sync"
	"time"
)

type server struct {
	mu   sync.Mutex
	path string
}

var defaultProfile = map[string]any{
	"name":             "同学",
	"known_languages":  []any{"python"},
	"current_course":   map[string]any{"name": "未命名课程", "total": 0, "current": 0},
	"learned_concepts": []any{},
	"pitfalls_hit":     []any{},
	"style":            "口语化，逐行解释，先跑再讲，不要 AI 腔",
}

func main() {
	addr := flag.String("addr", "127.0.0.1:8090", "listen address")
	file := flag.String("file", "learner.json", "learner profile JSON path")
	flag.Parse()

	s := &server{path: *file}
	if err := s.ensureFile(); err != nil {
		log.Fatal(err)
	}
	mux := http.NewServeMux()
	mux.HandleFunc("/health", s.health)
	mux.HandleFunc("/profile", s.profile)
	mux.HandleFunc("/profile/concepts", s.addConcept)
	mux.HandleFunc("/profile/pitfalls", s.addPitfall)
	mux.HandleFunc("/", s.options)

	httpServer := &http.Server{
		Addr:              *addr,
		Handler:           withCORS(withJSON(mux)),
		ReadHeaderTimeout: 5 * time.Second,
	}
	log.Printf("ClassMate profile service listening on http://%s (file=%s)", *addr, *file)
	if err := httpServer.ListenAndServe(); err != nil && err != http.ErrServerClosed {
		log.Fatal(err)
	}
}

func (s *server) ensureFile() error {
	if _, err := os.Stat(s.path); err == nil {
		return nil
	}
	if err := os.MkdirAll(filepath.Dir(s.path), 0o755); err != nil {
		return err
	}
	return writeJSONAtomic(s.path, defaultProfile)
}

func (s *server) health(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet {
		http.Error(w, "method not allowed", http.StatusMethodNotAllowed)
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"ok": true, "file": s.path})
}

func (s *server) profile(w http.ResponseWriter, r *http.Request) {
	switch r.Method {
	case http.MethodGet:
		s.getProfile(w, r)
	case http.MethodPut:
		s.putProfile(w, r)
	case http.MethodOptions:
		s.options(w, r)
	default:
		http.Error(w, "method not allowed", http.StatusMethodNotAllowed)
	}
}

func (s *server) getProfile(w http.ResponseWriter, r *http.Request) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if err := s.ensureFile(); err != nil {
		http.Error(w, err.Error(), http.StatusInternalServerError)
		return
	}
	data, err := os.ReadFile(s.path)
	if err != nil {
		http.Error(w, err.Error(), http.StatusInternalServerError)
		return
	}
	var profile map[string]any
	if err := json.Unmarshal(data, &profile); err != nil {
		http.Error(w, "invalid profile JSON: "+err.Error(), http.StatusInternalServerError)
		return
	}
	writeJSON(w, http.StatusOK, profile)
}

func (s *server) putProfile(w http.ResponseWriter, r *http.Request) {
	s.mu.Lock()
	defer s.mu.Unlock()
	defer r.Body.Close()
	body, err := io.ReadAll(io.LimitReader(r.Body, 2<<20))
	if err != nil {
		http.Error(w, err.Error(), http.StatusBadRequest)
		return
	}
	var profile map[string]any
	if err := json.Unmarshal(body, &profile); err != nil {
		http.Error(w, "invalid JSON: "+err.Error(), http.StatusBadRequest)
		return
	}
	if err := validateProfile(profile); err != nil {
		http.Error(w, err.Error(), http.StatusBadRequest)
		return
	}
	if err := writeJSONAtomic(s.path, profile); err != nil {
		http.Error(w, err.Error(), http.StatusInternalServerError)
		return
	}
	w.WriteHeader(http.StatusNoContent)
}

func (s *server) addConcept(w http.ResponseWriter, r *http.Request) {
	if r.Method == http.MethodOptions {
		s.options(w, r)
		return
	}
	if r.Method != http.MethodPost {
		http.Error(w, "method not allowed", http.StatusMethodNotAllowed)
		return
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	var req struct {
		Concept string `json:"concept"`
	}
	if err := json.NewDecoder(io.LimitReader(r.Body, 1<<20)).Decode(&req); err != nil || req.Concept == "" {
		http.Error(w, "body must be {\"concept\":\"...\"}", http.StatusBadRequest)
		return
	}
	profile, err := s.readProfileLocked()
	if err != nil {
		http.Error(w, err.Error(), http.StatusInternalServerError)
		return
	}
	concepts := toStringSlice(profile["learned_concepts"])
	if !contains(concepts, req.Concept) {
		concepts = append(concepts, req.Concept)
	}
	profile["learned_concepts"] = concepts
	if err := writeJSONAtomic(s.path, profile); err != nil {
		http.Error(w, err.Error(), http.StatusInternalServerError)
		return
	}
	writeJSON(w, http.StatusOK, profile)
}

func (s *server) addPitfall(w http.ResponseWriter, r *http.Request) {
	if r.Method == http.MethodOptions {
		s.options(w, r)
		return
	}
	if r.Method != http.MethodPost {
		http.Error(w, "method not allowed", http.StatusMethodNotAllowed)
		return
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	var req struct {
		Error string `json:"error"`
		Cause string `json:"cause"`
	}
	if err := json.NewDecoder(io.LimitReader(r.Body, 1<<20)).Decode(&req); err != nil || req.Error == "" {
		http.Error(w, "body must be {\"error\":\"...\",\"cause\":\"...\"}", http.StatusBadRequest)
		return
	}
	profile, err := s.readProfileLocked()
	if err != nil {
		http.Error(w, err.Error(), http.StatusInternalServerError)
		return
	}
	pitfalls := toMapSlice(profile["pitfalls_hit"])
	found := false
	for _, p := range pitfalls {
		if p["error"] == req.Error {
			found = true
			break
		}
	}
	if !found {
		pitfalls = append(pitfalls, map[string]any{"error": req.Error, "cause": req.Cause, "date": time.Now().Format("2006-01-02")})
	}
	profile["pitfalls_hit"] = pitfalls
	if err := writeJSONAtomic(s.path, profile); err != nil {
		http.Error(w, err.Error(), http.StatusInternalServerError)
		return
	}
	writeJSON(w, http.StatusOK, profile)
}

func (s *server) options(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodOptions {
		http.NotFound(w, r)
		return
	}
	w.WriteHeader(http.StatusNoContent)
}

func (s *server) readProfileLocked() (map[string]any, error) {
	if err := s.ensureFile(); err != nil {
		return nil, err
	}
	data, err := os.ReadFile(s.path)
	if err != nil {
		return nil, err
	}
	var profile map[string]any
	if err := json.Unmarshal(data, &profile); err != nil {
		return nil, err
	}
	return profile, nil
}

func validateProfile(profile map[string]any) error {
	for _, key := range []string{"known_languages", "learned_concepts", "pitfalls_hit", "confused_concepts"} {
		if value, ok := profile[key]; ok {
			if _, ok := value.([]any); !ok {
				return fmt.Errorf("%s must be a list", key)
			}
		}
	}
	if _, ok := profile["name"]; !ok {
		profile["name"] = "同学"
	}
	if _, ok := profile["known_languages"]; !ok {
		profile["known_languages"] = []any{}
	}
	if _, ok := profile["learned_concepts"]; !ok {
		profile["learned_concepts"] = []any{}
	}
	if _, ok := profile["confused_concepts"]; !ok {
		profile["confused_concepts"] = []any{}
	}
	if _, ok := profile["pitfalls_hit"]; !ok {
		profile["pitfalls_hit"] = []any{}
	}
	if _, ok := profile["style"]; !ok {
		profile["style"] = ""
	}
	return nil
}

func toStringSlice(v any) []string {
	out := []string{}
	if list, ok := v.([]any); ok {
		for _, item := range list {
			if s, ok := item.(string); ok && s != "" {
				out = append(out, s)
			}
		}
	}
	return out
}

func toMapSlice(v any) []map[string]any {
	out := []map[string]any{}
	if list, ok := v.([]any); ok {
		for _, item := range list {
			if m, ok := item.(map[string]any); ok {
				out = append(out, m)
			}
		}
	}
	return out
}

func contains(items []string, target string) bool {
	for _, item := range items {
		if item == target {
			return true
		}
	}
	return false
}

func writeJSONAtomic(path string, value any) error {
	data, err := json.MarshalIndent(value, "", "  ")
	if err != nil {
		return err
	}
	data = append(data, '\n')
	dir := filepath.Dir(path)
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return err
	}
	tmp, err := os.CreateTemp(dir, filepath.Base(path)+".*.tmp")
	if err != nil {
		return err
	}
	tmpName := tmp.Name()
	defer os.Remove(tmpName)
	if _, err := tmp.Write(data); err != nil {
		tmp.Close()
		return err
	}
	if err := tmp.Sync(); err != nil {
		tmp.Close()
		return err
	}
	if err := tmp.Close(); err != nil {
		return err
	}
	return os.Rename(tmpName, path)
}

func writeJSON(w http.ResponseWriter, status int, value any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(value)
}

func withCORS(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		origin := r.Header.Get("Origin")
		if origin == "http://127.0.0.1:8501" || origin == "http://localhost:8501" {
			w.Header().Set("Access-Control-Allow-Origin", origin)
			w.Header().Set("Vary", "Origin")
			w.Header().Set("Access-Control-Allow-Methods", "GET,PUT,POST,OPTIONS")
			w.Header().Set("Access-Control-Allow-Headers", "Content-Type")
		}
		next.ServeHTTP(w, r)
	})
}

func withJSON(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("X-Content-Type-Options", "nosniff")
		next.ServeHTTP(w, r)
	})
}
