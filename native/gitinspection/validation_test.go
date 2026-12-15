package gitinspection

import (
	"archive/zip"
	"compress/gzip"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"testing"
)

func historyFixture(t *testing.T, r *testRepository, refs map[string]string, branch, base string, omit string) string {
	t.Helper()
	p := filepath.Join(t.TempDir(), "history.mwp")
	f, e := os.Create(p)
	if e != nil {
		t.Fatal(e)
	}
	w := zip.NewWriter(f)
	add := func(n string, b []byte) {
		d, e := w.Create(n)
		if e != nil {
			t.Fatal(e)
		}
		if _, e = d.Write(b); e != nil {
			t.Fatal(e)
		}
	}
	m := map[string]any{"format": "mistwarp-project", "version": 1, "branch": branch, "head": refs[branch], "delta": base != "", "baseHead": nil, "worktree": false, "commits": []any{}, "graph": map[string]any{}}
	if base != "" {
		m["baseHead"] = base
	}
	b, _ := json.Marshal(m)
	add("mwp.json", b)
	add(".git/HEAD", []byte("ref: refs/heads/"+branch+"\n"))
	for b, h := range refs {
		add(".git/refs/heads/"+b, []byte(h+"\n"))
	}
	for oid, b := range r.objects {
		if oid != omit {
			add(".git/objects/"+oid[:2]+"/"+oid[2:], b)
		}
	}
	if e = w.Close(); e != nil {
		t.Fatal(e)
	}
	if e = f.Close(); e != nil {
		t.Fatal(e)
	}
	return p
}
func assertHistory(t *testing.T, path, head, ancestor, tree string, n int) {
	t.Helper()
	r, a, _, m, refs, branch, e := readHistoryArchive(path)
	if e != nil {
		t.Fatal(e)
	}
	defer r.Close()
	if refs[branch] != head || m["head"] != head {
		t.Fatal("head mismatch")
	}
	if ancestor != "" && !a.reachable(ancestor, head) {
		t.Fatal("ancestry lost")
	}
	c, ok := a.parseCommit(head)
	if !ok || c.Tree != tree {
		t.Fatal("playable tree changed")
	}
	if _, _, e := repositoryHistory(a, refs, branch); e != nil {
		t.Fatal(e)
	}
	if len(m["commits"].([]any)) != n {
		t.Fatalf("history not visible: %v", m["commits"])
	}
	response := decodeResult(t, Inspect(path, head, "tree", "", head))
	if response["ok"] != true {
		t.Fatal(response)
	}
}
func TestValidateFullAndDeltaHistory(t *testing.T) {
	r := newTestRepository()
	blob := r.object("blob", []byte("old"))
	tree := r.tree("main.fractch", blob)
	base := r.commit(tree, "", "base")
	stored := historyFixture(t, r, map[string]string{"main": base}, "main", "", "")
	newBlob := r.object("blob", []byte("new"))
	newTree := r.tree("main.fractch", newBlob)
	head := r.commit(newTree, base, "save")
	for _, missing := range []string{base, tree, blob} {
		t.Run("missing-"+missing[:8], func(t *testing.T) {
			output := filepath.Join(t.TempDir(), "out.mwp")
			incoming := historyFixture(t, r, map[string]string{"main": head}, "main", "", missing)
			result := ValidateHistoryArchive(stored, incoming, output, base, base, "")
			if result.OK {
				t.Fatal("accepted incomplete full history")
			}
			if _, e := os.Stat(output); !os.IsNotExist(e) {
				t.Fatal("partial publication")
			}
		})
	}
	full := historyFixture(t, r, map[string]string{"main": head}, "main", "", "")
	output := filepath.Join(t.TempDir(), "full.mwp")
	result := ValidateHistoryArchive(stored, full, output, base, base, "")
	if !result.OK {
		t.Fatal(result.Error)
	}
	assertHistory(t, output, head, base, newTree, 2)
	// The same partial archive is valid only when explicitly declared a delta.
	delta := newTestRepository()
	for _, oid := range []string{head, newTree, newBlob} {
		delta.objects[oid] = r.objects[oid]
	}
	incoming := historyFixture(t, delta, map[string]string{"main": head}, "main", base, "")
	output = filepath.Join(t.TempDir(), "delta.mwp")
	result = ValidateHistoryArchive(stored, incoming, output, base, base, "")
	if !result.OK {
		t.Fatal(result.Error)
	}
	assertHistory(t, output, head, base, newTree, 2)
	for _, metadata := range []string{`{"head":"wrong"}`, `{"head":{}}`, `[]`, `invalid`} {
		if ValidateHistoryArchive(stored, incoming, filepath.Join(t.TempDir(), "bad"), base, base, metadata).OK {
			t.Fatal("accepted conflicting metadata")
		}
	}
	for _, missing := range []string{newTree, newBlob} {
		p := historyFixture(t, delta, map[string]string{"main": head}, "main", base, missing)
		if ValidateHistoryArchive(stored, p, filepath.Join(t.TempDir(), "bad"), base, base, "").OK {
			t.Fatal("accepted incomplete delta")
		}
	}
	unrelated := r.commit(newTree, "", "unrelated")
	p := historyFixture(t, r, map[string]string{"main": unrelated}, "main", "", "")
	if ValidateHistoryArchive(stored, p, filepath.Join(t.TempDir(), "bad"), base, base, "").OK {
		t.Fatal("accepted disconnected root")
	}
}
func TestHistoryCompactionAndCaps(t *testing.T) {
	r := newTestRepository()
	tree := r.tree("main.fractch", r.object("blob", []byte("playable")))
	head := r.commit(tree, "", "0")
	base := head
	stored := historyFixture(t, r, map[string]string{"main": head}, "main", "", "")
	for i := 1; i <= 55; i++ {
		next := r.commit(tree, head, fmt.Sprint(i))
		delta := newTestRepository()
		delta.objects[next] = r.objects[next]
		incoming := historyFixture(t, delta, map[string]string{"main": next}, "main", head, "")
		out := filepath.Join(t.TempDir(), "compacted.mwp")
		v := ValidateHistoryArchive(stored, incoming, out, head, base, "")
		if !v.OK {
			t.Fatal(i, v.Error)
		}
		head = next
		stored = out
	}
	assertHistory(t, stored, head, base, tree, 50)
}
func TestForkBranchRestoreAndNestedGeneration(t *testing.T) {
	r := newTestRepository()
	tree := r.tree("main.fractch", r.object("blob", []byte("old")))
	base := r.commit(tree, "", "base")
	main := r.commit(tree, base, "main")
	featureTree := r.tree("main.fractch", r.object("blob", []byte("feature")))
	feature := r.commit(featureTree, base, "feature")
	source := historyFixture(t, r, map[string]string{"main": main, "feature": feature}, "main", "", "")
	out := filepath.Join(t.TempDir(), "fork.mwp")
	fork := ForkHistoryArchive(source, out, "feature", "fork", "parent")
	if !fork.OK {
		t.Fatal(fork.Error)
	}
	assertHistory(t, out, feature, base, featureTree, 2)
	if fork.Manifest["baseCommit"] != feature {
		t.Fatal("wrong fork base")
	}
	restored := filepath.Join(t.TempDir(), "restore.mwp")
	res := RestoreArchive(out, feature, base, restored, "fork", "parent", feature, "feature", "Mist", "restore", 1)
	if !res.OK {
		t.Fatal(res.Error)
	}
	canonical := filepath.Join(t.TempDir(), "restore-full.mwp")
	v := ValidateHistoryArchive(out, restored, canonical, feature, feature, "")
	if !v.OK {
		t.Fatal(v.Error)
	}
	assertHistory(t, canonical, res.Head, feature, tree, 3)
	// Generate twice with a recorded multi-commit base, including a nested remix.
	project := filepath.Join(t.TempDir(), "project.json")
	f, _ := os.Create(project)
	gz := gzip.NewWriter(f)
	gz.Write([]byte(`{"targets":[]}`))
	gz.Close()
	f.Close()
	assets := t.TempDir()
	parentPath := source
	parentHead := feature
	for i := 0; i < 2; i++ {
		p := filepath.Join(t.TempDir(), "generated.mwp")
		v := decodeResult(t, GenerateHistoryArchiveJSON(project, assets, p, fmt.Sprint(i), "Mist", 1000+float64(i), parentPath, parentHead))
		if v["ok"] != true {
			t.Fatal(v)
		}
		rr, a, _, m, _, _, e := readHistoryArchive(p)
		if e != nil {
			t.Fatal(e)
		}
		head := m["head"].(string)
		c, _ := a.parseCommit(head)
		if len(c.Parents) != 1 || c.Parents[0] != parentHead {
			t.Fatal("wrong migration parent")
		}
		rr.Close()
		assertHistory(t, p, head, feature, c.Tree, 3+i)
		parentPath = p
		parentHead = head
	}
}
func TestManifestHeadConflictAndWorktreePreservation(t *testing.T) {
	r := newTestRepository()
	tree := r.tree("file", r.object("blob", []byte("bytes")))
	head := r.commit(tree, "", "root")
	p := historyFixture(t, r, map[string]string{"main": head}, "main", "", "")
	zr, _, files, m, _, _, e := readHistoryArchive(p)
	if e != nil {
		t.Fatal(e)
	}
	defer zr.Close()
	m["head"] = "wrong"
	bad := filepath.Join(t.TempDir(), "bad.mwp")
	if e = writeValidatedArchive(bad, files, m, nil); e != nil {
		t.Fatal(e)
	}
	if ValidateHistoryArchive("", bad, filepath.Join(t.TempDir(), "out"), "", "", "").OK {
		t.Fatal("accepted stale manifest")
	}
	// Canonicalization copies existing archive entries byte-for-byte.
	m["head"] = head
	out := filepath.Join(t.TempDir(), "good.mwp")
	if e = writeValidatedArchive(out, files, m, nil); e != nil {
		t.Fatal(e)
	}
	rd, e := zip.OpenReader(out)
	if e != nil {
		t.Fatal(e)
	}
	defer rd.Close()
	for _, f := range rd.File {
		if old := files[f.Name]; old != nil && f.Name != "mwp.json" {
			a, _ := f.Open()
			b, _ := old.Open()
			aa, _ := io.ReadAll(a)
			bb, _ := io.ReadAll(b)
			a.Close()
			b.Close()
			if string(aa) != string(bb) {
				t.Fatalf("changed %s", f.Name)
			}
		}
	}
}

