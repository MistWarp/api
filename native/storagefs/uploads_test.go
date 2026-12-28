package storagefs

import (
	"crypto/md5"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func extract(t *testing.T, data []byte, dir string, limit float64) extractedArchive {
	t.Helper()
	var result extractedArchive
	if err := json.Unmarshal([]byte(ExtractUploadJSON(data, dir, limit)), &result); err != nil {
		t.Fatal(err)
	}
	return result
}

func TestExtractUploadHashesEveryTopLevelFile(t *testing.T) {
	dir := filepath.Join(t.TempDir(), "out")
	files := map[string]string{"project.json": "{}", "folder/ignored.svg": "nested"}
	for index := range 40 {
		files[fmt.Sprintf("%d.svg", index)] = fmt.Sprintf("picture %d", index)
	}
	result := extract(t, zipBytes(t, files), dir, 1<<20)
	if !result.OK || len(result.Files) != 41 {
		t.Fatalf("extracted %d files, ok %v", len(result.Files), result.OK)
	}
	for _, file := range result.Files {
		body, err := os.ReadFile(filepath.Join(dir, file.Name))
		sum := md5.Sum([]byte(files[file.Name]))
		if err != nil || string(body) != files[file.Name] || file.Size != int64(len(body)) || file.MD5 != hex.EncodeToString(sum[:]) {
			t.Fatalf("wrong result for %s", file.Name)
		}
	}
}

func TestExtractUploadRefusesTooMuchData(t *testing.T) {
	data := zipBytes(t, map[string]string{"a": "12345", "b": "12345"})
	if extract(t, data, t.TempDir(), 9).OK {
		t.Fatal("accepted more than the limit")
	}
	if !extract(t, data, t.TempDir(), 10).OK {
		t.Fatal("refused an archive at the limit")
	}
	if extract(t, []byte("not a zip"), t.TempDir(), 10).OK {
		t.Fatal("accepted a damaged archive")
	}
}

func TestStoreFilesRepairsDamagedFilesAndLeavesNothingBehind(t *testing.T) {
	dir := t.TempDir()
	sources, destinations := []string{}, []string{}
	for index := range 50 {
		source := filepath.Join(dir, fmt.Sprintf("source-%d", index))
		if err := os.WriteFile(source, []byte(fmt.Sprint(index)), 0o644); err != nil {
			t.Fatal(err)
		}
		sources = append(sources, source)
		destinations = append(destinations, filepath.Join(dir, "stored", fmt.Sprintf("%d.svg", index)))
	}
	if err := os.MkdirAll(filepath.Join(dir, "stored"), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(destinations[0], []byte("damaged"), 0o644); err != nil {
		t.Fatal(err)
	}
	created, ok := StoreFiles(sources, destinations)
	if !ok || len(created) != 49 {
		t.Fatalf("stored the files, ok %v, created %d", ok, len(created))
	}
	for index, destination := range destinations {
		want := fmt.Sprint(index)
		if body, err := os.ReadFile(destination); err != nil || string(body) != want {
			t.Fatalf("%s holds %q", destination, body)
		}
	}
	entries, err := os.ReadDir(filepath.Join(dir, "stored"))
	if err != nil || len(entries) != 50 {
		t.Fatalf("found %d stored files", len(entries))
	}
	fresh := filepath.Join(dir, "stored", "fresh")
	if _, ok := StoreFiles([]string{sources[1], sources[2], filepath.Join(dir, "absent")}, []string{fresh, destinations[2], filepath.Join(dir, "stored", "absent")}); ok {
		t.Fatal("stored a file that does not exist")
	}
	if !Missing(fresh) || Missing(destinations[2]) {
		t.Fatal("a failed batch should take back only the files it added")
	}
	if _, ok := StoreFiles([]string{destinations[1]}, []string{destinations[1]}); !ok {
		t.Fatal("a file that is already stored should be accepted")
	}
	if _, ok := StoreFiles([]string{filepath.Join(dir, "moved")}, []string{filepath.Join(dir, "moved")}); !ok {
		t.Fatal("a stored file that has moved to R2 should be accepted")
	}
	if _, ok := StoreFiles([]string{dir}, []string{dir}); ok {
		t.Fatal("accepted a folder in place of a file")
	}
}

func TestOldUploadChunksAreRemoved(t *testing.T) {
	dir := t.TempDir() + "/"
	old := time.Now().Add(-25 * time.Hour)
	for _, name := range []string{"upload-part-a.chunk.0.xyz", "upload-part-a.bin"} {
		if err := os.WriteFile(dir+name, []byte("x"), 0o644); err != nil {
			t.Fatal(err)
		}
		if err := os.Chtimes(dir+name, old, old); err != nil {
			t.Fatal(err)
		}
	}
	if err := os.WriteFile(dir+"upload-part-b.chunk.0.xyz", []byte("x"), 0o644); err != nil {
		t.Fatal(err)
	}
	RemoveOldUploadChunks(dir)
	if !Missing(dir+"upload-part-a.chunk.0.xyz") || Missing(dir+"upload-part-a.bin") || Missing(dir+"upload-part-b.chunk.0.xyz") {
		t.Fatal("only old upload chunks should be removed")
	}
}

func TestSameContents(t *testing.T) {
	dir := t.TempDir()
	path := func(name, body string) string {
		full := filepath.Join(dir, name)
		if err := os.WriteFile(full, []byte(body), 0o644); err != nil {
			t.Fatal(err)
		}
		return full
	}
	long := strings.Repeat("a", 64<<10)
	first := path("first", long)
	if !SameContents(first, path("same", long)) || !SameContents(path("empty", ""), path("empty too", "")) {
		t.Fatal("equal files should match")
	}
	if SameContents(first, path("changed", long[1:]+"b")) || SameContents(first, path("shorter", long[1:])) || SameContents(first, filepath.Join(dir, "absent")) {
		t.Fatal("different files should not match")
	}
}

func TestFileStampAndSHA256(t *testing.T) {
	dir := t.TempDir()
	missing := filepath.Join(dir, "missing.json")
	if FileStamp(missing) != "" || FileSHA256(missing) != "" {
		t.Fatal("missing file must return empty stamp and hash")
	}
	target := filepath.Join(dir, "record.json")
	if err := os.WriteFile(target, []byte(`{"v":10}`), 0o644); err != nil {
		t.Fatal(err)
	}
	firstStamp := FileStamp(target)
	firstHash := FileSHA256(target)
	if firstStamp == "" || len(firstHash) != 64 {
		t.Fatalf("unexpected stamp=%q hash=%q", firstStamp, firstHash)
	}
	replacement := filepath.Join(dir, "record.json.tmp")
	if err := os.WriteFile(replacement, []byte(`{"v":11}`), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := os.Rename(replacement, target); err != nil {
		t.Fatal(err)
	}
	secondStamp := FileStamp(target)
	if secondStamp == "" || secondStamp == firstStamp {
		t.Fatalf("same-size atomic rename must change stamp: %q vs %q", firstStamp, secondStamp)
	}
	if err := os.Remove(target); err != nil {
		t.Fatal(err)
	}
	if FileStamp(target) != "" {
		t.Fatal("deleted file must return empty stamp")
	}
}

func TestValidateAndExtractZipFile(t *testing.T) {
	dir := t.TempDir()
	archiveBytes := zipBytes(t, map[string]string{
		"project.json": `{"targets":[]}`,
		"a.png":        "image-bytes",
	})
	zipPath := filepath.Join(dir, "upload.sb3")
	if err := os.WriteFile(zipPath, archiveBytes, 0o644); err != nil {
		t.Fatal(err)
	}
	if !ValidateZipFile(zipPath, 1024*1024, 1024*1024, 10, false) {
		t.Fatal("valid zip file should validate")
	}
	if ValidateZipFile(filepath.Join(dir, "nope.sb3"), 1024, 1024, 10, false) {
		t.Fatal("missing zip file should fail")
	}
	outDir := filepath.Join(dir, "extracted")
	raw := ExtractUploadFileJSON(zipPath, outDir, 1024*1024)
	if !strings.Contains(raw, `"ok":true`) || !strings.Contains(raw, `"project.json"`) || !strings.Contains(raw, `"a.png"`) {
		t.Fatalf("unexpected extract output: %s", raw)
	}
}
