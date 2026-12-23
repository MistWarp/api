package projectdigest

import (
	"compress/gzip"
	"encoding/json"
	"errors"
	"io"
	"os"
	"regexp"
	"slices"
	"strings"
)

const (
	maxName       = 80
	thinText      = 40
	thinGeneric   = 120
	maxExtensions = 15
	textPrimitive = "10"
)

var (
	errShape     = errors.New("unexpected project shape")
	spaces       = regexp.MustCompile(`\s+`)
	defaultName  = regexp.MustCompile(`(?i)^(sprite|costume|backdrop|sound|objeto|objet|figur|fondo|disfraz|my variable|variable|stage|text|button|layer|frame|img|image)[\s_-]*\d*$|^[\P{L}]*$|^.$|^[0-9a-f]{16,}$|untitled`)
	trailing     = regexp.MustCompile(`[\d\s_-]+$`)
	argument     = regexp.MustCompile(`%[snb]`)
	label        = regexp.MustCompile(`(^|; )[a-z ]+: `)
	genericTitle = regexp.MustCompile(`(?i)^(project|untitled|test|hello|proje|projekt|проект|my first|first|scratch project)|^[\P{L}]*$|^.{1,3}$`)
	mechanics    = map[string]string{
		"event_whenkeypressed":        "keyboard controls",
		"sensing_keypressed":          "keyboard controls",
		"sensing_mousedown":           "mouse controls",
		"sensing_mousex":              "mouse controls",
		"event_whenthisspriteclicked": "mouse controls",
		"control_create_clone_of":     "clones",
	}
	mechanicPrefixes = map[string]string{
		"pen_":       "pen drawing",
		"music_":     "music",
		"sound_play": "sound",
	}
	spokenPrefixes = []string{"looks_say", "looks_think", "sensing_ask"}
)

type target struct {
	IsStage  bool   `json:"isStage"`
	Name     string `json:"name"`
	Costumes []struct {
		Name string `json:"name"`
	} `json:"costumes"`
	Variables map[string][]json.RawMessage `json:"variables"`
	Blocks    map[string]json.RawMessage   `json:"blocks"`
}

type block struct {
	Opcode   string                       `json:"opcode"`
	Inputs   map[string][]json.RawMessage `json:"inputs"`
	Mutation struct {
		Proccode string `json:"proccode"`
	} `json:"mutation"`
}

type digest struct {
	sprites      []string
	costumes     []string
	spoken       []string
	variables    []string
	customBlocks []string
	extensions   []string
	uses         map[string]bool
}

func ReadGzip(path string, maxBytes float64) string {
	file, err := os.Open(path)
	if err != nil {
		return ""
	}
	defer file.Close()
	unzipped, err := gzip.NewReader(file)
	if err != nil {
		return ""
	}
	defer unzipped.Close()
	return Read(io.LimitReader(unzipped, int64(maxBytes)))
}

func Read(project io.Reader) string {
	found := digest{uses: map[string]bool{}}
	if err := found.read(json.NewDecoder(project)); err != nil {
		return ""
	}
	return found.content() + "\n" + found.extra()
}

func Thin(title, prose, content string) bool {
	length := len([]rune(strings.TrimSpace(prose + label.ReplaceAllString(content, " "))))
	return length < thinText || (length < thinGeneric && genericTitle.MatchString(strings.TrimSpace(title)))
}

func (d *digest) read(input *json.Decoder) error {
	if err := expect(input, '{'); err != nil {
		return err
	}
	for input.More() {
		key, err := input.Token()
		if err != nil {
			return err
		}
		switch key {
		case "targets":
			err = d.readTargets(input)
		case "extensions":
			err = input.Decode(&d.extensions)
		default:
			var skipped json.RawMessage
			err = input.Decode(&skipped)
		}
		if err != nil {
			return err
		}
	}
	return expect(input, '}')
}

func expect(input *json.Decoder, want json.Delim) error {
	token, err := input.Token()
	if err != nil {
		return err
	}
	if token != want {
		return errShape
	}
	return nil
}

