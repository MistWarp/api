package gitinspection

import (
	"archive/zip"
	"bytes"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"reflect"
	"sort"
	"strings"

	"mistwarp.local/gitinspection/rewrite"
)

// Resolve refs independently of client metadata. Ambiguous entries and packed
// history are rejected; callers return a recoverable conflict.
func readHistoryArchive(path string) (*zip.ReadCloser, archive, map[string]*zip.File, map[string]any, map[string]string, string, error) {
	r, a, err := openArchive(path)
	if err != nil {
		return nil, a, nil, nil, nil, "", err
	}
	fail := func(e string) (*zip.ReadCloser, archive, map[string]*zip.File, map[string]any, map[string]string, string, error) {
		r.Close()
		return nil, a, nil, nil, nil, "", fmt.Errorf("%s", e)
	}
	files := map[string]*zip.File{}
	refs := map[string]string{}
	m := map[string]any{}
	head := ""
	read := func(f *zip.File) ([]byte, error) {
		if f.UncompressedSize64 > maxObjectBytes {
			return nil, fmt.Errorf("entry too large")
		}
		s, e := f.Open()
		if e != nil {
			return nil, e
		}
		defer s.Close()
		return io.ReadAll(io.LimitReader(s, maxObjectBytes+1))
	}
	for _, f := range r.File {
		if f.FileInfo().IsDir() {
			continue
		}
		if files[f.Name] != nil {
			return fail("duplicate archive entry")
		}
		files[f.Name] = f
		if f.Name == ".git/packed-refs" || strings.HasPrefix(f.Name, ".git/objects/pack/") {
			return fail("expand packed history before uploading")
		}
		if f.Name == "mwp.json" {
			b, e := read(f)
			if e != nil || json.Unmarshal(b, &m) != nil {
				return fail("invalid manifest")
			}
		}
		if f.Name == ".git/HEAD" {
			b, e := read(f)
			if e != nil {
				return fail("invalid HEAD")
			}
			head = strings.TrimSpace(string(b))
		}
		if strings.HasPrefix(f.Name, ".git/refs/") {
			if !strings.HasPrefix(f.Name, ".git/refs/heads/") {
				return fail("unsupported history ref")
			}
			branch := strings.TrimPrefix(f.Name, ".git/refs/heads/")
			b, e := read(f)
			oid := strings.TrimSpace(string(b))
			if e != nil || !validBranchName(branch) || !validRestoreOID(oid) {
				return fail("invalid branch ref")
			}
			refs[branch] = oid
		}
	}
	branch := strings.TrimPrefix(head, "ref: refs/heads/")
	if !strings.HasPrefix(head, "ref: refs/heads/") || refs[branch] == "" {
		return fail("HEAD must resolve to a branch")
	}
	if m["head"] != refs[branch] || m["branch"] != branch {
		return fail("manifest disagrees with HEAD/refs")
	}
	return r, a, files, m, refs, branch, nil
}
func checkBranchPaths(refs map[string]string) error {
	for name := range refs {
		prefix := name
		for {
			i := strings.LastIndexByte(prefix, '/')
			if i < 0 {
				break
			}
			prefix = prefix[:i]
			if _, exists := refs[prefix]; exists {
				return fmt.Errorf("branch %q conflicts with %q", name, prefix)
			}
		}
	}
	return nil
}

