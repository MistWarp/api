package gitinspection

import (
	"archive/zip"
	"bytes"
	"compress/zlib"
	"crypto/md5"
	"crypto/sha1"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"hash"
	"io"
	"os"
	"path/filepath"
	"runtime"
	"sort"
	"strings"
	"unicode/utf8"
)

const (
	assetReferencesEntry   = ".git/mistwarp-assets.json"
	assetReferencesVersion = 1
	minReferencedBytes     = 512
	maxReferencesBytes     = 64 << 20
)

type assetReference struct {
	Asset  string   `json:"asset"`
	OID    string   `json:"oid"`
	Size   int64    `json:"size"`
	Object bool     `json:"object,omitempty"`
	Paths  []string `json:"paths,omitempty"`
}

type assetReferences struct {
	Version int              `json:"version"`
	Files   []assetReference `json:"files"`
}

type assetCandidate struct {
	OID    string   `json:"oid"`
	Size   int64    `json:"size"`
	Assets []string `json:"assets"`
}

type assetReferencesResult struct {
	OK         bool             `json:"ok"`
	Error      string           `json:"error,omitempty"`
	Assets     []string         `json:"assets,omitempty"`
	Missing    []string         `json:"missing,omitempty"`
	Candidates []assetCandidate `json:"candidates,omitempty"`
	Files      int              `json:"files"`
	Sizes      map[string]int64 `json:"sizes,omitempty"`
	TooLarge   bool             `json:"tooLarge,omitempty"`
}

type hashedFile struct {
	oid    string
	digest string
	size   int64
	blob   bool
}

func (result assetReferencesResult) encode() string {
	encoded, _ := json.Marshal(result)
	return string(encoded)
}

func assetReferencesFailure(message string) assetReferencesResult {
	return assetReferencesResult{Error: message}
}

func blobHasher(size int64) hash.Hash {
	hasher := sha1.New()
	fmt.Fprintf(hasher, "blob %d\x00", size)
	return hasher
}

func looseObjectOID(name string) string {
	parts := strings.Split(strings.TrimPrefix(name, ".git/objects/"), "/")
	if !strings.HasPrefix(name, ".git/objects/") || len(parts) != 2 || len(parts[0]) != 2 {
		return ""
	}
	oid := parts[0] + parts[1]
	if !validRestoreOID(oid) {
		return ""
	}
	return oid
}

func looseObjectName(oid string) string {
	return ".git/objects/" + oid[:2] + "/" + oid[2:]
}

func hashLooseObject(item *zip.File) (hashedFile, error) {
	source, err := item.Open()
	if err != nil {
		return hashedFile{}, err
	}
	defer source.Close()
	inflater, err := zlib.NewReader(source)
	if err != nil {
		return hashedFile{}, err
	}
	defer inflater.Close()
	buffer := make([]byte, 64)
	read, err := io.ReadFull(inflater, buffer)
	if err != nil && err != io.ErrUnexpectedEOF {
		return hashedFile{}, err
	}
	buffer = buffer[:read]
	if !bytes.HasPrefix(buffer, []byte("blob ")) {
		return hashedFile{}, nil
	}
	end := bytes.IndexByte(buffer, 0)
	if end < 0 {
		return hashedFile{}, fmt.Errorf("invalid object header")
	}
	oid, digest := sha1.New(), md5.New()
	oid.Write(buffer)
	digest.Write(buffer[end+1:])
	copied, err := io.Copy(io.MultiWriter(oid, digest), io.LimitReader(inflater, maxObjectBytes))
	if err != nil {
		return hashedFile{}, err
	}
	size := int64(read-end-1) + copied
	if string(buffer[:end]) != fmt.Sprintf("blob %d", size) {
		return hashedFile{}, fmt.Errorf("invalid object size")
	}
	return hashedFile{oid: hex.EncodeToString(oid.Sum(nil)), digest: hex.EncodeToString(digest.Sum(nil)), size: size, blob: true}, nil
}

func hashWorktreeFile(item *zip.File) (hashedFile, error) {
	source, err := item.Open()
	if err != nil {
		return hashedFile{}, err
	}
	defer source.Close()
	size := int64(item.UncompressedSize64)
	oid, digest := blobHasher(size), md5.New()
	copied, err := io.Copy(io.MultiWriter(oid, digest), io.LimitReader(source, maxObjectBytes))
	if err != nil {
		return hashedFile{}, err
	}
	if copied != size {
		return hashedFile{}, fmt.Errorf("invalid file size")
	}
	return hashedFile{oid: hex.EncodeToString(oid.Sum(nil)), digest: hex.EncodeToString(digest.Sum(nil)), size: size, blob: true}, nil
}

