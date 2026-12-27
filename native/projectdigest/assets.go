package projectdigest

import (
	"bufio"
	"compress/gzip"
	"encoding/json"
	"errors"
	"io"
	"os"
	"sort"
)

const maxProjectBytes = 256 << 20

func assetNames(path string) ([]string, error) {
	file, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer file.Close()
	buffered := bufio.NewReader(file)
	var source io.Reader = buffered
	if magic, _ := buffered.Peek(2); len(magic) == 2 && magic[0] == 0x1f && magic[1] == 0x8b {
		inflater, err := gzip.NewReader(buffered)
		if err != nil {
			return nil, err
		}
		defer inflater.Close()
		source = inflater
	}
	raw, err := io.ReadAll(io.LimitReader(source, maxProjectBytes+1))
	if err != nil {
		return nil, err
	}
	if len(raw) > maxProjectBytes {
		return nil, errors.New("project is too large")
	}
	var project any
	if err := json.Unmarshal(raw, &project); err != nil {
		return nil, err
	}
	if _, ok := project.(map[string]any); !ok {
		return nil, errShape
	}
	found := map[string]bool{}
	var walk func(any)
	walk = func(value any) {
		switch value := value.(type) {
		case map[string]any:
			id, hasID := value["assetId"].(string)
			format, hasFormat := value["dataFormat"].(string)
			if hasID && hasFormat {
				found[id+"."+format] = true
			}
			for key, child := range value {
				if name, ok := child.(string); ok && key == "md5ext" {
					found[name] = true
					continue
				}
				walk(child)
			}
		case []any:
			for _, child := range value {
				walk(child)
			}
		}
	}
	walk(project)
	names := make([]string, 0, len(found))
	for name := range found {
		names = append(names, name)
	}
	sort.Strings(names)
	return names, nil
}

func AssetNamesJSON(path string) string {
	names, err := assetNames(path)
	if err != nil {
		return `{"ok":false}`
	}
	encoded, _ := json.Marshal(map[string]any{"ok": true, "assets": names})
	return string(encoded)
}