func repositoryHistory(a archive, refs map[string]string, branch string) ([]any, map[string]any, error) {
	if err := checkBranchPaths(refs); err != nil {
		return nil, nil, err
	}
	commits := []any{}
	nodes := []any{}
	logs := []any{}
	branches := []string{branch}
	for b := range refs {
		if b != branch {
			branches = append(branches, b)
		}
	}
	sort.Strings(branches[1:])
	seen := map[string]map[string]any{}
	trees := map[string]bool{}
	checked := map[string]verifiedTree{}
	for _, b := range branches {
		queue := []string{refs[b]}
		visited := map[string]bool{}
		oids := []string{}
		for len(queue) > 0 {
			oid := queue[0]
			queue = queue[1:]
			if visited[oid] {
				continue
			}
			visited[oid] = true
			if len(visited) > maxReachable {
				return nil, nil, fmt.Errorf("history exceeds validation limit")
			}
			c, ok := a.parseCommit(oid)
			if !ok {
				return nil, nil, fmt.Errorf("missing or invalid commit %s", oid)
			}
			if !trees[c.Tree] {
				if !a.verifyTree(c.Tree, checked) {
					return nil, nil, fmt.Errorf("missing or invalid tree/blob for %s", oid)
				}
				trees[c.Tree] = true
			}
			if len(oids) < 200 {
				oids = append(oids, oid)
			}
			if b == branch && len(commits) < 50 {
				commits = append(commits, map[string]any{"sha": oid, "message": c.Message, "author": c.Author, "date": c.Date})
			}
			if seen[oid] == nil && len(nodes) < 200 {
				node := map[string]any{"sha": oid, "message": c.Message, "author": c.Author, "date": c.Date, "parents": c.Parents, "branches": []string{}}
				nodes = append(nodes, node)
				seen[oid] = node
			}
			if node := seen[oid]; node != nil && oid == refs[b] {
				node["branches"] = append(node["branches"].([]string), b)
			}
			queue = append(queue, c.Parents...)
		}
		logs = append(logs, map[string]any{"branch": b, "oids": oids})
	}
	return commits, map[string]any{"branches": branches, "branchLogs": logs, "nodes": nodes}, nil
}

type verifiedTree struct {
	files  int
	height int
}

func (a archive) verifyTree(rootOID string, checked map[string]verifiedTree) bool {
	active := map[string]bool{}
	var walk func(string, int) (verifiedTree, bool)
	walk = func(treeOID string, depth int) (verifiedTree, bool) {
		if known, ok := checked[treeOID]; ok {
			return known, depth+known.height <= maxTreeDepth
		}
		if depth > maxTreeDepth || active[treeOID] {
			return verifiedTree{}, false
		}
		active[treeOID] = true
		defer delete(active, treeOID)
		kind, body, ok := a.readObject(treeOID)
		if !ok || kind != "tree" {
			return verifiedTree{}, false
		}
		result := verifiedTree{}
		position := 0
		for position < len(body) {
			space := bytes.IndexByte(body[position:], ' ')
			if space < 1 {
				return verifiedTree{}, false
			}
			space += position
			nul := bytes.IndexByte(body[space+1:], 0)
			if nul < 1 {
				return verifiedTree{}, false
			}
			nul += space + 1
			if nul+21 > len(body) {
				return verifiedTree{}, false
			}
			mode := string(body[position:space])
			name := string(body[space+1 : nul])
			if name == "" || name == "." || name == ".." || strings.ContainsAny(name, "/\\") {
				return verifiedTree{}, false
			}
			childOID := hex.EncodeToString(body[nul+1 : nul+21])
			position = nul + 21
			if mode == "40000" || mode == "040000" {
				child, ok := walk(childOID, depth+1)
				if !ok {
					return verifiedTree{}, false
				}
				result.files += child.files
				result.height = max(result.height, child.height+1)
			} else {
				if !a.isBlob(childOID, checked) {
					return verifiedTree{}, false
				}
				result.files++
			}
			if result.files > maxTreeFiles {
				return verifiedTree{}, false
			}
		}
		if position != len(body) {
			return verifiedTree{}, false
		}
		checked[treeOID] = result
		return result, true
	}
	_, ok := walk(rootOID, 0)
	return ok
}

func (a archive) isBlob(oid string, checked map[string]verifiedTree) bool {
	key := "blob:" + oid
	if _, ok := checked[key]; ok {
		return true
	}
	if a.trusted[oid] {
		if a.objectKind(oid) != "blob" {
			return false
		}
	} else if kind, _, ok := a.readObject(oid); !ok || kind != "blob" {
		return false
	}
	checked[key] = verifiedTree{}
	return true
}

func (a archive) connectedBranch(head string, oldRefs map[string]string) bool {
	ancestors, ok := a.reachableSet(head)
	if !ok {
		return false
	}
	pending := make([]string, 0, len(oldRefs))
	for _, tip := range oldRefs {
		pending = append(pending, tip)
	}
	seen := make(map[string]bool)
	for len(pending) > 0 {
		oid := pending[0]
		pending = pending[1:]
		if ancestors[oid] {
			return true
		}
		if seen[oid] {
			continue
		}
		seen[oid] = true
		if commit, ok := a.parseCommit(oid); ok {
			pending = append(pending, commit.Parents...)
		}
	}
	return false
}