func TestMergeValidationPreservesBothParentsAndOtherBranches(t *testing.T) {
	r := newTestRepository()
	tree := r.tree("file", r.object("blob", []byte("base")))
	base := r.commit(tree, "", "base")
	target := r.commit(tree, base, "target")
	other := r.commit(tree, base, "other")
	sourceTree := r.tree("file", r.object("blob", []byte("source")))
	source := r.commit(sourceTree, target, "source")
	targetPath := historyFixture(t, r, map[string]string{"main": target, "other": other}, "main", "", "")
	sourcePath := historyFixture(t, r, map[string]string{"main": source}, "main", "", "")
	delta := filepath.Join(t.TempDir(), "merge.mwp")
	merge := CreateFastForwardMergeArchive(targetPath, target, sourcePath, source, delta, "target", "", "", "main", "Mist", "merge", 1)
	if !merge.OK {
		t.Fatal(merge.Error)
	}
	out := filepath.Join(t.TempDir(), "full.mwp")
	v := ValidateHistoryArchive(targetPath, delta, out, target, "", "")
	if !v.OK {
		t.Fatal(v.Error)
	}
	assertHistory(t, out, merge.Head, target, sourceTree, 4)
	rr, a, _, _, refs, _, e := readHistoryArchive(out)
	if e != nil {
		t.Fatal(e)
	}
	defer rr.Close()
	if !a.reachable(source, merge.Head) || refs["other"] != other {
		t.Fatal("merge lost source or another branch")
	}
}

