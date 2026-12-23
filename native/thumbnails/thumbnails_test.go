package thumbnails

import (
	"bytes"
	"image"
	"image/color"
	"image/jpeg"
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

func TestVariantRemembersImagesItCannotRead(t *testing.T) {
	dir := t.TempDir()
	source := filepath.Join(dir, "p1.png")
	writeSource(t, source, 960, 720, 255)
	whole, err := os.ReadFile(source)
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(source, whole[:len(whole)/2], 0o644); err != nil {
		t.Fatal(err)
	}
	small := filepath.Join(dir, "small")
	if got := Variant(source, small, "p1", "240"); got != source {
		t.Fatalf("a broken image gave %q", got)
	}
	info, err := os.Stat(source)
	if err != nil {
		t.Fatal(err)
	}
	if !failed(variantPath(small, "p1", 240), info) {
		t.Fatal("the failure was not remembered")
	}
	if err := os.WriteFile(source, whole, 0o644); err != nil {
		t.Fatal(err)
	}
	later := info.ModTime().Add(time.Minute)
	if err := os.Chtimes(source, later, later); err != nil {
		t.Fatal(err)
	}
	if got := Variant(source, small, "p1", "240"); got == source {
		t.Fatal("a repaired image was not resized")
	}
}

func TestVariantGivesTheSourceWhenBusyButServesReadyCopies(t *testing.T) {
	dir := t.TempDir()
	small := filepath.Join(dir, "small")
	ready := filepath.Join(dir, "ready.png")
	writeSource(t, ready, 960, 720, 255)
	copied := Variant(ready, small, "ready", "240")
	waiting := filepath.Join(dir, "waiting.png")
	writeSource(t, waiting, 960, 720, 255)
	for range cap(slots) {
		slots <- struct{}{}
	}
	defer func() {
		for range cap(slots) {
			<-slots
		}
	}()
	if got := Variant(ready, small, "ready", "240"); got != copied || got == ready {
		t.Fatalf("a ready copy gave %q", got)
	}
	if got := Variant(waiting, small, "waiting", "240"); got != waiting {
		t.Fatalf("a busy resizer gave %q", got)
	}
}

func TestVariantKeepsPhotosWithOrientation(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "photo.png")
	var plain bytes.Buffer
	if err := jpeg.Encode(&plain, image.NewRGBA(image.Rect(0, 0, 960, 720)), nil); err != nil {
		t.Fatal(err)
	}
	exif := append([]byte{0xff, 0xd8, 0xff, 0xe1, 0, 8}, []byte("Exif\x00\x00")...)
	if err := os.WriteFile(path, append(exif, plain.Bytes()[2:]...), 0o644); err != nil {
		t.Fatal(err)
	}
	if got := Variant(path, filepath.Join(dir, "small"), "photo", "240"); got != path {
		t.Fatalf("a photo with orientation gave %q", got)
	}
}
