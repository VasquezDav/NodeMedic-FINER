#!/usr/bin/env python3
"""Collect npm registry metadata for a reproducible, post-October-2023 dataset."""
import argparse
import csv
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

BASE = Path(__file__).resolve().parent
FIELDS = [
    'package', 'version', 'published', 'package_created', 'cohort',
    'node_engine', 'npm_engine', 'module_type', 'main', 'has_exports',
    'dependency_count', 'deprecated', 'integrity',
]
STABLE = re.compile(r'^\d+\.\d+\.\d+(?:\+[0-9A-Za-z.-]+)?$')


def parse_date(value):
    return datetime.fromisoformat(value.replace('Z', '+00:00')).astimezone(timezone.utc)


def fetch_metadata(package):
    url = 'https://registry.npmjs.org/' + quote(package, safe='')
    request = Request(url, headers={
        'Accept': 'application/json',
        'User-Agent': 'CyberWardens-NodeMedic-FINER-dataset/1.0',
    })
    for attempt in range(3):
        try:
            with urlopen(request, timeout=30) as response:
                return json.load(response)
        except HTTPError as error:
            if error.code not in (429, 500, 502, 503, 504) or attempt == 2:
                raise
        except (URLError, TimeoutError):
            if attempt == 2:
                raise
        time.sleep(2 ** attempt)


def collect_rows(package, metadata, cutoff, include_prerelease=False):
    release_times = metadata.get('time', {})
    created = release_times.get('created', '')
    cohort = ('new_package' if parse_date(created) >= cutoff else 'updated_package') if created else 'unknown'
    rows = []
    for version, info in metadata.get('versions', {}).items():
        published = release_times.get(version)
        if not published or parse_date(published) < cutoff:
            continue
        if not include_prerelease and not STABLE.fullmatch(version):
            continue
        engines = info.get('engines') or {}
        rows.append({
            'package': package,
            'version': version,
            'published': published,
            'package_created': created,
            'cohort': cohort,
            'node_engine': engines.get('node', 'unspecified'),
            'npm_engine': engines.get('npm', 'unspecified'),
            'module_type': info.get('type', 'unspecified'),
            'main': info.get('main', ''),
            'has_exports': 'exports' in info,
            'dependency_count': len(info.get('dependencies') or {}),
            'deprecated': info.get('deprecated', ''),
            'integrity': (info.get('dist') or {}).get('integrity', ''),
        })
    return sorted(rows, key=lambda row: (parse_date(row['published']), row['version']), reverse=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, default=BASE / 'package-list.txt')
    parser.add_argument('--output', type=Path, default=BASE / 'newer-dataset.csv')
    parser.add_argument('--cutoff', default='2023-11-01', help='Inclusive UTC date (YYYY-MM-DD)')
    parser.add_argument('--max-versions', type=int, default=0, help='Newest N eligible releases per package; 0 means all')
    parser.add_argument('--include-prerelease', action='store_true')
    args = parser.parse_args()
    if args.max_versions < 0:
        parser.error('--max-versions must be nonnegative')
    try:
        cutoff = datetime.strptime(args.cutoff, '%Y-%m-%d').replace(tzinfo=timezone.utc)
        packages = list(dict.fromkeys(
            line.strip() for line in args.input.read_text(encoding='utf-8-sig').splitlines()
            if line.strip() and not line.strip().startswith('#')
        ))
    except (OSError, ValueError) as error:
        parser.error(str(error))
    if not packages:
        parser.error('Input contains no package names.')

    rows, statuses = [], []
    for index, package in enumerate(packages, 1):
        print(f'[{index}/{len(packages)}] {package}', flush=True)
        try:
            eligible = collect_rows(package, fetch_metadata(package), cutoff, args.include_prerelease)
            selected = eligible[:args.max_versions] if args.max_versions else eligible
            rows.extend(selected)
            statuses.append({'package': package, 'status': 'ok' if selected else 'no_eligible_versions',
                             'eligible_versions': len(eligible), 'selected_versions': len(selected), 'error': ''})
            print(f'  {len(selected)} selected / {len(eligible)} eligible')
        except (OSError, ValueError, TypeError, KeyError) as error:
            statuses.append({'package': package, 'status': 'metadata_error', 'eligible_versions': '',
                             'selected_versions': '', 'error': str(error)})
            print(f'  ERROR: {error}', file=sys.stderr)
        time.sleep(0.25)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('w', encoding='utf-8', newline='') as file:
        writer = csv.DictWriter(file, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    status_path = args.output.with_name(args.output.stem + '-status.csv')
    with status_path.open('w', encoding='utf-8', newline='') as file:
        writer = csv.DictWriter(file, fieldnames=['package', 'status', 'eligible_versions', 'selected_versions', 'error'])
        writer.writeheader()
        writer.writerows(statuses)
    print(f'\nSaved {len(rows)} versions from {len(set(r["package"] for r in rows))} packages to {args.output}')
    print(f'Package selection and error log: {status_path}')
    print('Archive the manifest, input list, cutoff and collection date before running experiments.')
    return 1 if any(s['status'] == 'metadata_error' for s in statuses) else 0


if __name__ == '__main__':
    sys.exit(main())
