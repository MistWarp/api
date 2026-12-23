package thumbnails

import (
	"image"
	"image/color"
	"image/png"
	"math/rand"
	"os"
	"path/filepath"
	"sync"
	"testing"
	"time"
)

func writeSource(t *testing.T, path string, width, height int, alpha uint8) {
	t.Helper()
	picture := image.NewNRGBA(image.Rect(0, 0, width, height))
	random := rand.New(rand.NewSource(1))
	for y := range height {
		for x := range width {
			picture.Set(x, y, color.NRGBA{uint8(random.Intn(256)), uint8(x), uint8(y), alpha})
		}
	}
	file, err := os.Create(path)
	if err != nil {
		t.Fatal(err)
	}
	defer file.Close()
	if err := png.Encode(file, picture); err != nil {
		t.Fatal(err)
	}
}

func size(t *testing.T, path string) image.Config {
	t.Helper()
	file, err := os.Open(path)
	if err != nil {
		t.Fatal(err)
	}
	defer file.Close()
	config, _, err := image.DecodeConfig(file)
	if err != nil {
		t.Fatal(err)
	}
	return config
}

func TestWidthRoundsUpToAKnownSize(t *testing.T) {
	for requested, want := range map[string]int{"": 0, "abc": 0, "0": 0, "-5": 0, "1": 240, "240": 240, "241": 480, "480": 480, "481": 0, "9999": 0} {
		if got := Width(requested); got != want {
			t.Errorf("Width(%q) = %d, want %d", requested, got, want)
		}
	}
}

func TestVariantShrinksOpaqueImagesToJPEG(t *testing.T) {
	dir := t.TempDir()
	source := filepath.Join(dir, "p1.png")
	writeSource(t, source, 960, 720, 255)
	path := Variant(source, filepath.Join(dir, "small"), "p1", "240")
	if path == source {
		t.Fatal("expected a smaller file")
	}
	if config := size(t, path); config.Width != 240 || config.Height != 180 {
		t.Errorf("got %dx%d", config.Width, config.Height)
	}
	if kind := ContentType(path); kind != "image/jpeg" {
		t.Errorf("got %s", kind)
	}
}

func TestVariantKeepsTransparency(t *testing.T) {
	dir := t.TempDir()
	source := filepath.Join(dir, "p1.png")
	writeSource(t, source, 960, 720, 120)
	path := Variant(source, filepath.Join(dir, "small"), "p1", "240")
	if path == source || ContentType(path) != "image/png" {
		t.Fatalf("got %s as %s", path, ContentType(path))
	}
}

func TestVariantFallsBackToTheSource(t *testing.T) {
	dir := t.TempDir()
	small := filepath.Join(dir, "small")
	broken := filepath.Join(dir, "broken.png")
	if err := os.WriteFile(broken, []byte("not an image"), 0o644); err != nil {
		t.Fatal(err)
	}
	if got := Variant(broken, small, "broken", "240"); got != broken {
		t.Errorf("a broken image gave %s", got)
	}
	source := filepath.Join(dir, "p1.png")
	writeSource(t, source, 64, 48, 255)
	if got := Variant(source, small, "p1", "0"); got != source {
		t.Errorf("no width gave %s", got)
	}
}

func TestVariantFollowsANewSource(t *testing.T) {
	dir := t.TempDir()
	source := filepath.Join(dir, "p1.png")
	small := filepath.Join(dir, "small")
	writeSource(t, source, 960, 720, 255)
	first := Variant(source, small, "p1", "240")
	writeSource(t, source, 960, 480, 255)
	older := time.Now().Add(-time.Hour)
	if err := os.Chtimes(source, older, older); err != nil {
		t.Fatal(err)
	}
	second := Variant(source, small, "p1", "240")
	if first != second || size(t, second).Height != 120 {
		t.Errorf("the variant was not replaced")
	}
	Remove(small, "p1")
	if _, err := os.Stat(second); !os.IsNotExist(err) {
		t.Errorf("the variant was not removed")
	}
}

func TestVariantHandlesConcurrentRequests(t *testing.T) {
	dir := t.TempDir()
	source := filepath.Join(dir, "p1.png")
	writeSource(t, source, 960, 720, 255)
	var group sync.WaitGroup
	for range 20 {
		group.Go(func() {
			if Variant(source, filepath.Join(dir, "small"), "p1", "480") == source {
				t.Error("expected a smaller file")
			}
		})
	}
	group.Wait()
}