func TestGraphCapStillValidatesOlderObjects(t *testing.T) {
	r := newTestRepository()
	blob := r.object("blob", []byte("base"))
	tree := r.tree("file", blob)
	head := r.commit(tree, "", "base")
	base := head
	for i := 0; i < 205; i++ {
		head = r.commit(tree, head, fmt.Sprint(i))
	}
	in := historyFixture(t, r, map[string]string{"main": head}, "main", "", "")
	out := filepath.Join(t.TempDir(), "full.mwp")
	v := ValidateHistoryArchive("", in, out, "", "", "")
	if !v.OK {
		t.Fatal(v.Error)
	}
	if len(v.Manifest["commits"].([]any)) != 50 || len(v.Manifest["graph"].(map[string]any)["nodes"].([]any)) != 200 {
		t.Fatal("metadata caps changed")
	}
	missing := historyFixture(t, r, map[string]string{"main": head}, "main", "", base)
	if ValidateHistoryArchive("", missing, filepath.Join(t.TempDir(), "bad"), "", "", "").OK {
		t.Fatal("cap hid missing ancestor")
	}
}

func TestFullHistoryReplacementDropsOldBranches(t *testing.T) {
	old := newTestRepository()
	oldTree := old.tree("main.fractch", old.object("blob", []byte("old")))
	oldHead := old.commit(oldTree, "", "old")
	stored := historyFixture(t, old, map[string]string{"main": oldHead, "old-branch": oldHead}, "main", "", "")
	imported := newTestRepository()
	tree := imported.tree("main.fractch", imported.object("blob", []byte("imported")))
	base := imported.commit(tree, "", "imported base")
	head := imported.commit(tree, base, "imported head")
	incoming := historyFixture(t, imported, map[string]string{"custom": head, "release": base}, "custom", "", "")
	output := filepath.Join(t.TempDir(), "replacement.mwp")
	if ValidateHistoryArchive(stored, incoming, output, oldHead, "", "").OK {
		t.Fatal("ordinary save accepted unrelated history")
	}
	// The explicit replacement upload supplies no stored archive or ancestry constraints.
	result := ValidateHistoryArchive("", incoming, output, "", "", "", "saved-project", "")
	if !result.OK {
		t.Fatal(result.Error)
	}
	assertHistory(t, output, head, base, tree, 2)
	r, _, _, _, refs, branch, err := readHistoryArchive(output)
	if err != nil {
		t.Fatal(err)
	}
	defer r.Close()
	if branch != "custom" || len(refs) != 2 || refs["release"] != base || refs["old-branch"] != "" {
		t.Fatalf("replacement retained old refs or lost imported refs: %v", refs)
	}
	for _, bad := range []string{
		historyFixture(t, imported, map[string]string{"custom": head}, "custom", base, ""),
		historyFixture(t, imported, map[string]string{"custom": head}, "custom", "", base),
	} {
		if ValidateHistoryArchive("", bad, filepath.Join(t.TempDir(), "bad.mwp"), "", "", "").OK {
			t.Fatal("replacement accepted a delta or incomplete history")
		}
	}
}
func TestDeltaRejectsBaseTreeUsedAsBlob(t *testing.T) {
	r := newTestRepository()
	blob := r.object("blob", []byte("old"))
	tree := r.tree("main.fractch", blob)
	base := r.commit(tree, "", "base")
	stored := historyFixture(t, r, map[string]string{"main": base}, "main", "", "")
	delta := newTestRepository()
	for _, target := range []string{blob, tree} {
		next := delta.tree("main.fractch", target)
		head := delta.commit(next, base, "save")
		incoming := historyFixture(t, delta, map[string]string{"main": head}, "main", base, "")
		result := ValidateHistoryArchive(stored, incoming, filepath.Join(t.TempDir(), "out.mwp"), base, base, "")
		if result.OK != (target == blob) {
			t.Fatalf("base object %s accepted=%v", target[:8], result.OK)
		}
	}
}

