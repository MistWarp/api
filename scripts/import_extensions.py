import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

SITE = "https://extensions.mistium.com/"
SOURCE = "https://github.com/Mistium/extensions.mistium/blob/main/"
RUNS_PROJECT_CODE = {"evalplus.js", "python.js", "htmlinputs.js"}
ID_PATTERNS = [re.compile(r"\bid:\s*(['\"])([A-Za-z0-9]+)\1"), re.compile(r"\bid:\s*([A-Z_]+)\b")]


def block_id(source):
    named = ID_PATTERNS[0].search(source)
    if named:
        return named.group(2)
    constant = ID_PATTERNS[1].search(source)
    if constant:
        value = re.search(r"\b" + constant.group(1) + r"\s*=\s*['\"]([A-Za-z0-9]+)['\"]", source)
        if value:
            return value.group(1)
    return ""


def readable(name):
    return re.sub(r"[_\s]+", " ", name).strip()


def addresses(path):
    return list(dict.fromkeys(SITE + form for form in (
        path, urllib.parse.quote(path, safe="/!'()*~+,;=:@&$"), urllib.parse.quote(path, safe="/!'()*~"), urllib.parse.quote(path),
    )))


def listings(root, owner):
    metadata = json.loads((root / "generated-metadata/extensions-v0.json").read_text())
    versions = json.loads((root / "versions.json").read_text())
    for entry in metadata["extensions"]:
        folder = "featured" if entry["featured"] else "files"
        path = f"{folder}/{entry['filename']}"
        source = (root / path).read_text()
        image = entry["image"] if (root / entry["image"]).exists() else ""
        yield {
            "owner": owner,
            "name": readable(entry["name"]),
            "description": entry["description"],
            "blockId": block_id(source),
            "version": versions.get(entry["filename"], "1"),
            "homepage": SOURCE + urllib.parse.quote(path),
            "image": SITE + urllib.parse.quote(image) if image else "",
            "legacyUrls": addresses(path),
            "permissions": ["runs-code"] if entry["filename"].lower() in RUNS_PROJECT_CODE else [],
            "source": source,
        }


def send(api, token, listing):
    request = urllib.request.Request(
        f"{api}/admin/store/extensions",
        data=json.dumps(listing).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}", "User-Agent": "mistwarp-import"},
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read() or b"{}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("checkout", type=Path)
    parser.add_argument("--owner", default="mist")
    parser.add_argument("--api", default="https://api.mistwarp.org/v1")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    token = os.environ.get("MISTWARP_TOKEN", "")
    if not token and not args.dry_run:
        sys.exit("Set MISTWARP_TOKEN to an admin's session token.")
    failed = 0
    for listing in listings(args.checkout, args.owner):
        label = f"{listing['name']} {listing['version']} ({listing['blockId'] or 'no ID'})"
        if args.dry_run:
            print(label, "-", listing["description"])
            continue
        status, answer = send(args.api, token, listing)
        failed += status >= 400
        print(status, label, answer.get("error") or answer["extension"]["id"])
    if failed:
        sys.exit(f"{failed} not imported")


if __name__ == "__main__":
    main()
