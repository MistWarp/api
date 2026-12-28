package gitinspection

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestUploadedReferencesRebuildTheFullHistory(t *testing.T) {
	path, sound, costume, soundOID, costumeOID := referenceFixture(t)
	soundName, costumeName := md5ext(sound, "wav"), md5ext(costume, "svg")
	stored := filepath.Join(t.TempDir(), "sent.mwp")
	written := WriteReferencedArchive(path, stored, map[string]string{soundOID: soundName, costumeOID: costumeName})
	if !written.OK {
		t.Fatal(written.Error)
	}
	sent, err := os.ReadFile(stored)
	if err != nil {
		t.Fatal(err)
	}
	full, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	if !HasAssetReferences(sent) || HasAssetReferences(full) || HasAssetReferences([]byte("not a zip")) {
		t.Fatal("only a history that names stored files should be recognised")
	}
	listed := uploadedReferences(stored, 1<<20, 1000)
	if !listed.OK || len(listed.Sizes) != 2 || listed.Sizes[soundName] != int64(len(sound)) || listed.Sizes[costumeName] != int64(len(costume)) {
		t.Fatalf("unexpected list: %+v", listed)
	}
	rebuilt := filepath.Join(t.TempDir(), "rebuilt.mwp")
	files := map[string][]byte{soundName: sound, costumeName: costume}
	if result := rebuildReferencedArchive(stored, rebuilt, assetFolder(t, files), false); !result.OK {
		t.Fatalf("could not rebuild: %+v", result)
	}
	assertSameArchive(t, path, rebuilt)
}

func TestUploadedReferencesCountTheRebuiltSize(t *testing.T) {
	path, sound, costume, soundOID, costumeOID := referenceFixture(t)
	stored := filepath.Join(t.TempDir(), "sent.mwp")
	written := WriteReferencedArchive(path, stored, map[string]string{soundOID: md5ext(sound, "wav"), costumeOID: md5ext(costume, "svg")})
	if !written.OK {
		t.Fatal(written.Error)
	}
	contents := archiveContents(t, path)
	if result := uploadedReferences(stored, 1<<20, float64(len(contents)-1)); result.OK || !result.TooLarge {
		t.Fatal("accepted a history that grows past the file limit")
	}
	if result := uploadedReferences(stored, float64(len(sound)+3*len(costume)-1), 1000); result.OK || !result.TooLarge {
		t.Fatal("accepted a history that grows past the size limit")
	}
	if uploadedReferences(path, 1<<20, 1000).OK {
		t.Fatal("accepted a history without a list")
	}
}

func TestUploadedReferencesRefuseListsThatOnlyMakeWork(t *testing.T) {
	entry := func(asset, oid, copies string) string {
		return `{"asset":"` + strings.Repeat(asset, 32) + `.svg","oid":"` + strings.Repeat(oid, 40) + `","size":600` + copies + `}`
	}
	path := `,"paths":["a.svg"]`
	for label, files := range map[string]string{
		"nothing to put back": entry("a", "b", ""),
		"same asset twice":    entry("a", "b", path) + "," + entry("a", "c", `,"object":true`),
		"same blob twice":     entry("a", "b", path) + "," + entry("d", "b", `,"object":true`),
		"too many":            strings.Repeat("{},", maxUploadedReferences+1) + "{}",
		"too many numbers":    strings.Repeat("0,", maxUploadedReferences+1) + "0",
		"too long":            entry("a", "b", `,"paths":["`+strings.Repeat("a", maxUploadedReferencesBytes)+`"]`),
	} {
		archive := writeWorktreeFixture(t, map[string][]byte{assetReferencesEntry: []byte(`{"version":1,"files":[` + files + `]}`)}, nil)
		if result := uploadedReferences(archive, 1<<30, 1<<30); result.OK || result.TooLarge {
			t.Fatalf("%s: %+v", label, result)
		}
	}
	archive := writeWorktreeFixture(t, map[string][]byte{assetReferencesEntry: []byte(`{"version":1,"files":[` + entry("a", "b", path) + `]}`)}, nil)
	if result := uploadedReferences(archive, 1<<30, 1<<30); !result.OK {
		t.Fatalf("a proper list was refused: %+v", result)
	}
}