func TestSaveValidatesEachBranchAgainstItsOwnHistory(t *testing.T) {
	r := newTestRepository()
	tree := r.tree("script.fractch", r.object("blob", []byte("project")))
	root := r.commit(tree, "", "root")
	main := r.commit(tree, root, "main work")
	feature := r.commit(tree, root, "feature work")
	stored := historyFixture(t, r, map[string]string{"main": main, "feature": feature}, "main", "", "")
	next := r.commit(tree, feature, "more work")
	nextMain := r.commit(tree, main, "next main")
	unrelated := r.commit(tree, "", "other project")
	for _, tc := range []struct {
		name   string
		branch string
		refs   map[string]string
		base   string
		ok     bool
	}{
		{"switch to an existing branch", "feature", map[string]string{"feature": feature}, main, true},
		{"commit on a sibling branch", "feature", map[string]string{"feature": next, "main": main}, main, true},
		{"full save after switching", "feature", map[string]string{"feature": next, "main": main}, "", true},
		{"new branch off a sibling", "copy", map[string]string{"copy": next}, main, true},
		{"new branch at an older commit", "old", map[string]string{"old": root}, main, true},
		{"both branches advanced", "feature", map[string]string{"feature": next, "main": nextMain}, main, true},
		{"merge targeting an inactive branch", "feature", map[string]string{"feature": next}, feature, true},
		{"same branch rewound with backup", "main", map[string]string{"main": root, "backup": main}, main, false},
		{"inactive branch rewound with backup", "main", map[string]string{"main": nextMain, "feature": root, "backup": feature}, main, false},
		{"switch onto a rewound branch", "feature", map[string]string{"feature": root, "backup": feature}, main, false},
		{"disconnected new branch", "copy", map[string]string{"copy": unrelated}, main, false},
		{"old active branch lost", "feature", map[string]string{"feature": next}, "", false},
		{"unknown base", "feature", map[string]string{"feature": next}, unrelated, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			current := tc.base
			if current == "" {
				current = main
			}
			in := historyFixture(t, r, tc.refs, tc.branch, tc.base, "")
			out := filepath.Join(t.TempDir(), "saved.mwp")
			got := ValidateHistoryArchive(stored, in, out, current, "", "")
			if got.OK != tc.ok {
				t.Fatalf("save ok=%t, want %t: %s", got.OK, tc.ok, got.Error)
			}
			if !tc.ok {
				if _, err := os.Stat(out); !os.IsNotExist(err) {
					t.Fatal("published a rejected archive")
				}
				return
			}
			if tc.branch == "copy" && got.PreviousHead != feature {
				t.Fatalf("first commit should be compared with its parent, got %q", got.PreviousHead)
			}
			reader, a, _, _, refs, branch, err := readHistoryArchive(out)
			if err != nil {
				t.Fatal(err)
			}
			defer reader.Close()
			if branch != tc.branch || refs[branch] != tc.refs[branch] || !a.reachable(main, refs["main"]) || !a.reachable(feature, refs["feature"]) {
				t.Fatalf("wrong history: %s %v", branch, refs)
			}
		})
	}
}

