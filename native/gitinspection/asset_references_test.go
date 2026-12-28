package gitinspection

import (
	"archive/zip"
	"bytes"
	"crypto/md5"
	"encoding/hex"
	"io"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"
)

func referenceFixture(t *testing.T) (string, []byte, []byte, string, string) {
	t.Helper()
	sound := bytes.Repeat([]byte("RIFF sound "), 400)
	costume := bytes.Repeat([]byte("<svg/>"), 300)
	repository := newTestRepository()
	soundOID := repository.object("blob", sound)
	costumeOID := repository.object("blob", costume)
	first := repository.commit(repository.tree("song.wav", soundOID), "", "First")
	second := repository.commit(repository.tree("cat.svg", costumeOID), first, "Second")
	path := historyFixture(t, repository, map[string]string{"main": second}, "main", "", "")
	files, manifest := readWorktreeFixture(t, path)
	files["Cat/assets/cat.svg"] = costume
	files["Cat/copy.svg"] = costume
	files["notes.txt"] = []byte("notes")
	manifest["worktree"] = true
	return writeWorktreeFixture(t, files, manifest), sound, costume, soundOID, costumeOID
}

func assetFolder(t *testing.T, files map[string][]byte) string {
	t.Helper()
	dir := t.TempDir()
	for name, body := range files {
		if err := os.WriteFile(filepath.Join(dir, name), body, 0o644); err != nil {
			t.Fatal(err)
		}
	}
	return dir
}

func archiveContents(t *testing.T, path string) map[string][]byte {
	t.Helper()
	reader, opened, err := openArchive(path)
	if err != nil {
		t.Fatal(err)
	}
	defer reader.Close()
	contents := map[string][]byte{}
	for _, item := range reader.File {
		if _, exists := contents[item.Name]; exists {
			t.Fatalf("%s is in the archive twice", item.Name)
		}
		if oid := looseObjectOID(item.Name); oid != "" {
			kind, body, ok := opened.readObject(oid)
			if !ok {
				t.Fatalf("object %s cannot be read", oid)
			}
			contents[item.Name] = append([]byte(kind+" "), body...)
			continue
		}
		source, err := item.Open()
		if err != nil {
			t.Fatal(err)
		}
		body, err := io.ReadAll(source)
		source.Close()
		if err != nil {
			t.Fatal(err)
		}
		contents[item.Name] = body
	}
	return contents
}

func assertSameArchive(t *testing.T, expected, actual string) {
	t.Helper()
	want, got := archiveContents(t, expected), archiveContents(t, actual)
	if len(want) != len(got) {
		t.Fatalf("expected %d entries, got %d", len(want), len(got))
	}
	for name, body := range want {
		if !bytes.Equal(body, got[name]) {
			t.Fatalf("%s changed", name)
		}
	}
}

func TestReferencedArchiveRebuildsTheSameHistory(t *testing.T) {
	path, sound, costume, soundOID, costumeOID := referenceFixture(t)
	soundName, costumeName := md5ext(sound, "wav"), md5ext(costume, "svg")
	candidates := HistoryAssetCandidates(path)
	if !candidates.OK || len(candidates.Candidates) != 2 {
		t.Fatalf("unexpected candidates: %+v", candidates)
	}
	for _, candidate := range candidates.Candidates {
		want, size := soundName, len(sound)
		if candidate.OID == costumeOID {
			want, size = costumeName, len(costume)
		}
		if !slices.Equal(candidate.Assets, []string{want}) || candidate.Size != int64(size) {
			t.Fatalf("unexpected candidate: %+v", candidate)
		}
	}
	stored := filepath.Join(t.TempDir(), "stored.mwp")
	written := WriteReferencedArchive(path, stored, map[string]string{soundOID: soundName, costumeOID: costumeName})
	if !written.OK || written.Files != 4 || len(written.Assets) != 2 {
		t.Fatalf("unexpected result: %+v", written)
	}
	kept := archiveContents(t, stored)
	for _, name := range []string{looseObjectName(soundOID), looseObjectName(costumeOID), "Cat/assets/cat.svg", "Cat/copy.svg"} {
		if kept[name] != nil {
			t.Fatalf("%s is still stored", name)
		}
	}
	listed := ReferencedAssets(stored)
	if !listed.OK || !slices.Equal(listed.Assets, written.Assets) {
		t.Fatalf("unexpected list: %+v", listed)
	}
	rebuilt := filepath.Join(t.TempDir(), "rebuilt.mwp")
	dirs := t.TempDir() + "\n" + assetFolder(t, map[string][]byte{soundName: sound, costumeName: costume})
	if result := RebuildReferencedArchive(stored, rebuilt, dirs); !result.OK || result.Files != 2 {
		t.Fatalf("could not rebuild: %+v", result)
	}
	assertSameArchive(t, path, rebuilt)
	if result := ValidateHistoryArchive("", rebuilt, filepath.Join(t.TempDir(), "valid.mwp"), "", "", ""); !result.OK {
		t.Fatalf("the rebuilt history is not valid: %s", result.Error)
	}
}

func TestRebuildRefusesMissingOrChangedAssets(t *testing.T) {
	path, sound, costume, soundOID, costumeOID := referenceFixture(t)
	soundName, costumeName := md5ext(sound, "wav"), md5ext(costume, "svg")
	stored := filepath.Join(t.TempDir(), "stored.mwp")
	WriteReferencedArchive(path, stored, map[string]string{soundOID: soundName, costumeOID: costumeName})
	changed := append([]byte{}, sound...)
	changed[0] = 'X'
	for name, files := range map[string]map[string][]byte{
		"missing": {costumeName: costume},
		"changed": {costumeName: costume, soundName: changed},
		"short":   {costumeName: costume, soundName: sound[:20]},
	} {
		rebuilt := filepath.Join(t.TempDir(), "rebuilt.mwp")
		result := RebuildReferencedArchive(stored, rebuilt, assetFolder(t, files))
		if result.OK || !slices.Equal(result.Missing, []string{soundName}) {
			t.Fatalf("%s: unexpected result: %+v", name, result)
		}
		if _, err := os.Stat(rebuilt); !os.IsNotExist(err) {
			t.Fatalf("%s: a broken archive was left behind", name)
		}
	}
}

