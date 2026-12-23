package buildkind

import (
	"compress/gzip"
	"encoding/base64"
	"errors"
	"io"
	"net/url"
	"os"
	"regexp"
	"strings"
	"time"
)

const (
	Code       = "code"
	JavaScript = "javascript"
	Unreadable = "unreadable"

	minToolIDs         = 5
	toolIDShare        = 0.6
	minScriptBytes     = 5000
	scriptBlockShare   = 0.4
	smallProjectBlocks = 150
	scriptBytesPerUnit = 500
	webBlockShare      = 0.25
	headerBytes        = 1500

	maxValueBytes = 24 << 20
	maxOpcode     = 256
	maxSources    = 4096
	maxDuration   = 8 * time.Second
)

var (
	running         = make(chan struct{}, 2)
	errTooCostly    = errors.New("project costs too much to read")
	errShape        = errors.New("unexpected project shape")
	editorID        = regexp.MustCompile("^[!#%()*+,\\-./:;=?@\\[\\]^_`{|}~A-Za-z0-9]{20}$")
	numberedID      = regexp.MustCompile(`^[A-Za-z_-]*[0-9]+$`)
	libraryName     = regexp.MustCompile(`(?m)^//\s*Name:`)
	libraryID       = regexp.MustCompile(`(?m)^//\s*ID:`)
	webBlockSources = []string{"iframe", "iframePlus", "MistiumEval"}
)

type script struct {
	bytes   int
	library bool
}

type survey struct {
	compiled  bool
	variables int
	toolIDs   int
	blocks    int
	sources   map[string]int
	scripts   map[string]script
}

func DetectGzip(path string, maxBytes float64) string {
	deadline := time.Now().Add(maxDuration)
	select {
	case running <- struct{}{}:
		defer func() { <-running }()
	case <-time.After(maxDuration):
		return Unreadable
	}
	file, err := os.Open(path)
	if err != nil {
		return Unreadable
	}
	defer file.Close()
	unzipped, err := gzip.NewReader(file)
	if err != nil {
		return Unreadable
	}
	defer unzipped.Close()
	return detect(io.LimitReader(unzipped, int64(maxBytes)), deadline)
}

func Detect(project io.Reader) string {
	return detect(project, time.Now().Add(maxDuration))
}

func detect(project io.Reader, deadline time.Time) string {
	found := survey{sources: map[string]int{}, scripts: map[string]script{}}
	input := newScanner(project, deadline)
	err := input.eachField(func(key string) error {
		switch key {
		case "targets":
			return input.eachItem(func() error { return found.readTarget(input) })
		case "extensionURLs":
			return found.readScripts(input)
		case "meta":
			return found.readMeta(input)
		default:
			return input.skip()
		}
	})
	if err != nil {
		return Unreadable
	}
	return found.kind()
}

func (s *survey) kind() string {
	if s.compiled || (s.toolIDs >= minToolIDs && float64(s.toolIDs) >= toolIDShare*float64(s.variables)) {
		return Code
	}
	if s.blocks > 0 && (s.runsOnScripts() || s.runsOnWebBlocks()) {
		return JavaScript
	}
	return ""
}

func (s *survey) runsOnScripts() bool {
	ownBytes, ownBlocks := 0, 0
	for id, source := range s.scripts {
		used := s.sources[id]
		if used == 0 {
			continue
		}
		if source.library {
			if source.bytes >= minScriptBytes && float64(used) >= scriptBlockShare*float64(s.blocks) {
				return true
			}
			continue
		}
		ownBytes += source.bytes
		ownBlocks += used
	}
	if ownBytes < minScriptBytes {
		return false
	}
	return float64(ownBlocks) >= scriptBlockShare*float64(s.blocks) ||
		(s.blocks <= smallProjectBlocks && ownBytes >= scriptBytesPerUnit*s.blocks)
}

func (s *survey) runsOnWebBlocks() bool {
	used := 0
	for _, source := range webBlockSources {
		used += s.sources[source]
	}
	return used > 0 && float64(used) >= webBlockShare*float64(s.blocks)
}

func (s *survey) readMeta(input *scanner) error {
	return input.eachField(func(key string) error {
		if key != "agent" {
			return input.skip()
		}
		text, err := input.text()
		if err != nil {
			return err
		}
		s.compiled = strings.HasPrefix(text, "goboscript")
		return nil
	})
}

func (s *survey) readScripts(input *scanner) error {
	return input.eachField(func(id string) error {
		text, err := input.text()
		if err != nil {
			return err
		}
		if source := embeddedSource(text); source != "" && len(id) <= maxOpcode && len(s.scripts) < maxSources {
			head := source[:min(len(source), headerBytes)]
			s.scripts[id] = script{
				bytes:   len(source),
				library: libraryName.MatchString(head) && libraryID.MatchString(head),
			}
		}
		return nil
	})
}

func (s *survey) readTarget(input *scanner) error {
	return input.eachField(func(key string) error {
		switch key {
		case "variables", "lists":
			return input.eachField(func(id string) error { return s.readVariable(input, id) })
		case "blocks":
			return input.eachField(func(string) error { return s.readBlock(input) })
		default:
			return input.skip()
		}
	})
}

func (s *survey) readVariable(input *scanner, id string) error {
	name, position := "", 0
	err := input.eachItem(func() error {
		position++
		if position > 1 {
			return input.skip()
		}
		text, err := input.text()
		name = text
		return err
	})
	if err != nil {
		return err
	}
	s.variables++
	if madeByTool(id, name) {
		s.toolIDs++
	}
	return nil
}

func (s *survey) readBlock(input *scanner) error {
	first, err := input.peek()
	if err != nil {
		return err
	}
	if first != '{' {
		return input.skip()
	}
	opcode, shadow := "", false
	err = input.eachField(func(key string) error {
		switch key {
		case "opcode":
			text, err := input.text()
			opcode = text
			return err
		case "shadow":
			value, err := input.peek()
			if err != nil {
				return err
			}
			shadow = value == 't'
			return input.skip()
		default:
			return input.skip()
		}
	})
	if err != nil {
		return err
	}
	if shadow {
		return nil
	}
	s.blocks++
	source, _, _ := strings.Cut(opcode[:min(len(opcode), maxOpcode)], "_")
	if _, known := s.sources[source]; known || len(s.sources) < maxSources {
		s.sources[strings.Clone(source)]++
	}
	return nil
}

func madeByTool(id, name string) bool {
	if id != "" && id == name {
		return true
	}
	if editorID.MatchString(id) || (len(id) > 20 && id[20] == '-') {
		return false
	}
	return numberedID.MatchString(id) || len(id) > 4
}

func embeddedSource(address string) string {
	if !strings.HasPrefix(address, "data:") {
		return ""
	}
	header, body, found := strings.Cut(address, ",")
	if !found {
		return ""
	}
	if strings.HasSuffix(header, ";base64") {
		decoded, err := base64.RawStdEncoding.DecodeString(strings.TrimRight(body, "="))
		if err != nil {
			return ""
		}
		return string(decoded)
	}
	decoded, err := url.PathUnescape(body)
	if err != nil {
		return body
	}
	return decoded
}