func TestSavePreservesForkAndChecksDeltaBaseOnBranchSwitch(t *testing.T) {
	r := newTestRepository()
	tree := r.tree("script.fractch", r.object("blob", []byte("project")))
	base := r.commit(tree, "", "fork")
	main := r.commit(tree, base, "main")
	feature := r.commit(tree, base, "feature")
	stored := historyFixture(t, r, map[string]string{"main": main, "feature": feature}, "main", "", "")
	incoming := historyFixture(t, newTestRepository(), map[string]string{"feature": feature}, "feature", main, "")
	out := filepath.Join(t.TempDir(), "out.mwp")
	if got := ValidateHistoryArchive(stored, incoming, out, main, base, ""); !got.OK || got.Manifest["baseCommit"] != base {
		t.Fatal(got.Error)
	}
	if ValidateHistoryArchive(stored, incoming, out, feature, base, "").OK {
		t.Fatal("accepted stale delta")
	}
	if ValidateHistoryArchive(stored, incoming, out, main, main, "").OK {
		t.Fatal("switched away from the recorded fork base")
	}
}

func TestWorktreeOnlyDeltaKeepsSavedRepositoryAndReplacesEditedFiles(t *testing.T) {
	repo := newTestRepository()
	tree := repo.tree("old.fractch", repo.object("blob", []byte("initial")))
	head := repo.commit(tree, "", "initial")
	tip := repo.commit(tree, head, "other work")
	base := historyFixture(t, repo, map[string]string{"main": head, "other": tip}, "main", "", "")
	reader, _, files, manifest, _, _, err := readHistoryArchive(base)
	if err != nil {
		t.Fatal(err)
	}
	defer reader.Close()
	keep := map[string]string{".git/config": "origin", ".gitignore": "ignored", "README.md": "notes", ".git/index": "staged"}
	extras, err := zip.OpenReader(writeTreeZip(t, keep))
	if err != nil {
		t.Fatal(err)
	}
	defer extras.Close()
	for _, file := range extras.File {
		files[file.Name] = file
	}
	stored := filepath.Join(t.TempDir(), "stored.mwp")
	if err := writeValidatedArchive(stored, files, manifest, nil); err != nil {
		t.Fatal(err)
	}
	manifest["worktree"], manifest["delta"], manifest["baseHead"] = true, true, head
	raw, err := json.Marshal(manifest)
	if err != nil {
		t.Fatal(err)
	}
	delta := writeTreeZip(t, map[string]string{
		"mwp.json": string(raw), ".git/HEAD": "ref: refs/heads/main\n", ".git/refs/heads/main": head,
		"new.fractch": "working code",
	})
	output := filepath.Join(t.TempDir(), "saved.mwp")
	got := ValidateHistoryArchive(stored, delta, output, head, "", string(raw))
	if !got.OK || got.PreviousHead != head || got.Head != head {
		t.Fatalf("bad worktree save: %+v", got)
	}
	saved, _, entries, metadata, refs, _, err := readHistoryArchive(output)
	if err != nil {
		t.Fatal(err)
	}
	defer saved.Close()
	if metadata["worktree"] != true || metadata["delta"] != false || refs["other"] != tip {
		t.Fatalf("lost a branch or worktree: %v", metadata)
	}
	keep["new.fractch"] = "working code"
	for name, want := range keep {
		content, err := saved.Open(name)
		if err != nil {
			t.Fatal(err)
		}
		data, err := io.ReadAll(content)
		content.Close()
		if err != nil || string(data) != want {
			t.Fatalf("unexpected content in %s", name)
		}
	}
	if entries["old.fractch"] != nil {
		t.Fatal("restored a deleted working file")
	}
}