func assetExtension(path string) string {
	extension := strings.ToLower(strings.TrimPrefix(filepath.Ext(path), "."))
	switch extension {
	case "bmp", "gif", "jpeg", "jpg", "mp3", "ogg", "otf", "png", "svg", "ttf", "wav", "woff", "woff2":
		return extension
	}
	return ""
}

func (a archive) blobExtensions() map[string]map[string]bool {
	extensions := map[string]map[string]bool{}
	for name := range a.objects {
		oid := looseObjectOID(name)
		if oid == "" || a.objectKind(oid) != "tree" {
			continue
		}
		_, body, ok := a.readObject(oid)
		if !ok {
			continue
		}
		entries, ok := parseTreeEntries(body)
		if !ok {
			continue
		}
		for _, entry := range entries {
			extension := assetExtension(entry.name)
			if treeMode(entry.mode) || extension == "" {
				continue
			}
			if extensions[entry.oid] == nil {
				extensions[entry.oid] = map[string]bool{}
			}
			extensions[entry.oid][extension] = true
		}
	}
	return extensions
}

func worktreeAssetExtension(name string) string {
	if !utf8.ValidString(name) {
		return ""
	}
	return assetExtension(name)
}

func HistoryAssetCandidates(path string) assetReferencesResult {
	reader, opened, err := openArchive(path)
	if err != nil {
		return assetReferencesFailure("invalid history archive")
	}
	defer reader.Close()
	extensions := opened.blobExtensions()
	names := map[string]map[string]bool{}
	sizes := map[string]int64{}
	add := func(file hashedFile, extension string) {
		name := file.digest + "." + extension
		if !worktreeAssetName.MatchString(name) {
			return
		}
		if names[file.oid] == nil {
			names[file.oid] = map[string]bool{}
		}
		names[file.oid][name] = true
		sizes[file.oid] = file.size
	}
	for name, item := range opened.objects {
		oid := looseObjectOID(name)
		if oid == "" || len(extensions[oid]) == 0 {
			continue
		}
		file, err := hashLooseObject(item)
		if err != nil {
			return assetReferencesFailure("invalid history object")
		}
		if !file.blob || file.size < minReferencedBytes || file.oid != oid {
			continue
		}
		for extension := range extensions[oid] {
			add(file, extension)
		}
	}
	for name, item := range opened.worktree {
		extension := worktreeAssetExtension(name)
		if extension == "" || item.UncompressedSize64 < minReferencedBytes || item.UncompressedSize64 > maxObjectBytes {
			continue
		}
		file, err := hashWorktreeFile(item)
		if err != nil {
			return assetReferencesFailure("invalid project file")
		}
		add(file, extension)
	}
	result := assetReferencesResult{OK: true, Candidates: []assetCandidate{}}
	for oid, found := range names {
		candidate := assetCandidate{OID: oid, Size: sizes[oid]}
		for name := range found {
			candidate.Assets = append(candidate.Assets, name)
		}
		sort.Strings(candidate.Assets)
		result.Candidates = append(result.Candidates, candidate)
	}
	sort.Slice(result.Candidates, func(i, j int) bool { return result.Candidates[i].OID < result.Candidates[j].OID })
	return result
}

func HistoryAssetCandidatesJSON(path string) string {
	return HistoryAssetCandidates(path).encode()
}

func BlobOID(path string) string {
	file, err := os.Open(path)
	if err != nil {
		return ""
	}
	defer file.Close()
	info, err := file.Stat()
	if err != nil || info.Size() > maxObjectBytes {
		return ""
	}
	hasher := blobHasher(info.Size())
	copied, err := io.Copy(hasher, file)
	if err != nil || copied != info.Size() {
		return ""
	}
	return hex.EncodeToString(hasher.Sum(nil))
}

func copyRawEntry(writer *zip.Writer, item *zip.File) error {
	source, err := item.OpenRaw()
	if err != nil {
		return err
	}
	header := item.FileHeader
	destination, err := writer.CreateRaw(&header)
	if err != nil {
		return err
	}
	_, err = io.Copy(destination, source)
	return err
}

func writeArchiveFile(path string, durable bool, write func(*zip.Writer) error) (err error) {
	output, err := os.Create(path)
	if err != nil {
		return err
	}
	writer := zip.NewWriter(output)
	err = write(writer)
	if closeErr := writer.Close(); err == nil {
		err = closeErr
	}
	if err == nil && durable {
		err = output.Sync()
	}
	if closeErr := output.Close(); err == nil {
		err = closeErr
	}
	if err != nil {
		os.Remove(path)
	}
	return err
}

