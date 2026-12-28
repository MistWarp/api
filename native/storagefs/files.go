package storagefs

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"syscall"
	"time"
)

const (
	cacheMaxAge   = 24 * time.Hour
	cacheMaxFiles = 256
	cacheMaxBytes = 1 << 30
)

func Missing(path string) bool {
	_, err := os.Stat(path)
	return errors.Is(err, fs.ErrNotExist) || errors.Is(err, syscall.ENAMETOOLONG) || errors.Is(err, syscall.EINVAL)
}

func FileStamp(path string) string {
	info, err := os.Stat(path)
	if err != nil {
		return ""
	}
	var ino uint64
	if stat, ok := info.Sys().(*syscall.Stat_t); ok && stat != nil {
		ino = stat.Ino
	}
	return fmt.Sprintf("%d:%d:%d", info.ModTime().UnixNano(), info.Size(), ino)
}

func FileSHA256(path string) string {
	file, err := os.Open(path)
	if err != nil {
		return ""
	}
	defer file.Close()
	hasher := sha256.New()
	if _, err := io.Copy(hasher, file); err != nil {
		return ""
	}
	return hex.EncodeToString(hasher.Sum(nil))
}

func Bytes(text string) []byte {
	return []byte(text)
}

func UniqueTimestamp() string {
	return strconv.FormatInt(time.Now().UnixNano(), 10)
}

func ConcatenateFiles(outputPath string, inputPaths []string, expectedBytes float64) bool {
	output, err := os.Create(outputPath)
	if err != nil {
		return false
	}
	var written int64
	ok := true
	for _, path := range inputPaths {
		input, openErr := os.Open(path)
		if openErr != nil {
			ok = false
			break
		}
		copied, copyErr := io.Copy(output, input)
		closeErr := input.Close()
		if copyErr != nil || closeErr != nil {
			ok = false
			break
		}
		written += copied
	}
	closeErr := output.Close()
	if !ok || closeErr != nil || written != int64(expectedBytes) {
		os.Remove(outputPath)
		return false
	}
	return true
}

type cachedFile struct {
	path     string
	name     string
	size     int64
	modified time.Time
}

func PruneCacheDir(cacheDir, preserveName string) {
	entries, err := os.ReadDir(cacheDir)
	if err != nil {
		return
	}
	files := []cachedFile{}
	var total int64
	now := time.Now()
	for _, entry := range entries {
		if entry.IsDir() || strings.Contains(entry.Name(), ".tmp.") {
			continue
		}
		info, infoErr := entry.Info()
		if infoErr != nil {
			continue
		}
		item := cachedFile{path: cacheDir + entry.Name(), name: entry.Name(), size: info.Size(), modified: info.ModTime()}
		if entry.Name() != preserveName && now.Sub(info.ModTime()) > cacheMaxAge {
			os.Remove(item.path)
			continue
		}
		files = append(files, item)
		total += item.size
	}
	sort.Slice(files, func(i, j int) bool { return files[i].modified.Before(files[j].modified) })
	for (len(files) > cacheMaxFiles || total > cacheMaxBytes) && len(files) > 0 {
		removeAt := -1
		for i, item := range files {
			if item.name != preserveName {
				removeAt = i
				break
			}
		}
		if removeAt < 0 {
			break
		}
		item := files[removeAt]
		os.Remove(item.path)
		total -= item.size
		files = append(files[:removeAt], files[removeAt+1:]...)
	}
}

func RemoveOldUploadChunks(dir string) {
	entries, err := os.ReadDir(dir)
	if err != nil {
		return
	}
	for _, entry := range entries {
		if entry.IsDir() || !strings.HasPrefix(entry.Name(), "upload-part-") || !strings.Contains(entry.Name(), ".chunk.") {
			continue
		}
		if info, err := entry.Info(); err == nil && time.Since(info.ModTime()) > cacheMaxAge {
			os.Remove(filepath.Join(dir, entry.Name()))
		}
	}
}

func SameContents(first, second string) bool {
	left, err := os.Open(first)
	if err != nil {
		return false
	}
	defer left.Close()
	right, err := os.Open(second)
	if err != nil {
		return false
	}
	defer right.Close()
	leftInfo, leftErr := left.Stat()
	rightInfo, rightErr := right.Stat()
	if leftErr != nil || rightErr != nil || leftInfo.Size() != rightInfo.Size() {
		return false
	}
	leftPart, rightPart := make([]byte, 64<<10), make([]byte, 64<<10)
	for {
		count, leftErr := io.ReadFull(left, leftPart)
		other, rightErr := io.ReadFull(right, rightPart)
		if !bytes.Equal(leftPart[:count], rightPart[:other]) {
			return false
		}
		if leftErr != nil || rightErr != nil {
			return ended(leftErr) && ended(rightErr)
		}
	}
}

func ended(err error) bool {
	return errors.Is(err, io.EOF) || errors.Is(err, io.ErrUnexpectedEOF)
}