func TestProjectOnlyCommitsAreLimitedToGeneratedRepositoryFiles(t *testing.T) {
	for _, tc := range []struct {
		name, ignore string
		notes, want  bool
	}{
		{"editor project", "", false, true},
		{"project notes", "", true, false},
		{"custom ignore", "*.txt", false, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			repo := newTestRepository()
			files := map[string]string{".gitignore": repo.object("blob", []byte(tc.ignore))}
			if tc.notes {
				files["README.md"] = repo.object("blob", []byte("notes"))
			}
			head := repo.commit(repo.nestedTree(files), "", "first")
			in := historyFixture(t, repo, map[string]string{"main": head}, "main", "", "")
			got := ValidateHistoryArchive("", in, filepath.Join(t.TempDir(), "save.mwp"), "", "", "")
			if !got.OK || got.Manifest["projectOnlyCommit"] != tc.want {
				t.Fatalf("incorrect save capability: %+v", got)
			}
		})
	}
}

func TestWorktreeOnlyDeltaFromCompactHistoryKeepsRepositoryFiles(t *testing.T) {
	repo := newTestRepository()
	tree := repo.nestedTree(map[string]string{
		".gitignore":  repo.object("blob", []byte("")),
		"README.md":   repo.object("blob", []byte("Project notes")),
		"old.fractch": repo.object("blob", []byte("old code")),
	})
	head := repo.commit(tree, "", "initial")
	base := historyFixture(t, repo, map[string]string{"main": head}, "main", "", "")
	raw, _ := json.Marshal(map[string]any{
		"format": "mistwarp-project", "version": 1, "head": head, "branch": "main", "delta": true,
		"baseHead": head, "worktree": true,
	})
	delta := writeTreeZip(t, map[string]string{
		"mwp.json": string(raw), ".git/HEAD": "ref: refs/heads/main\n", ".git/refs/heads/main": head,
		"new.fractch": "working code",
	})
	out := filepath.Join(t.TempDir(), "new.mwp")
	got := ValidateHistoryArchive(base, delta, out, head, "", string(raw))
	if !got.OK {
		t.Fatal(got.Error)
	}
	saved, _, files, _, _, _, err := readHistoryArchive(out)
	if err != nil {
		t.Fatal(err)
	}
	defer saved.Close()
	for name, want := range map[string]string{".gitignore": "", "README.md": "Project notes", "new.fractch": "working code"} {
		body, ok := readWorktreeEntry(files[name])
		if !ok || string(body) != want {
			t.Errorf("missing or changed %s in partial save", name)
		}
	}
	if files["old.fractch"] != nil {
		t.Fatal("restored a deleted project file")
	}

	legacy := writeTreeZip(t, map[string]string{
		"mwp.json": string(raw), ".git/HEAD": "ref: refs/heads/main\n", ".git/refs/heads/main": head,
		".git/index": "browser index", ".git/config": "browser config", ".gitignore": "", "new.fractch": "changed",
	})
	cleared := filepath.Join(t.TempDir(), "removed-notes.mwp")
	if res := ValidateHistoryArchive(out, legacy, cleared, head, "", string(raw)); !res.OK {
		t.Fatal(res.Error)
	}
	followUp := filepath.Join(t.TempDir(), "after-removal.mwp")
	if res := ValidateHistoryArchive(cleared, delta, followUp, head, "", string(raw)); !res.OK {
		t.Fatal(res.Error)
	}
	for _, path := range []string{cleared, followUp} {
		reader, _, entries, _, _, _, err := readHistoryArchive(path)
		if err != nil {
			t.Fatal(err)
		}
		reader.Close()
		if entries["README.md"] != nil {
			t.Fatalf("resurrected deliberately deleted project notes in %s", path)
		}
	}
}