func (a archive) checkSaveHistory(refs, oldRefs map[string]string, branch, oldBranch, currentHead, forkBase string) string {
	head := refs[branch]
	if currentHead != "" {
		switch {
		case len(oldRefs) == 0:
			if !a.reachable(currentHead, head) {
				return "This save is missing the project's saved history."
			}
		case currentHead != oldRefs[oldBranch] && currentHead != oldRefs[branch]:
			return "The saved project and its history disagree. Refresh the project before saving."
		case oldRefs[branch] == "" && !a.connectedBranch(head, oldRefs):
			return "This branch does not share any commits with the saved project."
		}
	}
	if forkBase != "" && !a.reachable(forkBase, head) {
		return "This branch is missing the original commit of the remix."
	}
	heads := make([]string, 0, len(refs))
	for _, tip := range refs {
		heads = append(heads, tip)
	}
	allHeads := strings.Join(heads, ",")
	for name, previous := range oldRefs {
		if tip := refs[name]; tip != "" {
			if previous != tip && !a.reachable(previous, tip) {
				return fmt.Sprintf("Saving would replace newer commits on branch %q.", name)
			}
		} else if !a.reachable(previous, allHeads) {
			return fmt.Sprintf("Saving would discard commits from branch %q.", name)
		}
	}
	return ""
}

func (a archive) canCommitProjectOnly(head string, files map[string]*zip.File) bool {
	if files["README.md"] != nil {
		return false
	}
	if ignore := files[".gitignore"]; ignore != nil && ignore.UncompressedSize64 != 0 {
		return false
	}
	commit, ok := a.parseCommit(head)
	if !ok {
		return false
	}
	entries, ok := a.readTreeEntries(commit.Tree)
	if !ok {
		return false
	}
	_, notes := entries["README.md"]
	return !notes && entries[".gitignore"].OID == gitBlobOID(nil)
}

func (a archive) inheritedWorktreeFiles(head string, files map[string]*zip.File, wasWorktree bool) (map[string][]byte, error) {
	commit, ok := a.parseCommit(head)
	if !ok {
		return nil, fmt.Errorf("saved commit is unavailable")
	}
	entries, ok := a.readTreeEntries(commit.Tree)
	if !ok {
		return nil, fmt.Errorf("saved files are unavailable")
	}
	inherited := map[string][]byte{}
	for _, name := range []string{".gitignore", "README.md"} {
		entry, present := entries[name]
		if !present || entry.Dir || files[name] != nil || (wasWorktree && name == "README.md") {
			continue
		}
		kind, body, ok := a.readObject(entry.OID)
		if !ok || kind != "blob" {
			return nil, fmt.Errorf("saved %s is unavailable", name)
		}
		inherited[name] = body
	}
	return inherited, nil
}

