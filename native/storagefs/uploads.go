package storagefs

import (
	"archive/zip"
	"bytes"
	"crypto/md5"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"sync"
	"sync/atomic"
)

const storeWorkers = 32

type extractedFile struct {
	Name string `json:"name"`
	Size int64  `json:"size"`
	MD5  string `json:"md5"`
}

type extractedArchive struct {
	OK    bool            `json:"ok"`
	Files []extractedFile `json:"files"`
}

func eachInParallel(count, workers int, work func(index int) bool) bool {
	var next atomic.Int64
	var failed atomic.Bool
	var group sync.WaitGroup
	for range min(count, workers) {
		group.Add(1)
		go func() {
			defer group.Done()
			for !failed.Load() {
				index := int(next.Add(1)) - 1
				if index >= count {
					return
				}
				if !work(index) {
					failed.Store(true)
				}
			}
		}()
	}
	group.Wait()
	return !failed.Load()
}

func extractFile(item *zip.File, path string) (extractedFile, bool) {
	source, err := item.Open()
	if err != nil {
		return extractedFile{}, false
	}
	defer source.Close()
	output, err := os.OpenFile(path, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0o644)
	if err != nil {
		return extractedFile{}, false
	}
	size := int64(item.UncompressedSize64)
	digest := md5.New()
	copied, copyErr := io.Copy(io.MultiWriter(output, digest), io.LimitReader(source, size+1))
	closeErr := output.Close()
	if copyErr != nil || closeErr != nil || copied != size {
		return extractedFile{}, false
	}
	return extractedFile{Name: item.Name, Size: size, MD5: hex.EncodeToString(digest.Sum(nil))}, true
}

func extractZipReader(reader *zip.Reader, outputDir string, maxExpandedBytes float64) extractedArchive {
	result := extractedArchive{Files: []extractedFile{}}
	if os.MkdirAll(outputDir, 0o755) != nil {
		return result
	}
	items := []*zip.File{}
	var expanded uint64
	for _, item := range reader.File {
		if strings.Contains(item.Name, "/") {
			continue
		}
		if _, _, unsafe := unsafeEntryName(item.Name); unsafe || !storedFile(item) {
			return result
		}
		if item.UncompressedSize64 > uint64(maxExpandedBytes)-expanded {
			return result
		}
		expanded += item.UncompressedSize64
		items = append(items, item)
	}
	files := make([]extractedFile, len(items))
	result.OK = eachInParallel(len(items), max(1, runtime.NumCPU()), func(index int) bool {
		file, ok := extractFile(items[index], filepath.Join(outputDir, items[index].Name))
		files[index] = file
		return ok
	})
	if result.OK {
		result.Files = files
	}
	return result
}

func ExtractUploadJSON(data []byte, outputDir string, maxExpandedBytes float64) string {
	result := extractedArchive{Files: []extractedFile{}}
	reader, err := zip.NewReader(bytes.NewReader(data), int64(len(data)))
	if err == nil {
		result = extractZipReader(reader, outputDir, maxExpandedBytes)
	}
	body, _ := json.Marshal(result)
	return string(body)
}

func ExtractUploadFileJSON(sourcePath, outputDir string, maxExpandedBytes float64) string {
	result := extractedArchive{Files: []extractedFile{}}
	reader, err := zip.OpenReader(sourcePath)
	if err == nil {
		defer reader.Close()
		result = extractZipReader(&reader.Reader, outputDir, maxExpandedBytes)
	}
	body, _ := json.Marshal(result)
	return string(body)
}

func syncFile(path string) bool {
	file, err := os.Open(path)
	if err != nil {
		return false
	}
	syncErr := file.Sync()
	return file.Close() == nil && syncErr == nil
}

func FlushFile(path string) bool {
	return syncFile(path)
}

func copyFile(source, destination string) bool {
	input, err := os.Open(source)
	if err != nil {
		return false
	}
	defer input.Close()
	output, err := os.OpenFile(destination, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0o644)
	if err != nil {
		return false
	}
	_, copyErr := io.Copy(output, input)
	return output.Close() == nil && copyErr == nil
}

func storedOrMoved(path string) bool {
	file, err := os.Open(path)
	if err != nil {
		return errors.Is(err, os.ErrNotExist)
	}
	defer file.Close()
	info, err := file.Stat()
	return err == nil && info.Mode().IsRegular()
}

func storeFile(source, destination, suffix string) (stored, created bool) {
	if source == destination {
		return storedOrMoved(destination), false
	}
	_, err := os.Stat(destination)
	if err == nil && SameContents(source, destination) {
		return true, false
	}
	created = errors.Is(err, os.ErrNotExist)
	temporary := destination + ".tmp." + suffix
	if os.Link(source, temporary) != nil && !copyFile(source, temporary) {
		os.Remove(temporary)
		return false, false
	}
	if !syncFile(temporary) || os.Rename(temporary, destination) != nil {
		os.Remove(temporary)
		return false, false
	}
	return true, created
}

type storedBatch struct {
	OK      bool     `json:"ok"`
	Created []string `json:"created"`
}

func StoreFilesJSON(sources, destinations []string) string {
	created, ok := StoreFiles(sources, destinations)
	encoded, _ := json.Marshal(storedBatch{OK: ok, Created: created})
	return string(encoded)
}

func StoreFiles(sources, destinations []string) ([]string, bool) {
	created := make([]bool, len(sources))
	ok := len(sources) == len(destinations) && storeAll(sources, destinations, created)
	paths := []string{}
	for index, made := range created {
		if made && ok {
			paths = append(paths, destinations[index])
		} else if made {
			os.Remove(destinations[index])
		}
	}
	return paths, ok
}

func storeAll(sources, destinations []string, created []bool) bool {
	folders := map[string]bool{}
	for _, destination := range destinations {
		folder := filepath.Dir(destination)
		if !folders[folder] && os.MkdirAll(folder, 0o755) != nil {
			return false
		}
		folders[folder] = true
	}
	suffix := UniqueTimestamp()
	if !eachInParallel(len(sources), storeWorkers, func(index int) bool {
		stored, made := storeFile(sources[index], destinations[index], suffix)
		created[index] = made
		return stored
	}) {
		return false
	}
	for folder := range folders {
		if !syncFile(folder) {
			return false
		}
	}
	return true
}
