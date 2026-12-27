"""Download the assessment dataset if it is missing, then verify it.

    python scripts/fetch_dataset.py

The files are not in Git. An existing local copy is checked and left alone.
"""

import io
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.check_dataset import DEFAULT, check_dataset  # noqa: E402

URL = "https://d2ufls9ug2ki79.cloudfront.net/uploaded/1797832421911-twiggy_genie_v1.zip"
FILES = (
    "dishes.csv",
    "dishes.json",
    "intents.json",
    "restaurants.csv",
    "restaurants.json",
    "README.md",
)


def fetch():
    with urllib.request.urlopen(URL, timeout=60) as response:
        archive = zipfile.ZipFile(io.BytesIO(response.read()))
    DEFAULT.mkdir(parents=True, exist_ok=True)
    # Write known names only, so an unexpected archive cannot place files elsewhere.
    for name in FILES:
        (DEFAULT / name).write_bytes(archive.read(f"twiggy_genie_v1/{name}"))


if __name__ == "__main__":
    if not (DEFAULT / "dishes.json").is_file():
        fetch()
    print(check_dataset(DEFAULT))
