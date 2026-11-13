"""Immutable season snapshots. Rebuilds never refresh the source silently."""

import csv
import io
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

from .io import sha256, write_json

REQUIRED = {"Div", "Date", "HomeTeam", "AwayTeam", "FTHG", "FTAG", "FTR"}


def safe_name(value):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", value):
        raise ValueError("Snapshot/dataset identifiers must be simple names, not paths")
    return value


def season_code(season):
    if not re.fullmatch(r"20\d{2}/\d{2}", season):
        raise ValueError(f"Invalid season: {season}")
    if int(season[-2:]) != (int(season[:4]) + 1) % 100:
        raise ValueError(f"Invalid season: {season}")
    return season[2:4] + season[-2:]


def parse_source(data):
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ValueError("Unsupported CSV encoding")
    reader = csv.DictReader(io.StringIO(text, newline=""))
    if not REQUIRED.issubset(reader.fieldnames or []):
        raise ValueError("Response is not an EPL season CSV with required columns")
    if len(reader.fieldnames) != len(set(reader.fieldnames)):
        raise ValueError("Duplicate CSV column names")
    rows = list(reader)
    if not rows or any(None in row for row in rows):
        raise ValueError("Empty or malformed season CSV")
    return rows, encoding, reader.fieldnames


def acquire(root, config, snapshot_id):
    folder = Path(root) / "data/raw" / safe_name(snapshot_id)
    folder.mkdir(parents=True, exist_ok=False)
    manifest = {"snapshot_id": snapshot_id, "configuration_version": config["configuration_version"],
                "complete": False, "sources": []}
    write_json(folder / "manifest.json", manifest)
    for season in config["seasons"]:
        code = season_code(season)
        url = f"{config['source_base_url'].rstrip('/')}/{code}/E0.csv"
        for attempt in range(3):
            try:
                request = Request(url, headers={"User-Agent": "EPL-FYP-DataPipeline/0.1"})
                with urlopen(request, timeout=45) as response:
                    if response.status != 200:
                        raise ValueError(f"HTTP {response.status}: {url}")
                    data = response.read()
                    resolved_url = response.url
                break
            except (URLError, TimeoutError):
                if attempt == 2:
                    raise
                time.sleep(attempt + 1)
        rows, encoding, columns = parse_source(data)
        filename = f"E0_{code}.csv"
        (folder / filename).write_bytes(data)
        manifest["sources"].append({"source_url": url, "resolved_url": resolved_url, "season": season,
            "retrieved_at_utc": datetime.now(timezone.utc).isoformat(), "sha256": sha256(data),
            "original_row_count": len(rows), "filename": filename, "encoding": encoding,
            "columns": columns})
        write_json(folder / "manifest.json", manifest)
        print(f"Downloaded {season}: {len(rows)} rows", flush=True)
    manifest["complete"] = True
    write_json(folder / "manifest.json", manifest)
    return folder