func (d *digest) readTargets(input *json.Decoder) error {
	if err := expect(input, '['); err != nil {
		return err
	}
	for input.More() {
		var next target
		if err := input.Decode(&next); err != nil {
			return err
		}
		d.addTarget(next)
	}
	return expect(input, ']')
}

func (d *digest) addTarget(next target) {
	if !next.IsStage {
		d.sprites = append(d.sprites, next.Name)
	}
	for _, costume := range next.Costumes {
		d.costumes = append(d.costumes, costume.Name)
	}
	for _, id := range sortedKeys(next.Variables) {
		variable := next.Variables[id]
		if len(variable) > 0 {
			d.variables = append(d.variables, text(variable[0]))
		}
		if len(variable) > 2 && string(variable[2]) == "true" {
			d.uses["cloud variables"] = true
		}
	}
	for _, id := range sortedKeys(next.Blocks) {
		var found block
		if raw := next.Blocks[id]; len(raw) > 0 && raw[0] == '{' && json.Unmarshal(raw, &found) == nil {
			d.addBlock(found)
		}
	}
}

func (d *digest) addBlock(found block) {
	if use := mechanics[found.Opcode]; use != "" {
		d.uses[use] = true
	}
	for prefix, use := range mechanicPrefixes {
		if strings.HasPrefix(found.Opcode, prefix) {
			d.uses[use] = true
		}
	}
	if found.Opcode == "procedures_prototype" {
		d.customBlocks = append(d.customBlocks, argument.ReplaceAllString(found.Mutation.Proccode, ""))
	}
	for _, prefix := range spokenPrefixes {
		if strings.HasPrefix(found.Opcode, prefix) {
			d.addSpoken(found.Inputs)
		}
	}
}

func (d *digest) addSpoken(inputs map[string][]json.RawMessage) {
	for _, name := range sortedKeys(inputs) {
		var value []json.RawMessage
		if input := inputs[name]; len(input) > 1 && json.Unmarshal(input[1], &value) == nil && len(value) > 1 && string(value[0]) == textPrimitive {
			d.spoken = append(d.spoken, text(value[1]))
		}
	}
}

func (d *digest) content() string {
	return joined([][2]string{
		{"sprites", names(d.sprites, 600)},
		{"costumes", names(d.costumes, 500)},
		{"text shown", names(d.spoken, 800)},
		{"custom blocks", names(d.customBlocks, 300)},
		{"extensions", strings.Join(d.extensions[:min(len(d.extensions), maxExtensions)], ", ")},
	})
}

func (d *digest) extra() string {
	return joined([][2]string{
		{"variables", names(d.variables, 300)},
		{"uses", strings.Join(sortedKeys(d.uses), ", ")},
	})
}

func joined(parts [][2]string) string {
	kept := []string{}
	for _, part := range parts {
		if part[1] != "" {
			kept = append(kept, part[0]+": "+part[1])
		}
	}
	return strings.Join(kept, "; ")
}

func names(values []string, limit int) string {
	seen := map[string]bool{}
	kept := []string{}
	length := 0
	for _, value := range values {
		parts := strings.Split(value, "//")
		name := strings.TrimSpace(spaces.ReplaceAllString(parts[len(parts)-1], " "))
		if letters := []rune(name); len(letters) > maxName {
			name = string(letters[:maxName])
		}
		key := trailing.ReplaceAllString(strings.ToLower(name), "")
		if name == "" || seen[key] || defaultName.MatchString(name) {
			continue
		}
		seen[key] = true
		length += len([]rune(name)) + 2
		if length > limit {
			break
		}
		kept = append(kept, name)
	}
	return strings.Join(kept, ", ")
}

func text(raw json.RawMessage) string {
	var value string
	if json.Unmarshal(raw, &value) != nil {
		return string(raw)
	}
	return value
}

func sortedKeys[V any](values map[string]V) []string {
	keys := make([]string, 0, len(values))
	for key := range values {
		keys = append(keys, key)
	}
	slices.Sort(keys)
	return keys
}