// Full archives must be independently complete. Deltas are validated against
// their declared materialized base. Both emit a canonical full archive, so
// publication never relies on stale client graphs or drops required layers.
func ValidateHistoryArchive(basePath, incomingPath, outputPath, currentHead, forkBase, clientJSON string, identity ...string) restoreResult {
	r, a, files, m, refs, branch, err := readHistoryArchive(incomingPath)
	if err != nil {
		return restoreResult{Error: err.Error()}
	}
	defer r.Close()
	client := map[string]any{}
	if clientJSON != "" {
		if json.Unmarshal([]byte(clientJSON), &client) != nil {
			return restoreResult{Error: "invalid history metadata"}
		}
		for _, k := range []string{"head", "branch", "delta", "baseHead"} {
			if !reflect.DeepEqual(client[k], m[k]) {
				return restoreResult{Error: "client metadata disagrees with archive: " + k}
			}
		}
	}
	delta, _ := m["delta"].(bool)
	oldRefs := map[string]string{}
	oldBranch := ""
	var inherited map[string][]byte
	if basePath != "" {
		br, stored, bf, baseManifest, brefs, bbranch, e := readHistoryArchive(basePath)
		if e != nil {
			return restoreResult{Error: "stored history: " + e.Error()}
		}
		defer br.Close()
		oldRefs = brefs
		oldBranch = bbranch
		if delta {
			a.trusted = map[string]bool{}
			for n, f := range bf {
				if strings.HasPrefix(n, ".git/objects/") && files[n] == nil {
					files[n] = f
					a.objects[n] = f
					a.trusted[strings.ReplaceAll(strings.TrimPrefix(n, ".git/objects/"), "/", "")] = true
				}
			}
			projectFilesOnly := m["worktree"] == true && m["completeRefs"] != true && len(refs) == 1 &&
				files[".git/index"] == nil && files[".git/config"] == nil && files[".gitignore"] == nil
			if files[".git/config"] == nil && bf[".git/config"] != nil {
				files[".git/config"] = bf[".git/config"]
			}
			if projectFilesOnly && branch == bbranch && refs[branch] == currentHead {
				for _, name := range []string{".git/index", ".gitignore", "README.md"} {
					if files[name] == nil && bf[name] != nil {
						files[name] = bf[name]
					}
				}
				inherited, e = stored.inheritedWorktreeFiles(currentHead, files, baseManifest["worktree"] == true)
				if e != nil {
					return restoreResult{Error: e.Error()}
				}
			}
			for b, h := range brefs {
				if refs[b] == "" && m["completeRefs"] != true {
					refs[b] = h
					files[".git/refs/heads/"+b] = bf[".git/refs/heads/"+b]
				}
			}
		}
	}
	if delta && (basePath == "" || currentHead == "" || m["baseHead"] != currentHead) {
		return restoreResult{Error: "The saved history changed before this upload finished.", Code: "workspace_base_changed"}
	}
	commits, graph, e := repositoryHistory(a, refs, branch)
	if e != nil {
		return restoreResult{Error: e.Error()}
	}
	head := refs[branch]
	if problem := a.checkSaveHistory(refs, oldRefs, branch, oldBranch, currentHead, forkBase); problem != "" {
		return restoreResult{Error: problem, Code: "history_diverged"}
	}
	delete(m, "completeRefs")
	m["projectOnlyCommit"] = a.canCommitProjectOnly(head, files)
	m["commits"] = commits
	m["graph"] = graph
	m["head"] = head
	m["branch"] = branch
	m["delta"] = false
	m["baseHead"] = nil
	m["baseCommit"] = nil
	if forkBase != "" {
		m["baseCommit"] = forkBase
	}
	if len(identity) == 2 {
		m["projectId"] = identity[0]
		m["remixParent"] = nil
		if identity[1] != "" {
			m["remixParent"] = identity[1]
		}
	}
	if err := writeValidatedArchive(outputPath, files, m, inherited); err != nil {
		return restoreResult{Error: err.Error()}
	}
	previousHead := oldRefs[branch]
	if previousHead == "" && currentHead != "" {
		if commit, ok := a.parseCommit(head); ok && len(commit.Parents) > 0 {
			previousHead = commit.Parents[0]
		}
	}
	return restoreResult{OK: true, Head: head, PreviousHead: previousHead, Manifest: m}
}
func writeValidatedArchive(path string, files map[string]*zip.File, m map[string]any, inherited map[string][]byte) (err error) {
	out, err := os.Create(path)
	if err != nil {
		return err
	}
	w := zip.NewWriter(out)
	defer func() {
		if e := w.Close(); err == nil {
			err = e
		}
		if e := out.Close(); err == nil {
			err = e
		}
		if err != nil {
			os.Remove(path)
		}
	}()
	for n, f := range files {
		if n == "mwp.json" || n == ".git/shallow" || n == ".git/HEAD" || n == assetReferencesEntry {
			continue
		}
		s, e := f.OpenRaw()
		if e != nil {
			return e
		}
		d, e := w.CreateRaw(&f.FileHeader)
		if e == nil {
			_, e = io.Copy(d, s)
		}
		if e != nil {
			return e
		}
	}
	for name, body := range inherited {
		destination, err := w.Create(name)
		if err != nil {
			return err
		}
		if _, err := destination.Write(body); err != nil {
			return err
		}
	}
	h, err := w.Create(".git/HEAD")
	if err != nil {
		return err
	}
	if _, err = fmt.Fprintf(h, "ref: refs/heads/%s\n", m["branch"]); err != nil {
		return err
	}
	d, err := w.Create("mwp.json")
	if err != nil {
		return err
	}
	return json.NewEncoder(d).Encode(m)
}
func ValidateHistoryArchiveJSON(basePath, incomingPath, outputPath, currentHead, forkBase, clientJSON string, identity ...string) string {
	b, _ := json.Marshal(ValidateHistoryArchive(basePath, incomingPath, outputPath, currentHead, forkBase, clientJSON, identity...))
	return string(b)
}
func generateHistoryFromOptions(options rewrite.GeneratedHistoryOptions) string {
	if options.ParentArchivePath == "" && options.ParentHead == "" {
		head, manifest, err := rewrite.WriteGeneratedHistoryArchiveWithManifest(options)
		if err != nil || head == "" {
			return failure("could not generate history")
		}
		b, _ := json.Marshal(restoreResult{OK: true, Head: head, Manifest: manifest})
		return string(b)
	}
	temporary := options.OutputPath + ".generated"
	defer os.Remove(temporary)
	staged := options
	staged.OutputPath = temporary
	if head, err := rewrite.WriteGeneratedHistoryArchive(staged); err != nil || head == "" {
		return failure("could not generate history")
	}
	return ValidateHistoryArchiveJSON("", temporary, options.OutputPath, "", options.ParentHead, "", options.ProjectID, options.ParentID)
}

