package buildkind

import (
	"bufio"
	"bytes"
	"encoding/json"
	"io"
	"time"
	"unicode/utf8"
)

const (
	deadlineCheckBytes = 1 << 20
	maxReusedBytes     = 1 << 20
)

type scanner struct {
	source   *bufio.Reader
	deadline time.Time
	seen     int
	kept     []byte
}

func newScanner(project io.Reader, deadline time.Time) *scanner {
	return &scanner{source: bufio.NewReaderSize(project, 64<<10), deadline: deadline}
}

func (s *scanner) next() (byte, error) {
	s.seen++
	if s.seen%deadlineCheckBytes == 0 && time.Now().After(s.deadline) {
		return 0, errTooCostly
	}
	return s.source.ReadByte()
}

func isSpace(char byte) bool {
	return char == ' ' || char == '\n' || char == '\t' || char == '\r'
}

func (s *scanner) peek() (byte, error) {
	for {
		char, err := s.next()
		if err != nil {
			return 0, err
		}
		if !isSpace(char) {
			return char, s.source.UnreadByte()
		}
	}
}

func (s *scanner) expect(want byte) error {
	char, err := s.peek()
	if err != nil {
		return err
	}
	if char != want {
		return errShape
	}
	_, err = s.next()
	return err
}

func (s *scanner) walk(keep func(byte) error) error {
	first, err := s.peek()
	if err != nil {
		return err
	}
	depth, quoted, escaped := 0, false, false
	scalar := first != '"' && first != '{' && first != '['
	for {
		char, err := s.next()
		if err != nil {
			return err
		}
		if scalar && (isSpace(char) || char == ',' || char == '}' || char == ']' || char == ':') {
			return s.source.UnreadByte()
		}
		if keep != nil {
			if err := keep(char); err != nil {
				return err
			}
		}
		if scalar {
			continue
		}
		switch {
		case escaped:
			escaped = false
		case quoted:
			escaped = char == '\\'
			quoted = char != '"'
		case char == '"':
			quoted = true
		case char == '{' || char == '[':
			depth++
		case char == '}' || char == ']':
			depth--
		}
		if depth == 0 && !quoted {
			return nil
		}
	}
}

func (s *scanner) skip() error {
	return s.walk(nil)
}

func (s *scanner) raw(limit int) ([]byte, error) {
	kept := s.kept[:0]
	err := s.walk(func(char byte) error {
		if len(kept) >= limit {
			return errTooCostly
		}
		kept = append(kept, char)
		return nil
	})
	if cap(kept) <= maxReusedBytes {
		s.kept = kept
	}
	return kept, err
}

func (s *scanner) text() (string, error) {
	first, err := s.peek()
	if err != nil {
		return "", err
	}
	if first != '"' {
		return "", s.skip()
	}
	raw, err := s.raw(maxValueBytes)
	if err != nil {
		return "", err
	}
	if !bytes.ContainsRune(raw, '\\') && utf8.Valid(raw) {
		return string(raw[1 : len(raw)-1]), nil
	}
	var text string
	err = json.Unmarshal(raw, &text)
	return text, err
}

func (s *scanner) eachField(visit func(key string) error) error {
	first, err := s.peek()
	if err != nil {
		return err
	}
	if first == 'n' {
		return s.skip()
	}
	return s.each('{', '}', func() error {
		first, err := s.peek()
		if err != nil {
			return err
		}
		if first != '"' {
			return errShape
		}
		key, err := s.text()
		if err != nil {
			return err
		}
		if err := s.expect(':'); err != nil {
			return err
		}
		return visit(key)
	})
}

func (s *scanner) eachItem(visit func() error) error {
	return s.each('[', ']', visit)
}

func (s *scanner) each(open, end byte, visit func() error) error {
	if err := s.expect(open); err != nil {
		return err
	}
	first, err := s.peek()
	if err != nil {
		return err
	}
	if first == end {
		return s.expect(end)
	}
	for {
		if err := visit(); err != nil {
			return err
		}
		after, err := s.peek()
		if err != nil {
			return err
		}
		if after == end {
			return s.expect(end)
		}
		if err := s.expect(','); err != nil {
			return err
		}
	}
}
