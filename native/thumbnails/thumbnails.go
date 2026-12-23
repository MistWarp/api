package thumbnails

import (
	"bufio"
	"bytes"
	"errors"
	"image"
	"image/jpeg"
	"image/png"
	"math"
	"os"
	"path/filepath"
	"strconv"
	"sync"
	"time"

	xdraw "golang.org/x/image/draw"
	_ "golang.org/x/image/webp"
)

const (
	maxSide     = 4096
	jpegQuality = 82
	slotWait    = 2 * time.Second
	maxFailures = 4096
	exifBytes   = 4096
)

var (
	widths = []int{240, 480}
	slots  = make(chan struct{}, 2)
	locks  [64]sync.Mutex

	failuresLock sync.Mutex
	failures     = map[string]time.Time{}

	errUnsized = errors.New("the thumbnail cannot be resized")
	errBusy    = errors.New("too many thumbnails are being resized")
)

func variantPath(dir, id string, width int) string {
	return filepath.Join(dir, strconv.Itoa(width), id)
}

func Width(requested string) int {
	wanted, err := strconv.Atoi(requested)
	if err != nil || wanted <= 0 {
		return 0
	}
	for _, width := range widths {
		if wanted <= width {
			return width
		}
	}
	return 0
}

func lockFor(path string) *sync.Mutex {
	hash := uint32(2166136261)
	for index := 0; index < len(path); index++ {
		hash = (hash ^ uint32(path[index])) * 16777619
	}
	return &locks[hash%uint32(len(locks))]
}

func current(path string, source os.FileInfo) bool {
	variant, err := os.Stat(path)
	return err == nil && variant.ModTime().Equal(source.ModTime())
}

func failed(path string, source os.FileInfo) bool {
	failuresLock.Lock()
	defer failuresLock.Unlock()
	when, found := failures[path]
	return found && when.Equal(source.ModTime())
}

func rememberFailure(path string, source os.FileInfo) {
	failuresLock.Lock()
	defer failuresLock.Unlock()
	if len(failures) >= maxFailures {
		clear(failures)
	}
	failures[path] = source.ModTime()
}

func takeSlot() bool {
	timer := time.NewTimer(slotWait)
	defer timer.Stop()
	select {
	case slots <- struct{}{}:
		return true
	case <-timer.C:
		return false
	}
}

func mayBeRotated(file *os.File, format string) bool {
	if format != "jpeg" {
		return false
	}
	head := make([]byte, exifBytes)
	count, _ := file.ReadAt(head, 0)
	return bytes.Contains(head[:count], []byte("Exif\x00\x00"))
}

func decode(path string) (image.Image, error) {
	file, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer file.Close()
	config, format, err := image.DecodeConfig(file)
	if err != nil {
		return nil, err
	}
	if config.Width <= 0 || config.Height <= 0 || config.Width > maxSide || config.Height > maxSide {
		return nil, errUnsized
	}
	if format == "gif" || mayBeRotated(file, format) {
		return nil, errUnsized
	}
	if _, err := file.Seek(0, 0); err != nil {
		return nil, err
	}
	source, _, err := image.Decode(bufio.NewReader(file))
	return source, err
}

func scale(source image.Image, width int) *image.RGBA {
	bounds := source.Bounds()
	target := min(width, bounds.Dx())
	height := max(1, int(math.Round(float64(bounds.Dy())*float64(target)/float64(bounds.Dx()))))
	scaled := image.NewRGBA(image.Rect(0, 0, target, height))
	xdraw.CatmullRom.Scale(scaled, scaled.Bounds(), source, bounds, xdraw.Src, nil)
	return scaled
}

func write(scaled *image.RGBA, path string, source os.FileInfo) error {
	dir := filepath.Dir(path)
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return err
	}
	temp, err := os.CreateTemp(dir, ".thumbnail-*")
	if err != nil {
		return err
	}
	defer os.Remove(temp.Name())
	if scaled.Opaque() {
		err = jpeg.Encode(temp, scaled, &jpeg.Options{Quality: jpegQuality})
	} else {
		err = png.Encode(temp, scaled)
	}
	if closeErr := temp.Close(); err == nil {
		err = closeErr
	}
	if err != nil {
		return err
	}
	if err := os.Chtimes(temp.Name(), source.ModTime(), source.ModTime()); err != nil {
		return err
	}
	return os.Rename(temp.Name(), path)
}

func render(sourcePath, dir, id string, width int) (string, error) {
	path := variantPath(dir, id, width)
	info, err := os.Stat(sourcePath)
	if err != nil {
		return "", err
	}
	if current(path, info) {
		return path, nil
	}
	if failed(path, info) {
		return "", errUnsized
	}
	if !takeSlot() {
		return "", errBusy
	}
	defer func() { <-slots }()
	lock := lockFor(path)
	lock.Lock()
	defer lock.Unlock()
	if info, err = os.Stat(sourcePath); err != nil {
		return "", err
	}
	if current(path, info) {
		return path, nil
	}
	if failed(path, info) {
		return "", errUnsized
	}
	source, err := decode(sourcePath)
	if err != nil {
		rememberFailure(path, info)
		return "", err
	}
	if err := write(scale(source, width), path, info); err != nil {
		return "", err
	}
	return path, nil
}

func Variant(sourcePath, dir, id, requested string) string {
	width := Width(requested)
	if width == 0 {
		return sourcePath
	}
	path, err := render(sourcePath, dir, id, width)
	if err != nil {
		return sourcePath
	}
	variant, variantErr := os.Stat(path)
	source, sourceErr := os.Stat(sourcePath)
	if variantErr != nil || (sourceErr == nil && variant.Size() >= source.Size()) {
		return sourcePath
	}
	return path
}

func ContentType(path string) string {
	file, err := os.Open(path)
	if err != nil {
		return "image/png"
	}
	defer file.Close()
	head := make([]byte, 3)
	if _, err := file.Read(head); err == nil && head[0] == 0xff && head[1] == 0xd8 && head[2] == 0xff {
		return "image/jpeg"
	}
	return "image/png"
}

func Remove(dir, id string) {
	for _, width := range widths {
		path := variantPath(dir, id, width)
		lock := lockFor(path)
		lock.Lock()
		os.Remove(path)
		lock.Unlock()
	}
}