func WriteReferencedArchive(path, outputPath string, assetsByOID map[string]string) assetReferencesResult {
	reader, opened, err := openArchive(path)
	if err != nil {
		return assetReferencesFailure("invalid history archive")
	}
	defer reader.Close()
	for oid, name := range assetsByOID {
		if !validRestoreOID(oid) || !worktreeAssetName.MatchString(name) {
			return assetReferencesFailure("invalid asset reference")
		}
	}
	references := map[string]*assetReference{}
	reference := func(file hashedFile) *assetReference {
		if references[file.oid] == nil {
			references[file.oid] = &assetReference{Asset: assetsByOID[file.oid], OID: file.oid, Size: file.size}
		}
		return references[file.oid]
	}
	omitted := map[string]bool{}
	for name, item := range opened.objects {
		oid := looseObjectOID(name)
		if oid == "" || assetsByOID[oid] == "" {
			continue
		}
		file, err := hashLooseObject(item)
		if err != nil {
			return assetReferencesFailure("invalid history object")
		}
		if !file.blob || file.oid != oid || file.digest != assetsByOID[oid][:32] {
			continue
		}
		reference(file).Object = true
		omitted[name] = true
	}
	for name, item := range opened.worktree {
		if worktreeAssetExtension(name) == "" || item.UncompressedSize64 < minReferencedBytes || item.UncompressedSize64 > maxObjectBytes {
			continue
		}
		file, err := hashWorktreeFile(item)
		if err != nil {
			return assetReferencesFailure("invalid project file")
		}
		if assetsByOID[file.oid] == "" || file.digest != assetsByOID[file.oid][:32] {
			continue
		}
		entry := reference(file)
		entry.Paths = append(entry.Paths, name)
		omitted[name] = true
	}
	result := assetReferencesResult{OK: true, Files: len(omitted)}
	if len(omitted) == 0 {
		return result
	}
	listing := assetReferences{Version: assetReferencesVersion}
	assets := map[string]bool{}
	for _, entry := range references {
		sort.Strings(entry.Paths)
		listing.Files = append(listing.Files, *entry)
		assets[entry.Asset] = true
	}
	sort.Slice(listing.Files, func(i, j int) bool { return listing.Files[i].OID < listing.Files[j].OID })
	for name := range assets {
		result.Assets = append(result.Assets, name)
	}
	sort.Strings(result.Assets)
	encoded, err := json.Marshal(listing)
	if err != nil {
		return assetReferencesFailure("could not list the referenced assets")
	}
	err = writeArchiveFile(outputPath, false, func(writer *zip.Writer) error {
		for _, item := range reader.File {
			if omitted[item.Name] || item.Name == assetReferencesEntry {
				continue
			}
			if err := copyRawEntry(writer, item); err != nil {
				return err
			}
		}
		destination, err := writer.Create(assetReferencesEntry)
		if err != nil {
			return err
		}
		_, err = destination.Write(encoded)
		return err
	})
	if err != nil {
		return assetReferencesFailure("could not write the history archive")
	}
	return result
}

func WriteReferencedArchiveJSON(path, outputPath, assetsByOID string) string {
	accepted := map[string]string{}
	if json.Unmarshal([]byte(assetsByOID), &accepted) != nil {
		return assetReferencesFailure("invalid asset references").encode()
	}
	return WriteReferencedArchive(path, outputPath, accepted).encode()
}

func readAssetReferences(files []*zip.File) ([]assetReference, error) {
	present := map[string]bool{}
	var listed *zip.File
	for _, item := range files {
		present[item.Name] = true
		if item.Name == assetReferencesEntry {
			listed = item
		}
	}
	if listed == nil || listed.UncompressedSize64 > maxReferencesBytes {
		return nil, fmt.Errorf("the archive has no asset list")
	}
	source, err := listed.Open()
	if err != nil {
		return nil, err
	}
	defer source.Close()
	raw, err := io.ReadAll(io.LimitReader(source, maxReferencesBytes))
	if err != nil {
		return nil, err
	}
	listing := assetReferences{}
	if err := json.Unmarshal(raw, &listing); err != nil {
		return nil, err
	}
	if listing.Version != assetReferencesVersion {
		return nil, fmt.Errorf("unsupported asset list version")
	}
	for _, file := range listing.Files {
		if !validRestoreOID(file.OID) || !worktreeAssetName.MatchString(file.Asset) || file.Size < 0 || file.Size > maxObjectBytes {
			return nil, fmt.Errorf("invalid asset list")
		}
		names := append([]string{}, file.Paths...)
		if file.Object {
			names = append(names, looseObjectName(file.OID))
		}
		for _, name := range names {
			if present[name] || !strings.HasPrefix(name, ".git/objects/") && !safeWorktreePath(name) {
				return nil, fmt.Errorf("invalid asset list")
			}
			present[name] = true
		}
	}
	return listing.Files, nil
}

