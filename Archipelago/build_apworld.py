"""Build the deterministic C&C Reloaded APWorld on any desktop platform."""

from __future__ import annotations

import argparse
import ast
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


ARCHIPELAGO_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = ARCHIPELAGO_DIR.parent
MODULE_NAME = 'cnc_reloaded'
SOURCE_DIR = ARCHIPELAGO_DIR / 'APWorld' / MODULE_NAME
FIXED_TIMESTAMP = (2000, 1, 1, 0, 0, 0)


def archive_info(name: str) -> ZipInfo:
    info = ZipInfo(name, FIXED_TIMESTAMP)
    info.compress_type = ZIP_DEFLATED
    info.external_attr = 0o100644 << 16
    return info


def build(
    output_directory: Path,
    *,
    allow_incomplete_catalogue: bool = False,
) -> Path:
    sys.path.insert(0, str(PROJECT_ROOT))
    from Archipelago.audit import archipelago_foundation_report
    from Archipelago.bundle_generation import (
        checked_in_generation_missions,
        generation_files,
    )
    from Archipelago.catalogue_contract import catalogue_sources_available
    from Archipelago.generate_catalogue import main as generate_catalogue
    from randomizer.core.version import APP_VERSION, APWORLD_VERSION
    from randomizer.core.paths import BATTLE_INI
    from randomizer.missions.catalogue import parse_missions

    manifest_path = SOURCE_DIR / 'archipelago.json.in'
    catalogue_path = SOURCE_DIR / 'catalogue.json'
    if not manifest_path.is_file():
        raise FileNotFoundError(f'APWorld manifest not found: {manifest_path}')

    verify_live_sources = catalogue_sources_available()
    generate_catalogue()
    report = archipelago_foundation_report(
        verify_live_sources=verify_live_sources,
    )
    if not report['valid']:
        raise RuntimeError('C&C Reloaded APWorld source validation failed.')
    if not report['review_complete'] and not allow_incomplete_catalogue:
        raise RuntimeError(
            'APWorld catalogue is review-gated. Use '
            '--allow-incomplete-catalogue only for structural developer builds.'
        )

    catalogue = json.loads(catalogue_path.read_text(encoding='utf-8'))
    if catalogue.get('randomizer_version') != APP_VERSION:
        raise RuntimeError(
            'APWorld launcher compatibility does not match: '
            f'launcher={APP_VERSION}, '
            f'APWorld={catalogue.get("randomizer_version")}.'
        )
    if catalogue.get('world_version') != APWORLD_VERSION:
        raise RuntimeError(
            'APWorld release version does not match its single source of truth: '
            f'source={APWORLD_VERSION}, '
            f'catalogue={catalogue.get("world_version")}.'
        )
    bundled_files = generation_files(
        use_live_sources=verify_live_sources
    )
    missions = (
        parse_missions(BATTLE_INI)
        if verify_live_sources else checked_in_generation_missions()
    )
    missions_data = json.dumps(
        missions, sort_keys=True,
    ).encode('utf-8')

    output_directory = output_directory.resolve()
    output_directory.mkdir(parents=True, exist_ok=True)
    output_path = output_directory / f'{MODULE_NAME}.apworld'

    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    manifest.update({
        'world_version': '.'.join((APWORLD_VERSION.split('.') + ['0', '0'])[:3]),
        # Format 8 output only uses container features readable since format 7.
        'compatible_version': 7,
        'version': 8,
    })
    manifest_data = json.dumps(
        manifest,
        ensure_ascii=False,
        separators=(',', ':'),
    ).encode('utf-8')

    files = sorted(
        path for path in SOURCE_DIR.rglob('*')
        if path.is_file()
        and path != manifest_path
        and path.suffix != '.pyc'
        and '__pycache__' not in path.parts
    )
    with ZipFile(output_path, 'w') as archive:
        for source in files:
            relative = source.relative_to(SOURCE_DIR).as_posix()
            archive.writestr(
                archive_info(f'{MODULE_NAME}/{relative}'),
                source.read_bytes(),
            )
        for name, data in bundled_files:
            archive.writestr(archive_info(name), data)
        archive.writestr(
            archive_info(f'{MODULE_NAME}/generation_missions.json'),
            missions_data,
        )
        archive.writestr(
            archive_info(f'{MODULE_NAME}/archipelago.json'),
            manifest_data,
        )

    print(output_path)
    return output_path


def verify_checked_in(rebuilt: Path) -> None:
    checked_in = ARCHIPELAGO_DIR / f'{MODULE_NAME}.apworld'
    with ZipFile(checked_in) as current, ZipFile(rebuilt) as generated:
        current_names = current.namelist()
        generated_names = generated.namelist()
        names = set(current_names)
        if (len(names) != len(current_names) or len(names) != len(generated_names)
                or names != set(generated_names)):
            raise ValueError(f'{checked_in.name} has an outdated or duplicate member list.')
        for name in sorted(names):
            old = current.read(name)
            new = generated.read(name)
            # Windows checkouts can use CRLF in bundled text files.
            if Path(name).suffix in {'.json', '.md', '.py'}:
                old = old.replace(b'\r\n', b'\n')
                new = new.replace(b'\r\n', b'\n')
            if old == new:
                continue
            if "/_vendor/" in name and name.endswith(".py"):
                # Vendored code can use different formatting while still
                # matching the exact syntax tree produced by the build.
                if ast.dump(ast.parse(old)) == ast.dump(ast.parse(new)):
                    continue
            raise ValueError(f'{checked_in.name} is stale: {name}')
    print(f'{checked_in.name} matches the source build.')


def main() -> int:
    parser = argparse.ArgumentParser()
    output = parser.add_mutually_exclusive_group()
    output.add_argument(
        '--output-directory',
        type=Path,
        default=ARCHIPELAGO_DIR,
    )
    parser.add_argument('--allow-incomplete-catalogue', action='store_true')
    output.add_argument(
        '--verify-checked-in', action='store_true',
        help='Rebuild in a temporary directory and verify the tracked APWorld contents.',
    )
    arguments = parser.parse_args()
    if arguments.verify_checked_in:
        with TemporaryDirectory(prefix=f'{MODULE_NAME}-apworld-check-') as temporary:
            try:
                verify_checked_in(build(Path(temporary)))
            except (OSError, ValueError) as error:
                parser.error(f'{error}. Rebuild and commit Archipelago/{MODULE_NAME}.apworld.')
        return 0
    build(
        arguments.output_directory,
        allow_incomplete_catalogue=arguments.allow_incomplete_catalogue,
    )
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
