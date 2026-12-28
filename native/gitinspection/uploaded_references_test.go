package gitinspection

import (
	"os"
	"path/filepath"
	"slices"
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
	if !listed.OK || !slices.Equal(listed.Assets, written.Assets) {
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
	if uploadedReferences(stored, 1<<20, float64(len(contents)-1)).OK {
		t.Fatal("accepted a history that grows past the file limit")
	}
	if uploadedReferences(stored, float64(len(sound)+3*len(costume)-1), 1000).OK {
		t.Fatal("accepted a history that grows past the size limit")
	}
	if uploadedReferences(path, 1<<20, 1000).OK {
		t.Fatal("accepted a history without a list")
	}
}
