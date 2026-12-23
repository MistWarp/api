package projectdigest

import (
	"bytes"
	"compress/gzip"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

const project = `{"targets":[
{"isStage":true,"name":"Stage","variables":{"b":["High score",0,true],"a":["my variable",0]},"costumes":[{"name":"backdrop1"},{"name":"Castle"}],"blocks":{}},
{"isStage":false,"name":"Rat","variables":{},"costumes":[{"name":"walk 1"},{"name":"walk 2"}],"blocks":{
"z":{"opcode":"looks_sayforsecs","inputs":{"SECS":[1,[4,"2"]],"MESSAGE":[1,[10,"Feed me cheese"]]}},
"y":{"opcode":"event_whenkeypressed","inputs":{}},
"x":{"opcode":"procedures_prototype","inputs":{},"mutation":{"proccode":"chase %s fast"}},
"w":[12,"score","score",1,2]}},
{"isStage":false,"name":"Sprite1","variables":{},"costumes":[],"blocks":{"v":{"opcode":"pen_clear"}}}],
"monitors":[{"id":"ignored"}],"extensions":["pen","rotur"],"meta":{}}`

const wanted = "sprites: Rat; costumes: Castle, walk 1; text shown: Feed me cheese; custom blocks: chase fast; extensions: pen, rotur\nvariables: High score; uses: cloud variables, keyboard controls, pen drawing"

func TestReadKeepsWhatDescribesAProject(t *testing.T) {
	for range 20 {
		if got := Read(strings.NewReader(project)); got != wanted {
			t.Fatalf("got %q", got)
		}
	}
}

func TestReadGzip(t *testing.T) {
	path := filepath.Join(t.TempDir(), "project.json.gz")
	var body bytes.Buffer
	zipped := gzip.NewWriter(&body)
	if _, err := zipped.Write([]byte(project)); err != nil {
		t.Fatal(err)
	}
	if err := zipped.Close(); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, body.Bytes(), 0o600); err != nil {
		t.Fatal(err)
	}
	if got := ReadGzip(path, 1<<20); got != wanted {
		t.Fatalf("got %q", got)
	}
	if ReadGzip(path, 40) != "" || ReadGzip(path+".missing", 1<<20) != "" {
		t.Fatal("projects that are too large or missing should give nothing")
	}
}

func TestReadRefusesOtherShapes(t *testing.T) {
	for _, body := range []string{"", "[]", `{"targets":{}}`, `{"targets":[`, "nonsense"} {
		if got := Read(strings.NewReader(body)); got != "" {
			t.Fatalf("%q gave %q", body, got)
		}
	}
	if got := Read(strings.NewReader(`{"targets":[]}`)); got != "\n" {
		t.Fatalf("an empty project gave %q", got)
	}
}

func TestNamesStopAtTheLimit(t *testing.T) {
	if got := names([]string{"Folder//Apple", "apple 2", "Banana", strings.Repeat("c", 200)}, 20); got != "Apple, Banana" {
		t.Fatalf("got %q", got)
	}
	if got := names([]string{"Игрок", "玩家角色"}, 100); got != "Игрок, 玩家角色" {
		t.Fatalf("other scripts are names too, got %q", got)
	}
}

func TestThin(t *testing.T) {
	long := strings.Repeat("a rat runs ", 12)
	cases := []struct {
		title, prose, content string
		want                  bool
	}{
		{"Rat Clicker", "", "", true},
		{"Rat Clicker", "", "sprites: Rat; costumes: walk", true},
		{"Rat Clicker", "Click the rat to earn cheese and buy upgrades", "", false},
		{"Project", "Click the rat to earn cheese and buy upgrades", "", true},
		{"Project", long, "", false},
	}
	for _, test := range cases {
		if got := Thin(test.title, test.prose, test.content); got != test.want {
			t.Errorf("Thin(%q, %q, %q) = %v", test.title, test.prose, test.content, got)
		}
	}
}
