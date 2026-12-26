import argparse
import datetime
import os
from pathlib import Path


def archive(data):
    if os.environ.get("ROTUR_PROFILE_IMPORT_VERIFIED") != "yes":
        raise ValueError("Verify the import and review all exclusions first")
    delete_on = datetime.date.today() + datetime.timedelta(days=7)
    target = data / ("retired-profile-comments-delete-on-" + delete_on.isoformat())
    target.mkdir(mode=0o700)
    for path in (data / "comments").glob("profile-*.json*"):
        if path.suffix in (".json", ".jsonl"):
            path.rename(target / path.name)
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Archive stopped MistWarp threads for seven days after import verification. Remove the archive on the date in its name.")
    parser.add_argument("data", type=Path)
    print(archive(parser.parse_args().data))
