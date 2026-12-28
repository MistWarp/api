package gitinspection

import (
	"archive/zip"
	"bytes"
	"encoding/json"
	"io"
)

const (
	maxUploadedReferences      = 65534
	maxUploadedReferencesBytes = 16 << 20
)

func HasAssetReferences(data []byte) bool {
	reader, err := zip.NewReader(bytes.NewReader(data), int64(len(data)))
	if err != nil {
		return false
	}
	return uploadedReferencesEntry(reader.File) != nil
}

func uploadedReferencesEntry(files []*zip.File) *zip.File {
	for _, item := range files {
		if item.Name == assetReferencesEntry {
			return item
		}
	}
	return nil
}

func uploadedReferencesWithinLimit(files []*zip.File) bool {
	item := uploadedReferencesEntry(files)
	if item == nil || item.UncompressedSize64 > maxUploadedReferencesBytes {
		return false
	}
	source, err := item.Open()
	if err != nil {
		return false
	}
	defer source.Close()
	decoder := json.NewDecoder(io.LimitReader(source, maxUploadedReferencesBytes))
	entries, depth := 0, 0
	for {
		token, err := decoder.Token()
		if err == io.EOF {
			return true
		}
		if err != nil {
			return false
		}
		if token == json.Delim('}') || token == json.Delim(']') {
			depth--
			continue
		}
		if depth == 2 {
			entries++
		}
		if entries > maxUploadedReferences {
			return false
		}
		if token == json.Delim('{') || token == json.Delim('[') {
			depth++
		}
	}
}

func uploadedReferences(path string, maxBytes, maxFiles float64) assetReferencesResult {
	reader, err := zip.OpenReader(path)
	if err != nil {
		return assetReferencesFailure("invalid history archive")
	}
	defer reader.Close()
	if !uploadedReferencesWithinLimit(reader.File) {
		return assetReferencesFailure("invalid asset list")
	}
	files, err := readAssetReferences(reader.File)
	if err != nil {
		return assetReferencesFailure(err.Error())
	}
	var size, count float64
	for _, item := range reader.File {
		size += float64(item.UncompressedSize64)
		count++
	}
	result := assetReferencesResult{OK: true, Files: len(files), Sizes: map[string]int64{}}
	blobs := map[string]bool{}
	for _, file := range files {
		copies := float64(len(file.Paths))
		if file.Object {
			copies++
		}
		if _, listed := result.Sizes[file.Asset]; listed || blobs[file.OID] || copies == 0 {
			return assetReferencesFailure("invalid asset list")
		}
		result.Sizes[file.Asset] = file.Size
		blobs[file.OID] = true
		size += float64(file.Size) * copies
		count += copies
	}
	if size > maxBytes || count > min(maxFiles, maxUploadedReferences) {
		return assetReferencesResult{Error: "the history is too large to rebuild", TooLarge: true}
	}
	return result
}

func UploadedReferencesJSON(path string, maxBytes, maxFiles float64) string {
	return uploadedReferences(path, maxBytes, maxFiles).encode()
}

func RebuildUploadedArchiveJSON(path, outputPath, assetDirs string) string {
	return rebuildReferencedArchive(path, outputPath, assetDirs, false).encode()
}
