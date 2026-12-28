package thumbnails

import (
	"bytes"
	"encoding/binary"
	"image"
	"image/draw"
	"image/gif"
	"image/png"
	"os"
	"path/filepath"
	"strconv"
)

func IsGIF(data []byte) bool {
	return bytes.HasPrefix(data, []byte("GIF89a")) || bytes.HasPrefix(data, []byte("GIF87a"))
}

func boundedGIF(data []byte) bool {
	return scanGIF(data, nil)
}

func CanPlay(path string, seconds int) bool {
	if seconds <= 0 {
		return false
	}
	data, err := os.ReadFile(path + ".gif")
	duration := 0
	return err == nil && scanGIF(data, &duration) && duration <= seconds*100
}

func scanGIF(data []byte, duration *int) bool {
	if len(data) < 13 || len(data) > 1<<20 || !IsGIF(data) {
		return false
	}
	word := func(p int) int { return int(binary.LittleEndian.Uint16(data[p:])) }
	table := func(flags byte) int {
		if flags&128 == 0 {
			return 0
		}
		return 6 << uint(flags&7)
	}
	if word(6) > 960 || word(8) > 960 {
		return false
	}
	frames, pixels := 0, 0
	for p := 13 + table(data[10]); p < len(data); {
		switch data[p] {
		case 0x3b:
			return frames > 0 && p == len(data)-1
		case 0x21:
			if duration != nil && p+7 < len(data) && data[p+1] == 0xf9 && data[p+2] == 4 {
				*duration += word(p + 4)
			}
			p += 2
		case 0x2c:
			if p+10 >= len(data) {
				return false
			}
			frames++
			pixels += word(p+5) * word(p+7)
			if frames > 300 || pixels > 36_000_000 {
				return false
			}
			p += 11 + table(data[p+9])
		default:
			return false
		}
		for {
			if p >= len(data) {
				return false
			}
			n := int(data[p])
			p += 1 + n
			if n == 0 {
				break
			}
		}
	}
	return false
}

func stage(path string, data []byte) (string, error) {
	f, err := os.CreateTemp(filepath.Dir(path), ".thumbnail-*")
	if err != nil {
		return "", err
	}
	_, err = f.Write(data)
	if err == nil {
		err = f.Sync()
	}
	closeErr := f.Close()
	if err == nil {
		err = closeErr
	}
	if err != nil {
		os.Remove(f.Name())
		return "", err
	}
	return f.Name(), nil
}

func SaveGIF(path string, data []byte, seconds int) string {
	const invalid = "Use a GIF up to 960 px per side, 300 frames and 36 megapixels total."
	const failed = "Thumbnail save failed."
	if !boundedGIF(data) {
		return invalid
	}
	if !takeSlot() {
		return "Please try again in a moment."
	}
	defer func() { <-slots }()
	g, err := gif.DecodeAll(bytes.NewReader(data))
	if err != nil {
		return invalid
	}
	animated := len(g.Image) > 1
	if animated && seconds == 0 {
		return "Animated thumbnails require Plus or Pro."
	}
	var motion bytes.Buffer
	if animated {
		duration := 0
		for i, d := range g.Delay {
			if d < 2 {
				d = 10
			}
			g.Delay[i] = d
			duration += d
		}
		if duration > seconds*100 {
			return "Use a GIF up to " + strconv.Itoa(seconds) + " seconds long."
		}
		g.LoopCount = 0
		if gif.EncodeAll(&motion, g) != nil || motion.Len() > 1<<20 {
			return "Use a smaller GIF (up to 1 MB)."
		}
	}
	canvas := image.NewRGBA(image.Rect(0, 0, g.Config.Width, g.Config.Height))
	draw.Draw(canvas, g.Image[0].Bounds(), g.Image[0], g.Image[0].Bounds().Min, draw.Src)
	var poster bytes.Buffer
	if png.Encode(&poster, canvas) != nil {
		return failed
	}
	still, err := stage(path, poster.Bytes())
	if err != nil {
		return failed
	}
	defer os.Remove(still)
	if animated {
		clip, err := stage(path, motion.Bytes())
		if err != nil {
			return failed
		}
		defer os.Remove(clip)
		if os.Rename(clip, path+".gif") != nil {
			return failed
		}
	} else if err := os.Remove(path + ".gif"); err != nil && !os.IsNotExist(err) {
		return failed
	}
	if os.Rename(still, path) != nil {
		return failed
	}
	return ""
}

func UnsupportedMotion(data []byte) bool {
	if len(data) >= 21 && string(data[:4]) == "RIFF" && string(data[8:16]) == "WEBPVP8X" {
		return data[20]&2 != 0
	}
	if !bytes.HasPrefix(data, []byte("\x89PNG\r\n\x1a\n")) {
		return false
	}
	for p := 8; p+12 <= len(data); {
		switch string(data[p+4 : p+8]) {
		case "acTL":
			return true
		case "IDAT":
			return false
		}
		size := binary.BigEndian.Uint32(data[p:])
		if uint64(size) > uint64(len(data)-p-12) {
			break
		}
		p += int(size) + 12
	}
	return false
}
