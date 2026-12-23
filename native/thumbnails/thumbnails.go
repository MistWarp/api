package thumbnails

import (
	"bufio"
	"errors"
	"image"
	"image/jpeg"
	"image/png"
	"math"
	"os"
	"path/filepath"
	"strconv"
	"sync"

	xdraw "golang.org/x/image/draw"
	_ "golang.org/x/image/webp"
)

const (
	maxSide     = 4096
	jpegQuality = 82
)

var (
	widths = []int{240, 480}
	slots  = make(chan struct{}, 2)
	locks  [64]sync.Mutex

	errUnsized = errors.New("the thumbnail cannot be resized")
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

func decode(path string) (image.Image, error) {
	file, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer file.Close()
	config, _, err := image.DecodeConfig(file)
	if err != nil {
		return nil, err
	}
	if config.Width <= 0 || config.Height <= 0 || config.Width > maxSide || config.Height > maxSide {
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
	lock := lockFor(path)
	lock.Lock()
	defer lock.Unlock()
	info, err := os.Stat(sourcePath)
	if err != nil {
		return "", err
	}
	if current(path, info) {
		return path, nil
	}
	slots <- struct{}{}
	defer func() { <-slots }()
	source, err := decode(sourcePath)
	if err != nil {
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
		os.Remove(variantPath(dir, id, width))
	}
}