func TestReferencesNeedTheSameContent(t *testing.T) {
	path, sound, costume, soundOID, _ := referenceFixture(t)
	stored := filepath.Join(t.TempDir(), "stored.mwp")
	if result := WriteReferencedArchive(path, stored, map[string]string{soundOID: md5ext(costume, "wav")}); !result.OK || result.Files != 0 {
		t.Fatalf("a file with another digest was referenced: %+v", result)
	}
	if _, err := os.Stat(stored); !os.IsNotExist(err) {
		t.Fatal("an archive without references was written")
	}
	if result := WriteReferencedArchive(path, stored, map[string]string{soundOID: "../" + md5ext(sound, "wav")}); result.OK {
		t.Fatal("an unsafe asset name was accepted")
	}
	if BlobOID(filepath.Join(assetFolder(t, map[string][]byte{"song": sound}), "song")) != soundOID {
		t.Fatal("the blob ID of a file differs from Git's")
	}
}

func TestReferenceListIsValidated(t *testing.T) {
	name := strings.Repeat("a", 32) + ".wav"
	oid := strings.Repeat("b", 40)
	for label, listing := range map[string]string{
		"version":  `{"version":2,"files":[]}`,
		"asset":    `{"version":1,"files":[{"asset":"../secret","oid":"` + oid + `","size":600,"object":true}]}`,
		"path":     `{"version":1,"files":[{"asset":"` + name + `","oid":"` + oid + `","size":600,"paths":["../up.wav"]}]}`,
		"git path": `{"version":1,"files":[{"asset":"` + name + `","oid":"` + oid + `","size":600,"paths":[".git/config"]}]}`,
		"twice":    `{"version":1,"files":[{"asset":"` + name + `","oid":"` + oid + `","size":600,"paths":["a.wav","a.wav"]}]}`,
		"taken":    `{"version":1,"files":[{"asset":"` + name + `","oid":"` + oid + `","size":600,"paths":["kept.txt"]}]}`,
	} {
		path := writeWorktreeFixture(t, map[string][]byte{assetReferencesEntry: []byte(listing), "kept.txt": []byte("kept")}, nil)
		if result := RebuildReferencedArchive(path, filepath.Join(t.TempDir(), "out.mwp"), t.TempDir()); result.OK || len(result.Missing) > 0 {
			t.Fatalf("%s: accepted: %+v", label, result)
		}
	}
	if result := ReferencedAssets(writeWorktreeFixture(t, map[string][]byte{"a": []byte("b")}, nil)); result.OK {
		t.Fatal("an archive without a list was accepted")
	}
}

func TestUploadedAssetListIsDropped(t *testing.T) {
	path, _, _, _, _ := referenceFixture(t)
	files, manifest := readWorktreeFixture(t, path)
	files[assetReferencesEntry] = []byte(`{"version":1,"files":[]}`)
	output := filepath.Join(t.TempDir(), "valid.mwp")
	if result := ValidateHistoryArchive("", writeWorktreeFixture(t, files, manifest), output, "", "", ""); !result.OK {
		t.Fatal(result.Error)
	}
	reader, err := zip.OpenReader(output)
	if err != nil {
		t.Fatal(err)
	}
	defer reader.Close()
	for _, item := range reader.File {
		if item.Name == assetReferencesEntry {
			t.Fatal("an uploaded asset list was kept")
		}
	}
}

func TestReferencedArchiveKeepsFilesItCannotName(t *testing.T) {
	costume := bytes.Repeat([]byte("<svg/>"), 300)
	path := filepath.Join(t.TempDir(), "odd.mwp")
	err := writeArchiveFile(path, true, func(writer *zip.Writer) error {
		for _, name := range []string{"cat\xff.svg", "cat\xfe.svg", "cat.svg"} {
			destination, err := writer.CreateHeader(&zip.FileHeader{Name: name, NonUTF8: true})
			if err != nil {
				return err
			}
			if _, err := destination.Write(costume); err != nil {
				return err
			}
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	digest := md5.Sum(costume)
	asset := hex.EncodeToString(digest[:]) + ".svg"
	hasher := blobHasher(int64(len(costume)))
	hasher.Write(costume)
	stored := filepath.Join(t.TempDir(), "stored.mwp")
	written := WriteReferencedArchive(path, stored, map[string]string{hex.EncodeToString(hasher.Sum(nil)): asset})
	if !written.OK || written.Files != 1 {
		t.Fatalf("only the readable name should be left out: %+v", written)
	}
	rebuilt := filepath.Join(t.TempDir(), "rebuilt.mwp")
	if result := RebuildReferencedArchive(stored, rebuilt, assetFolder(t, map[string][]byte{asset: costume})); !result.OK {
		t.Fatalf("rebuild failed: %+v", result)
	}
	reader, err := zip.OpenReader(rebuilt)
	if err != nil {
		t.Fatal(err)
	}
	defer reader.Close()
	names := []string{}
	for _, item := range reader.File {
		names = append(names, item.Name)
	}
	slices.Sort(names)
	if !slices.Equal(names, []string{"cat.svg", "cat\xfe.svg", "cat\xff.svg"}) {
		t.Fatalf("names changed: %q", names)
	}
}