func ReferencedAssets(path string) assetReferencesResult {
	reader, err := zip.OpenReader(path)
	if err != nil {
		return assetReferencesFailure("invalid history archive")
	}
	defer reader.Close()
	files, err := readAssetReferences(reader.File)
	if err != nil {
		return assetReferencesFailure(err.Error())
	}
	assets := map[string]bool{}
	for _, file := range files {
		assets[file.Asset] = true
	}
	result := assetReferencesResult{OK: true, Assets: []string{}, Files: len(files)}
	for name := range assets {
		result.Assets = append(result.Assets, name)
	}
	sort.Strings(result.Assets)
	return result
}

func ReferencedAssetsJSON(path string) string {
	return ReferencedAssets(path).encode()
}

type rebuiltFile struct {
	body   []byte
	object []byte
	err    error
}

func rebuildReferencedFile(file assetReference, dirs []string) rebuiltFile {
	for _, dir := range dirs {
		path := filepath.Join(dir, file.Asset)
		if info, err := os.Stat(path); err != nil || info.Size() != file.Size {
			continue
		}
		body, err := os.ReadFile(path)
		if err != nil || int64(len(body)) != file.Size {
			continue
		}
		hasher := blobHasher(file.Size)
		hasher.Write(body)
		if hex.EncodeToString(hasher.Sum(nil)) != file.OID {
			continue
		}
		rebuilt := rebuiltFile{body: body}
		if file.Object {
			var compressed bytes.Buffer
			compressor, _ := zlib.NewWriterLevel(&compressed, zlib.DefaultCompression)
			fmt.Fprintf(compressor, "blob %d\x00", file.Size)
			compressor.Write(body)
			rebuilt.err = compressor.Close()
			rebuilt.object = compressed.Bytes()
		}
		return rebuilt
	}
	return rebuiltFile{err: os.ErrNotExist}
}

func RebuildReferencedArchive(path, outputPath, assetDirs string) assetReferencesResult {
	return rebuildReferencedArchive(path, outputPath, assetDirs, true)
}

func rebuildReferencedArchive(path, outputPath, assetDirs string, durable bool) assetReferencesResult {
	reader, err := zip.OpenReader(path)
	if err != nil {
		return assetReferencesFailure("invalid history archive")
	}
	defer reader.Close()
	files, err := readAssetReferences(reader.File)
	if err != nil {
		return assetReferencesFailure(err.Error())
	}
	dirs := []string{}
	for _, dir := range strings.Split(assetDirs, "\n") {
		if dir = strings.TrimSpace(dir); dir != "" {
			dirs = append(dirs, dir)
		}
	}
	missing := []string{}
	written := 0
	err = writeArchiveFile(outputPath, durable, func(writer *zip.Writer) error {
		for _, item := range reader.File {
			if item.Name == assetReferencesEntry {
				continue
			}
			if err := copyRawEntry(writer, item); err != nil {
				return err
			}
		}
		workers := max(1, min(4, runtime.NumCPU()/2))
		pending := make([]chan rebuiltFile, len(files))
		slots := make(chan struct{}, workers)
		stop := make(chan struct{})
		defer close(stop)
		for index := range files {
			pending[index] = make(chan rebuiltFile, 1)
		}
		go func() {
			for index, file := range files {
				select {
				case slots <- struct{}{}:
				case <-stop:
					return
				}
				go func() { pending[index] <- rebuildReferencedFile(file, dirs) }()
			}
		}()
		for index, file := range files {
			rebuilt := <-pending[index]
			<-slots
			if rebuilt.err != nil {
				missing = append(missing, file.Asset)
				continue
			}
			if len(missing) > 0 {
				continue
			}
			if err := writeRebuiltFile(writer, file, rebuilt); err != nil {
				return err
			}
			written++
		}
		if len(missing) > 0 {
			return fmt.Errorf("stored assets are missing")
		}
		return nil
	})
	if err != nil {
		return assetReferencesResult{Error: err.Error(), Missing: missing}
	}
	return assetReferencesResult{OK: true, Files: written}
}

func writeRebuiltFile(writer *zip.Writer, file assetReference, rebuilt rebuiltFile) error {
	if file.Object {
		destination, err := writer.CreateHeader(&zip.FileHeader{Name: looseObjectName(file.OID), Method: zip.Store})
		if err != nil {
			return err
		}
		if _, err := destination.Write(rebuilt.object); err != nil {
			return err
		}
	}
	for _, name := range file.Paths {
		destination, err := writer.CreateHeader(&zip.FileHeader{Name: name, Method: compressWorktreeAsset(name)})
		if err != nil {
			return err
		}
		if _, err := destination.Write(rebuilt.body); err != nil {
			return err
		}
	}
	return nil
}

func RebuildReferencedArchiveJSON(path, outputPath, assetDirs string) string {
	return RebuildReferencedArchive(path, outputPath, assetDirs).encode()
}
