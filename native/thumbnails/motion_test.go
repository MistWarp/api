package thumbnails

import (
	"bytes"
	"image"
	"image/color"
	"image/gif"
	"image/png"
	"os"
	"path/filepath"
	"testing"
)

func sampleGIF(t *testing.T, delays ...int) []byte {
	t.Helper()
	g := gif.GIF{Delay: delays}
	for i := range delays {
		frame := image.NewPaletted(image.Rect(0, 0, 2, 2), color.Palette{color.Black, color.White})
		frame.SetColorIndex(0, 0, uint8(i%2))
		g.Image = append(g.Image, frame)
	}
	var b bytes.Buffer
	if err := gif.EncodeAll(&b, &g); err != nil {
		t.Fatal(err)
	}
	return b.Bytes()
}

func TestMotion(t *testing.T) {
	path := filepath.Join(t.TempDir(), "p.png")
	for _, tc := range []struct {
		seconds, total int
		allowed        bool
	}{{0, 50, false}, {5, 500, true}, {5, 501, false}, {15, 1500, true}, {15, 1501, false}} {
		data := sampleGIF(t, 20, tc.total-20)
		if msg := SaveGIF(path, data, tc.seconds); (msg == "") != tc.allowed {
			t.Fatalf("%+v: %s", tc, msg)
		}
	}
	if CanPlay(path, 5) || !CanPlay(path, 15) || CanPlay(path, 0) {
		t.Fatal("downgrade must respect duration")
	}
	b, _ := os.ReadFile(path)
	if _, err := png.Decode(bytes.NewReader(b)); err != nil {
		t.Fatal(err)
	}
	b, _ = os.ReadFile(path + ".gif")
	g, err := gif.DecodeAll(bytes.NewReader(b))
	if err != nil || len(g.Image) != 2 || g.LoopCount != 0 {
		t.Fatal("missing looping animation")
	}
	if SaveGIF(path, sampleGIF(t, 5), 0) != "" {
		t.Fatal("still GIF refused")
	}
	if _, err := os.Stat(path + ".gif"); !os.IsNotExist(err) {
		t.Fatal("stale animation")
	}
}

func TestMotionBounds(t *testing.T) {
	b := sampleGIF(t, 5, 5)
	for i := range b {
		if boundedGIF(b[:i]) {
			t.Fatal("truncated file")
		}
	}
	b[7] = 4
	if boundedGIF(b) || boundedGIF(sampleGIF(t, make([]int, 301)...)) {
		t.Fatal("oversized GIF")
	}
}

func TestUnsupportedMotion(t *testing.T) {
	if !UnsupportedMotion([]byte("\x89PNG\r\n\x1a\n\x00\x00\x00\x00acTLxxxx")) || !UnsupportedMotion([]byte("RIFFxxxxWEBPVP8Xxxxx\x02")) || UnsupportedMotion([]byte("RIFFxxxxWEBPVP8Xxxxx\x00")) {
		t.Fatal("animation detection")
	}
}
