package gitinspection

import (
	"archive/zip"
	"bytes"
)

func HasAssetReferences(data []byte) bool {
	reader, err := zip.NewReader(bytes.NewReader(data), int64(len(data)))
	if err != nil {
		return false
	}
	for _, item := range reader.File {
		if item.Name == assetReferencesEntry {
			return true
		}
	}
	return false
}

func uploadedReferences(path string, maxBytes, maxFiles float64) assetReferencesResult {
	reader, err := zip.OpenReader(path)
	if err != nil {
		return assetReferencesFailure("invalid history archive")
	}
	defer reader.Close()
	files, err := readAssetReferences(reader.File)
	if err != nil {
		return assetReferencesFailure(err.Error())
	}
	var size, count float64
	for _, item := range reader.File {
		size += float64(item.UncompressedSize64)
		count++
	}
	for _, file := range files {
		copies := float64(len(file.Paths))
		if file.Object {
			copies++
		}
		size += float64(file.Size) * copies
		count += copies
	}
	if size > maxBytes || count > maxFiles {
		return assetReferencesFailure("the history is too large")
	}
	return ReferencedAssets(path)
}

func UploadedReferencesJSON(path string, maxBytes, maxFiles float64) string {
	return uploadedReferences(path, maxBytes, maxFiles).encode()
}

func RebuildUploadedArchiveJSON(path, outputPath, assetDirs string) string {
	return rebuildReferencedArchive(path, outputPath, assetDirs, false).encode()
}
