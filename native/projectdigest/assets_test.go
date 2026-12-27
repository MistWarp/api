package projectdigest

import (
	"compress/gzip"
	"os"
	"path/filepath"
	"testing"
)

func TestAssetNames(t *testing.T) {
	project := `{"targets":[{"costumes":[{"md5ext":"b.svg"}],"sounds":[{"assetId":"a","dataFormat":"wav"},{"md5ext":"b.svg"}]}],"meta":{"md5ext":5}}`
	dir := t.TempDir()
	plain, packed, broken := filepath.Join(dir, "plain"), filepath.Join(dir, "packed"), filepath.Join(dir, "broken")
	os.WriteFile(plain, []byte(project), 0o644)
	os.WriteFile(broken, []byte(project[:40]), 0o644)
	file, _ := os.Create(packed)
	writer := gzip.NewWriter(file)
	writer.Write([]byte(project))
	writer.Close()
	file.Close()
	for _, path := range []string{plain, packed} {
		if got := AssetNamesJSON(path); got != `{"assets":["a.wav","b.svg"],"ok":true}` {
			t.Fatalf("unexpected names: %s", got)
		}
	}
	for _, path := range []string{broken, filepath.Join(dir, "missing")} {
		if got := AssetNamesJSON(path); got != `{"ok":false}` {
			t.Fatalf("an unreadable project was accepted: %s", got)
		}
	}
}
