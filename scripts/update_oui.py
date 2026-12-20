import argparse
import csv
import io
import json
import urllib.request
from pathlib import Path

IEEE_OUI_CSV_URL = "https://standards-oui.ieee.org/oui/oui.csv"
DEFAULT_OUTPUT = Path("app/discovery/data/oui.json")


def _format_prefix(raw_assignment: str) -> str | None:
    cleaned = raw_assignment.strip().lower()
    if len(cleaned) != 6 or any(ch not in "0123456789abcdef" for ch in cleaned):
        return None
    return f"{cleaned[0:2]}:{cleaned[2:4]}:{cleaned[4:6]}"


def download_and_parse_oui(url: str = IEEE_OUI_CSV_URL) -> dict[str, str]:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "NetWatch-OUI-Updater/1.1"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        content = response.read().decode("utf-8", errors="replace")

    reader = csv.DictReader(io.StringIO(content))
    vendors: dict[str, str] = {}
    for row in reader:
        prefix = _format_prefix(row.get("Assignment", ""))
        org = (row.get("Organization Name") or "").strip()
        if prefix and org:
            vendors[prefix] = org
    return dict(sorted(vendors.items()))


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Download official IEEE MA-L OUI vendor registry into NetWatch oui.json"
    )
    parser.add_argument("--url", default=IEEE_OUI_CSV_URL, help="IEEE OUI CSV URL")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="Output JSON path")
    parser.add_argument(
        "--merge",
        action="store_true",
        help="Preserve existing entries not present in the downloaded registry",
    )
    args = parser.parse_args()

    vendors = download_and_parse_oui(args.url)
    if args.merge and args.output.is_file():
        existing: dict[str, str] = json.loads(args.output.read_text(encoding="utf-8"))
        merged = {**existing, **vendors}
        vendors = dict(sorted(merged.items()))

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(vendors, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {len(vendors):,} IEEE OUI prefixes to {args.output}")


if __name__ == "__main__":
    main()

