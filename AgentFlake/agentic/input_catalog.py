"""Read CSV/Google Sheets inputs and freeze the configuration used by a run."""
from collections import Counter
import csv
import hashlib
import io
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse
from urllib.request import urlopen


COLUMNS = ["test_type", "result_container", "zip", "module", "polluter/state setter",
           "flaky_test", "iterations", "config", "java", "nondexSeed", "url"]
TYPES = {"id", "nio", "od", "td", "unclassified", "unassigned", "brittle", "britle"}


def sheet_csv_url(url):
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != "docs.google.com":
        raise ValueError("Use a local CSV or an HTTPS Google Sheets URL.")
    match = re.fullmatch(r"/spreadsheets/d/([A-Za-z0-9_-]+)(?:/[^/]*)?/?", parsed.path)
    if not match:
        raise ValueError("Use the Google Sheet's /spreadsheets/d/<id>/edit URL.")
    query = parse_qs(parsed.query)
    fragment = parse_qs(parsed.fragment)
    gid = query.get("gid", fragment.get("gid", ["0"]))[0]
    if not gid.isdigit():
        raise ValueError("The Google Sheet tab gid must be numeric.")
    return urlunparse(("https", "docs.google.com",
                       f"/spreadsheets/d/{match.group(1)}/export", "",
                       urlencode({"format": "csv", "gid": gid}), ""))


def read_rows(source):
    source = str(source)
    if source.startswith(("http://", "https://")):
        url = sheet_csv_url(source)
        try:
            with urlopen(url, timeout=30) as response:
                data = response.read(10 * 1024 * 1024 + 1)
        except OSError as exc:
            raise ValueError("Could not download the Google Sheet. Enable read access "
                             "or download its CSV and supply the local path.") from exc
        if len(data) > 10 * 1024 * 1024:
            raise ValueError("CSV input exceeds 10 MiB.")
        text = data.decode("utf-8-sig")
    else:
        text = Path(source).expanduser().read_text(encoding="utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    columns = [(name or "").strip() for name in (reader.fieldnames or [])]
    if not columns or len(columns) != len(set(columns)):
        raise ValueError("CSV needs a header with unique column names.")
    reader.fieldnames = columns
    return columns, [{k: (v or "").strip() for k, v in row.items() if k is not None}
                     for row in reader if any(v for k, v in row.items() if k is not None)]


def load_catalog(source):
    columns, rows = read_rows(source)
    missing = set(COLUMNS) - set(columns)
    if missing:
        raise ValueError("Configuration CSV is missing columns: " + ", ".join(sorted(missing)))
    rows = [row for row in rows if row.get("result_container")]
    counts = Counter(row["result_container"] for row in rows)
    if any(n > 1 for n in counts.values()):
        raise ValueError("Duplicate result_container IDs in configuration CSV.")
    return rows


def select_subjects(rows, source):
    columns, subjects = read_rows(source)
    key = "result_container" if "result_container" in columns else "container"
    if key not in columns:
        raise ValueError("Subject CSV needs a container or result_container column.")
    # all_results.csv ends with aggregate rows having no test_type. They are
    # not subjects. A one-column list of IDs is also supported.
    subjects = [s for s in subjects if s.get(key) and
                ("test_type" not in columns or s.get("test_type"))]
    catalog = {row["result_container"]: row for row in rows}
    selected, seen = [], set()
    for subject in subjects:
        name = subject[key]
        if name in seen:
            raise ValueError(f"Duplicate subject: {name}")
        seen.add(name)
        if name not in catalog:
            raise ValueError(f"Subject absent from configuration CSV: {name}")
        row = catalog[name]
        if subject.get("test_type") and subject["test_type"].lower() != row["test_type"].lower():
            raise ValueError(f"Category mismatch for subject: {name}")
        selected.append(row)
    return selected


def validate_rows(rows):
    for row in rows:
        name = row["result_container"]
        category = row["test_type"].lower()
        if category not in TYPES:
            raise ValueError(f"{name}: unsupported test_type {category}")
        if row["java"] not in {"8", "11", "17"}:
            raise ValueError(f"{name}: unsupported Java version")
        for column in ("result_container", "zip", "module", "flaky_test", "config", "url"):
            if not row[column]:
                raise ValueError(f"{name}: missing {column}")
        if not row["iterations"].isdigit() or int(row["iterations"]) < 1:
            raise ValueError(f"{name}: iterations must be a positive integer")
        if category == "id" and not row["nondexSeed"]:
            raise ValueError(f"{name}: ID cases require nondexSeed")
        if category in {"od", "brittle", "britle"} and not row["polluter/state setter"]:
            raise ValueError(f"{name}: order-dependent cases require a polluter")
        if "#" not in row["flaky_test"]:
            raise ValueError(f"{name}: flaky_test must be Class#method")
        for column in COLUMNS:
            # Current type runners consume a simple comma-delimited shell row.
            # Reject values they cannot represent instead of silently misreading
            # a quoted Google Sheets cell.
            if any(c in row[column] for c in ',"\r\n'):
                raise ValueError(f"{name}: {column} contains CSV delimiters unsupported by the shell runners")


def snapshot_config(rows, directory):
    validate_rows(rows)
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=COLUMNS, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    writer.writerows(dict(row, test_type=row["test_type"].lower()) for row in rows)
    content = output.getvalue().encode()
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / ("config_" + hashlib.sha256(content).hexdigest() + ".csv")
    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as temp:
        temp.write(content)
        name = temp.name
    os.replace(name, target)
    return target.resolve()