func GenerateHistoryArchiveJSON(projectJSONPath, assetsPath, outputPath, projectID, owner string, created float64, parentPath, parentHead string, parentID ...string) string {
	parent := ""
	if len(parentID) > 0 {
		parent = parentID[0]
	}
	return generateHistoryFromOptions(rewrite.GeneratedHistoryOptions{
		ProjectJSONPath:   projectJSONPath,
		AssetsPath:        assetsPath,
		OutputPath:        outputPath,
		ProjectID:         projectID,
		Owner:             owner,
		CreatedAtMillis:   created,
		ParentArchivePath: parentPath,
		ParentHead:        parentHead,
		ParentID:          parent,
	})
}

func GenerateHistoryArchiveWithDirsJSON(projectJSONPath, assetNamesJSON, assetDirsText, outputPath, projectID, owner string, created float64, parentPath, parentHead string, parentID ...string) string {
	var names []string
	if assetNamesJSON != "" && json.Unmarshal([]byte(assetNamesJSON), &names) != nil {
		return failure("invalid asset list")
	}
	dirs := []string{}
	for _, dir := range strings.Split(assetDirsText, "\n") {
		if trimmed := strings.TrimSpace(dir); trimmed != "" {
			dirs = append(dirs, trimmed)
		}
	}
	parent := ""
	if len(parentID) > 0 {
		parent = parentID[0]
	}
	return generateHistoryFromOptions(rewrite.GeneratedHistoryOptions{
		ProjectJSONPath:   projectJSONPath,
		AssetNames:        names,
		AssetDirs:         dirs,
		OutputPath:        outputPath,
		ProjectID:         projectID,
		Owner:             owner,
		CreatedAtMillis:   created,
		ParentArchivePath: parentPath,
		ParentHead:        parentHead,
		ParentID:          parent,
	})
}

// ForkHistoryArchive resolves the requested branch from actual refs and emits
// a compact archive. The editor checks out that tree rather than a stale worktree.
func ForkHistoryArchive(sourcePath, outputPath, branch, projectID, parentID string) restoreResult {
	r, a, files, m, refs, _, err := readHistoryArchive(sourcePath)
	if err != nil {
		return restoreResult{Error: err.Error()}
	}
	defer r.Close()
	head := refs[branch]
	if head == "" {
		return restoreResult{Error: "requested branch does not exist"}
	}
	commits, graph, err := repositoryHistory(a, refs, branch)
	if err != nil {
		return restoreResult{Error: err.Error()}
	}
	m["head"] = head
	m["branch"] = branch
	m["commits"] = commits
	m["graph"] = graph
	m["projectId"] = projectID
	m["remixParent"] = parentID
	m["baseCommit"] = head
	m["delta"] = false
	m["baseHead"] = nil
	m["worktree"] = false
	for n := range files {
		if !strings.HasPrefix(n, ".git/") {
			delete(files, n)
		}
	}
	if err := writeValidatedArchive(outputPath, files, m, nil); err != nil {
		return restoreResult{Error: err.Error()}
	}
	return restoreResult{OK: true, Head: head, Manifest: m}
}
func ForkHistoryArchiveJSON(sourcePath, outputPath, branch, projectID, parentID string) string {
	b, _ := json.Marshal(ForkHistoryArchive(sourcePath, outputPath, branch, projectID, parentID))
	return string(b)
}
