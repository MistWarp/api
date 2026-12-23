package buildkind

import (
	"compress/gzip"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

type fixture struct {
	variables map[string]string
	blocks    map[string]int
	scripts   map[string]string
	agent     string
}

func (f fixture) json(t *testing.T) string {
	t.Helper()
	variables := map[string]any{}
	for id, name := range f.variables {
		variables[id] = []any{name, 0}
	}
	blocks := map[string]any{"loose": []any{12, "score", "score", 1, 2}}
	for opcode, count := range f.blocks {
		for i := range count {
			blocks[fmt.Sprintf("%s%d", opcode, i)] = map[string]any{"opcode": opcode, "shadow": false, "inputs": map[string]any{}}
		}
	}
	urls := map[string]any{}
	for id, source := range f.scripts {
		urls[id] = "data:text/javascript;base64," + base64.StdEncoding.EncodeToString([]byte(source))
	}
	body, err := json.Marshal(map[string]any{
		"targets":       []any{map[string]any{"name": "Stage", "variables": variables, "lists": map[string]any{}, "blocks": blocks}},
		"meta":          map[string]any{"agent": f.agent},
		"extensionURLs": urls,
	})
	if err != nil {
		t.Fatal(err)
	}
	return string(body)
}

func named(ids ...string) map[string]string {
	variables := map[string]string{}
	for _, id := range ids {
		variables[id] = "Name of " + id
	}
	return variables
}

func scratchVariables(count int) map[string]string {
	variables := map[string]string{"`jEk@4|i[#Fk?(8x)AV.-my variable": "my variable"}
	for i := range count {
		variables[fmt.Sprintf("a1%%[%016d", i)] = fmt.Sprintf("score %d", i)
	}
	return variables
}

func TestDetect(t *testing.T) {
	ownScript := strings.Repeat("work();\n", 1000)
	library := "// Name: Handy\n// ID: handy\n" + ownScript
	mixed := scratchVariables(20)
	for id, name := range named("world-storm", "world-dusk", "world-dawn", "world-noon", "world-rain", "world-snow") {
		mixed[id] = name
	}
	cases := []struct {
		name    string
		project fixture
		want    string
	}{
		{"block projects", fixture{variables: scratchVariables(20), blocks: map[string]int{"motion_movesteps": 50}}, ""},
		{"empty projects", fixture{}, ""},
		{"goboscript straight from the compiler", fixture{agent: "goboscript (3.2.0)"}, Code},
		{"goboscript after a save in the editor", fixture{variables: named("draw:i", "draw:x", "draw:y", "SCROLL_X", "SCROLL_Y")}, Code},
		{"numbered variables", fixture{variables: named("var0", "var1", "var2", "var3", "var425")}, Code},
		{"a few hand-written variables", fixture{variables: named("score", "timer")}, ""},
		{"a large block project with some generated parts", fixture{variables: mixed}, ""},
		{"shortened variable names", fixture{variables: named("Y%", "ae", "~", "{w", "qw", "J")}, ""},
		{"a kernel in one script", fixture{blocks: map[string]int{"os_boot": 2, "event_whenflagclicked": 10}, scripts: map[string]string{"os": ownScript}}, JavaScript},
		{"a block game with its own script", fixture{blocks: map[string]int{"os_boot": 50, "motion_movesteps": 330}, scripts: map[string]string{"os": ownScript}}, ""},
		{"a script nothing uses", fixture{blocks: map[string]int{"motion_movesteps": 3}, scripts: map[string]string{"os": ownScript}}, ""},
		{"a library used now and then", fixture{blocks: map[string]int{"handy_do": 4, "motion_movesteps": 20}, scripts: map[string]string{"handy": library}}, ""},
		{"a project that is mostly one library", fixture{blocks: map[string]int{"handy_do": 15, "motion_movesteps": 15}, scripts: map[string]string{"handy": library}}, JavaScript},
		{"an embedded page", fixture{blocks: map[string]int{"iframe_display": 1, "event_whenflagclicked": 1}}, JavaScript},
		{"one iframe in a big project", fixture{blocks: map[string]int{"iframe_display": 1, "motion_movesteps": 100}}, ""},
	}
	for _, test := range cases {
		t.Run(test.name, func(t *testing.T) {
			if got := Detect(strings.NewReader(test.project.json(t))); got != test.want {
				t.Fatalf("got %q, want %q", got, test.want)
			}
		})
	}
}

func TestDetectGzip(t *testing.T) {
	path := filepath.Join(t.TempDir(), "project.json.gz")
	file, err := os.Create(path)
	if err != nil {
		t.Fatal(err)
	}
	writer := gzip.NewWriter(file)
	if _, err := writer.Write([]byte(fixture{agent: "goboscript (3.2.0)"}.json(t))); err != nil {
		t.Fatal(err)
	}
	if writer.Close() != nil || file.Close() != nil {
		t.Fatal("could not write the project")
	}
	if got := DetectGzip(path, 1<<20); got != Code {
		t.Fatalf("got %q", got)
	}
	if got := DetectGzip(path, 10); got != Unreadable {
		t.Fatalf("a cut-off project gave %q", got)
	}
	if got := DetectGzip(path+".missing", 10); got != Unreadable {
		t.Fatalf("a missing project gave %q", got)
	}
}

func TestDetectRejectsOtherShapes(t *testing.T) {
	for _, body := range []string{"", "[]", `{"targets":{}}`, `{"targets":[{"blocks":[]}]}`, `{"targets":[`} {
		if got := Detect(strings.NewReader(body)); got != Unreadable {
			t.Fatalf("%q gave %q", body, got)
		}
	}
}

func TestDetectSurvivesHostileProjects(t *testing.T) {
	huge := strings.Repeat("a", maxValueBytes*3)
	cases := map[string]struct {
		body string
		want string
	}{
		"huge ignored string":   {`{"notes":"` + huge + `","meta":{"agent":"goboscript"}}`, Code},
		"huge opcode":           {`{"targets":[{"blocks":{"a":{"opcode":"` + huge + `"}}}]}`, Unreadable},
		"huge key":              {`{"` + huge + `":1}`, Unreadable},
		"huge escaped string":   {`{"notes":"` + strings.Repeat(`\"`, maxValueBytes*2) + `","meta":{"agent":"goboscript"}}`, Code},
		"huge number":           {`{"notes":` + strings.Repeat("1", maxValueBytes*3) + `,"meta":{"agent":"goboscript"}}`, Code},
		"long nested first":     {`{"targets":[{"lists":{"abcde":[[` + strings.Repeat("1,", 1000) + `1],[]]}}],"meta":{"agent":"goboscript"}}`, Code},
		"wrongly typed shadow":  {`{"targets":[{"blocks":{"a":{"opcode":"motion_x","shadow":"false"}}}],"meta":{"agent":"goboscript"}}`, Code},
		"wrongly typed opcode":  {`{"targets":[{"blocks":{"a":{"opcode":[{"b":1}],"shadow":{}}, "b":null, "c":[12,[1]]}}],"meta":{"agent":"goboscript"}}`, Code},
		"quotes inside strings": {`{"notes":"\\\"{[\\","meta":{"agent":"goboscript"}}`, Code},
	}
	for name, test := range cases {
		if got := Detect(strings.NewReader(test.body)); got != test.want {
			t.Errorf("%s: got %q, want %q", name, got, test.want)
		}
	}
}

func TestDetectBoundsDistinctSources(t *testing.T) {
	var body strings.Builder
	body.WriteString(`{"targets":[{"blocks":{`)
	for i := range maxSources * 2 {
		fmt.Fprintf(&body, `"%d":{"opcode":"s%d_x"},`, i, i)
	}
	body.WriteString(`"z":null}}]}`)
	if got := Detect(strings.NewReader(body.String())); got != "" {
		t.Errorf("got %q", got)
	}
}

func TestDetectGzipGivesUpWhenBusy(t *testing.T) {
	path := filepath.Join(t.TempDir(), "missing.gz")
	for range cap(running) {
		running <- struct{}{}
	}
	started := time.Now()
	if got := DetectGzip(path, 1000); got != Unreadable {
		t.Errorf("got %q", got)
	}
	if waited := time.Since(started); waited < maxDuration/2 {
		t.Errorf("gave up after %s", waited)
	}
	for range cap(running) {
		<-running
	}
}
