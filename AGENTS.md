# AGENTS.md

mistwarp-api is the OSL backend behind https://api.mistwarp.org/v1, for the MistWarp community site and editor (scratch-gui). It needs OSL 30.3. Community data is in SQLite (`data/community.db`), other state is JSON under `data/`, and project files are in Cloudflare R2.

## Where code goes

- `main.osl` only composes the app: it imports every domain, runs startup and migrations, registers routes and starts the server. Don't put features in it.
- `src/<domain>/` holds everything else (config, core, http, auth, storage, projects, extensions, history, git, games, realtime, community, admin, classroom, rotur). The [Backend Overview](https://mistwarp.org/docs/backend/overview/) describes what each owns.
- Inside a domain, each resource gets its own folder (`src/projects/uploads/`, `src/community/news/`) and each file does one job, named for it in lowercase with underscores. The folder already gives the context, so don't repeat it in the filename. Aim for under 250 lines.
- Every folder is its own OSL module, and importing a folder doesn't import its subfolders. A domain's `index.osl` imports them, so add new folders there.
- Handlers read the request, check access, call an operation and answer. When two handlers make the same change, put it in one operation and call it from both: `withdrawProject` in `src/projects/access/withdraw.osl` makes a project private for unsharing, blocked extensions and reports alike.
- `extension-reviewer/` is a separate Node service that reviews extensions sent to the store. It only talks to the API over `/v1/extension-reviews`.
- A class built with a literal (`ForkRequest{...}`) has to be declared in the same file as the literal.
- Each file has an `export {...}` block after its imports, listing what other folders may use; anything not listed is private. Keep exports minimal.
- A domain registers its routes in its own `routes.osl` (`registerXRoutes(api)`). Global caches live next to the code that uses them. Tests sit beside their source as `<name>.test.osl`.

## The /v1 contract

The editor and site depend on every path, method, middleware order, body limit and response shape. Don't change them unless the task is to. `python3 scripts/route_dump.py .` prints every route with its middleware, so diff its output before and after any routing change. `python3 scripts/e2e_smoke.py <old binary> <new binary>` runs an offline end-to-end pass against two builds and diffs their responses.

## OSL traps

- String `.len` counts characters. Use `.as<byte[]>.len` for anything measured in bytes: stored sizes, quotas, body caps, R2 objects.
- Arrays are shared on assignment, when passed to a function, and through `obj.field ?? []` or `.assertElse(array, [])`, so changing the result changes the stored object. `.assert(array)` and function returns copy, so after changing a copied array, write it back (`obj.field = list`).
- Never write a project record you loaded earlier back whole: whatever changed in between is lost. Use `changeProject(id, change)`, which loads the latest record and saves it under a short lock, so keep Rotur calls, uploads and other project changes out of `change`. Work that takes longer holds `projectSaveLock(id)`, keeps `projectFields(project)` from when it loaded the record, and ends with `saveProjectChanges`, which stores only the fields it changed. History, project.json and asset fields may only change under `projectSaveLock`, and so may moves to and from the trash.
- `result`, `set`, `error`, `option`, `xml`, `thread`, `unknown` and `channel` are reserved type names, so don't use them as variable names.
- Timeouts are in milliseconds everywhere, and `{timeout: 10}` gives up almost at once without a warning. `thread.sleep` takes milliseconds too, while `wait` takes seconds.
- The runtime throws where older versions returned defaults. Read request values as `(c.query("x") ?? "")`, parse bodies with `requestJSON(c)`, discard unused calls with `void`, and end fallible reads with `.unwrapOr(<default>)`.
- `r2Client.upload` throws on a `byte[]` that comes from a `byte[] | string` parameter, so pass `body.as<byte[]>`.
- `fs.writeFile` flushes the file and its folder to disk before it returns. Keep that for anything stored: a flush also protects the saves before it, and without it a power cut can lose about 30 seconds of them. Pass `{durable: false}` only for caches and temporary files.

## Checks

`osl test`, `osl lsp check main.osl`, `osl compile main.osl -o main`, and `python3 scripts/check_conventions.py`. CI (`.github/workflows/test.yml`) runs all of them plus the smoke test, with OSL pinned to a commit.

OSL style is enforced by the `lint` section of `opal.json`, which OSL's own linter applies in every check, test and compile. It makes comments (`OSL-COMMENT`) and top-level variables without a declared type (`OSL-UNTYPED-GLOBAL`) errors. `OSL-OBJECT-PARAM` and `OSL-LONG-FUNCTION` are warnings for now. The only comments allowed are the `// osl-disable-next-line` and `// osl-disable-file` directives. They must name the codes they turn off and can never turn off `OSL-COMMENT`, which the conventions script checks. The caches that hold whole-collection snapshots stay `auto` behind `// osl-disable-next-line OSL-UNTYPED-GLOBAL`, because a typed `*cache.Cache` converts every value it returns and those values are read on every request. `scripts/check_conventions.py` covers everything else: it rejects code comments in the Go and Python lines you add, and em dashes in the added lines of every text file, OSL included.

## Working here

- The default branch is `main`. Open PRs with `gh pr create -R MistWarp/api --base main`.
- Never deploy, restart or SSH to the production server unless explicitly asked.
- New behaviour comes with tests. A refactor keeps the route dump and the smoke diff identical.
- Never add `Co-Authored-By` or any AI or tool attribution to commits or PRs.
- READMEs are overviews. Documentation goes in the Backend section of MistWarp/docs (https://mistwarp.org/docs/backend/overview/).