func TestCompleteBranchListOnlyDropsMergedBranches(t *testing.T) {
	repo := newTestRepository()
	tree := repo.tree("project", repo.object("blob", []byte("hello")))
	root := repo.commit(tree, "", "initial")
	main := repo.commit(tree, root, "main")
	other := repo.commit(tree, root, "other")
	base := historyFixture(t, repo, map[string]string{"main": main, "merged": root, "other": other}, "main", "", "")
	for _, removeUnique := range []bool{false, true} {
		refs := map[string]string{"main": main}
		if !removeUnique {
			refs["other"] = other
		}
		incoming := historyFixture(t, newTestRepository(), refs, "main", main, "")
		reader, _, files, m, _, _, err := readHistoryArchive(incoming)
		if err != nil {
			t.Fatal(err)
		}
		m["completeRefs"], m["worktree"] = true, true
		delta := filepath.Join(t.TempDir(), "delta.mwp")
		err = writeValidatedArchive(delta, files, m, nil)
		reader.Close()
		if err != nil {
			t.Fatal(err)
		}
		out := filepath.Join(t.TempDir(), "out.mwp")
		got := ValidateHistoryArchive(base, delta, out, main, "", "")
		if removeUnique {
			if got.OK || got.Code != "history_diverged" {
				t.Fatal("removed unique history")
			}
			continue
		}
		if !got.OK {
			t.Fatal(got.Error)
		}
		_, savedRefs, manifest := branchNames(t, out)
		if len(savedRefs) != 2 || savedRefs["merged"] != "" || manifest["completeRefs"] != nil {
			t.Fatalf("incorrect saved branches: %v", savedRefs)
		}
	}
}

func TestBranchPathsCannotBeBothFilesAndDirectories(t *testing.T) {
	repo := newTestRepository()
	head := repo.commit(repo.tree("file", repo.object("blob", []byte("ok"))), "", "initial")
	base := historyFixture(t, repo, map[string]string{"main": head}, "main", "", "")
	incoming := historyFixture(t, newTestRepository(), map[string]string{"main/feature": head}, "main/feature", head, "")
	out := filepath.Join(t.TempDir(), "branch.mwp")
	if ValidateHistoryArchive(base, incoming, out, head, "", "").OK {
		t.Fatal("saved a branch ref as both a file and a directory")
	}
	if ManageBranchArchive(base, out, "create", "", "main/feature", "main", "").OK {
		t.Fatal("created a branch ref that cannot be checked out")
	}
}
