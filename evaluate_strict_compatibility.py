"""Evaluate strict npm engine compatibility in the NodeMedic-FINE-R baseline.

Run from Windows PowerShell: python evaluate_strict_compatibility.py
Uses only the Python standard library and an existing Docker image.
"""

import csv
import re
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
EXPERIMENT = ROOT / "experiments" / "newer"
DATASET = EXPERIMENT / "newer-dataset.csv"
RESULTS = EXPERIMENT / "strict-evaluation-results.csv"
LOGS = EXPERIMENT / "strict-logs"
IMAGE = "nodemedic-finer:baseline"
BASELINE_NODE = "15.5.0"

PACKAGE_PATTERN = re.compile(r"(?:@[a-z0-9._-]+/)?[a-z0-9._-]+")
VERSION_PATTERN = re.compile(r"\d+\.\d+\.\d+(?:-[a-zA-Z0-9.-]+)?(?:\+[a-zA-Z0-9.-]+)?")

FIELDS = [
    "package", "version", "node_requirement", "baseline_node",
    "dependency_resolution", "engine_warning", "engine_error", "exit_code", "runtime_seconds",
]

# The package specification is passed separately as a positional argument.
# No NodeMedic analysis or package lifecycle scripts are requested.
SHELL_COMMAND = (
    'mkdir -p /tmp/compat-test && cd /tmp/compat-test && '
    'npm init -y && npm install "$1" --package-lock-only '
    '--ignore-scripts --save-exact --no-audit --no-fund --engine-strict '
    '&& test -f package-lock.json'
)


def main():
    if not DATASET.is_file():
        raise SystemExit(f"Dataset not found: {DATASET}")

    with DATASET.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        required = {"package", "version", "node_engine"}
        if not required.issubset(reader.fieldnames or []):
            raise SystemExit("CSV must contain package, version, and node_engine columns.")
        dataset = list(reader)

    if not dataset:
        raise SystemExit("Dataset is empty.")

    for row in dataset:
        package = row["package"].strip()
        version = row["version"].strip()
        if (not PACKAGE_PATTERN.fullmatch(package) or package.startswith("-")
                or not VERSION_PATTERN.fullmatch(version)):
            raise SystemExit(f"Unexpected package or version: {package}@{version}")

    try:
        check = subprocess.run(
            ["docker", "image", "inspect", IMAGE],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace",
        )
    except FileNotFoundError:
        raise SystemExit("Docker CLI not found. Start Docker Desktop and check PATH.")
    if check.returncode != 0:
        raise SystemExit(f"Cannot access baseline image {IMAGE}:\n{check.stderr}")

    LOGS.mkdir(parents=True, exist_ok=True)
    if RESULTS.exists():
        print(f"Note: replacing previous results in {RESULTS}")

    counts = {}
    with RESULTS.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=FIELDS)
        writer.writeheader()
        file.flush()

        for index, row in enumerate(dataset, 1):
            package = row["package"].strip()
            version = row["version"].strip()
            spec = f"{package}@{version}"
            print(f"[{index}/{len(dataset)}] Testing {spec} ...", flush=True)

            start = time.perf_counter()
            process = subprocess.run(
                ["docker", "run", "--rm", "--entrypoint", "sh", IMAGE,
                 "-c", SHELL_COMMAND, "compat-test", spec],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace",
            )
            elapsed = round(time.perf_counter() - start, 2)
            output = process.stdout or ""
            safe_name = re.sub(r"[^a-zA-Z0-9._-]", "_", package)
            (LOGS / f"{safe_name}-{version}.txt").write_text(output, encoding="utf-8")

            warning = bool(re.search(r"npm\s+WARN\s+EBADENGINE", output, re.IGNORECASE))
            engine_error = bool(re.search(r"npm\s+ERR!\s+code\s+EBADENGINE", output, re.IGNORECASE))
            if process.returncode != 0:
                status = "Failed - unsupported engine" if engine_error else "Failed - other error"
            elif warning:
                status = "Success with engine warnings"
            else:
                status = "Success"

            writer.writerow({
                "package": package,
                "version": version,
                "node_requirement": row["node_engine"],
                "baseline_node": BASELINE_NODE,
                "dependency_resolution": status,
                "engine_warning": warning,
                "engine_error": engine_error,
                "exit_code": process.returncode,
                "runtime_seconds": elapsed,
            })
            file.flush()
            counts[status] = counts.get(status, 0) + 1
            print(f"  {status} ({elapsed:.2f}s)", flush=True)

    print("\nStrict compatibility evaluation completed.")
    print(f"Total packages: {len(dataset)}")
    for status, count in counts.items():
        print(f"{status}: {count} ({100 * count / len(dataset):.1f}%)")
    print(f"\nResults: {RESULTS}")
    print(f"Logs:    {LOGS}")


if __name__ == "__main__":
    main()
