"""Read-only check of an extracted private Windows network handoff.

Delivered as verify-handoff.py; run py -3.11 -IB verify-handoff.py from any
directory. An optional folder argument selects another extracted handoff.
Compare the outer ZIP hash with the sender through another route first. These
checks establish agreement with supplied inventories, not publisher identity,
APK signatures, safe execution, installation or radio qualification.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat


MAX_FILE = 64 * 1024 * 1024
MAX_TOTAL = 128 * 1024 * 1024
MAX_METADATA = 65536
WHEELS = (
    'rns-1.6.2-py3-none-any.whl', 'lxmf-0.9.4-py3-none-any.whl',
    'pyserial-3.5-py2.py3-none-any.whl',
    'cryptography-46.0.4-cp311-abi3-win_amd64.whl',
    'cffi-2.0.0-cp311-cp311-win_amd64.whl', 'pycparser-3.0-py3-none-any.whl',
)
DIGEST = r'[0-9a-f]{64}'
COMMIT = r'(?:[0-9a-f]{40}|[0-9a-f]{64})'
APKS = {
    (77, 'org.seaforged.rnode.messenger.mailboxlab'): 'Mailbox-77-Lab.apk',
    (78, 'org.seaforged.rnode.messenger'): 'RNode-Messenger-0.1.0-alpha78.apk',
}


class Refused(ValueError):
    pass


def need(condition, message):
    if not condition:
        raise Refused(message)


def unique(pairs):
    result = {}
    for name, value in pairs:
        need(name not in result, 'Duplicate metadata key.')
        result[name] = value
    return result


def ordinary(path, directory=False):
    observed = path.stat(follow_symlinks=False)
    need(not getattr(observed, 'st_file_attributes', 0) & 0x400,
         'Links and reparse points are not handoff files.')
    need((stat.S_ISDIR if directory else stat.S_ISREG)(observed.st_mode),
         'Expected an ordinary handoff directory or file.')
    return observed


def identity(observed):
    return observed.st_dev, observed.st_ino, observed.st_size, observed.st_mtime_ns


def contents(path, limit):
    before = ordinary(path)
    need(0 < before.st_size <= limit, 'Metadata size outside bounds.')
    with path.open('rb') as stream:
        need(identity(os.fstat(stream.fileno())) == identity(before), 'File changed during check.')
        body = stream.read(limit + 1)
        need(identity(os.fstat(stream.fileno())) == identity(before), 'File changed during check.')
    need(len(body) == before.st_size, 'Metadata size changed during check.')
    return body


def document(path):
    return json.loads(contents(path, MAX_METADATA), object_pairs_hook=unique)


def file_digest(path, size):
    before = ordinary(path)
    need(before.st_size == size, 'File size differs from supplied inventory: ' + path.name)
    digest, count = hashlib.sha256(), 0
    with path.open('rb') as stream:
        need(identity(os.fstat(stream.fileno())) == identity(before), 'File changed during check.')
        while block := stream.read(1024 * 1024):
            count += len(block)
            need(count <= size, 'File grew during check.')
            digest.update(block)
        need(identity(os.fstat(stream.fileno())) == identity(before), 'File changed during check.')
    need(count == size, 'File size changed during check.')
    return digest.hexdigest()


def layout(root, expected):
    directories = {name.split('/')[0] for name in expected if '/' in name}
    found = set()
    with os.scandir(root) as entries:
        for entry in entries:
            if entry.name in directories:
                ordinary(Path(entry.path), directory=True)
                with os.scandir(entry.path) as children:
                    for child in children:
                        name = entry.name + '/' + child.name
                        need(name in expected and name not in found, 'Unexpected handoff file or directory.')
                        ordinary(Path(child.path))
                        found.add(name)
            else:
                need(entry.name in expected and entry.name not in found, 'Unexpected handoff file or directory.')
                ordinary(Path(entry.path))
                found.add(entry.name)
    need(found == expected, 'Missing handoff file.')


def verify(folder):
    root = Path(folder).absolute()
    ordinary(root, directory=True)
    metadata = document(root / 'BUILD.json')
    need(type(metadata) is dict, 'Expected handoff metadata.')
    need(set(metadata) == {'format_version', 'kind', 'source_commit', 'recipe_sha256',
         'operator_card_source', 'android', 'installation_or_hardware_test_performed', 'input_files'},
         'Unknown or incomplete handoff metadata.')
    need(type(metadata['format_version']) is int and metadata['format_version'] == 1
         and metadata['kind'] == 'private_windows_network_handoff', 'Unsupported handoff format.')
    commit = metadata['source_commit']
    need(type(commit) is str and re.fullmatch(COMMIT, commit), 'Invalid kit source revision.')
    need(type(metadata['recipe_sha256']) is str and re.fullmatch(DIGEST, metadata['recipe_sha256'])
         and type(metadata['operator_card_source']) is str
         and 0 < len(metadata['operator_card_source']) <= 256
         and metadata['installation_or_hardware_test_performed'] is False, 'Invalid handoff metadata.')
    kits = ('rnode-transport-network-dev-' + commit[:12] + '.zip',
            'RNode-Studio-development-' + commit[:12] + '-private.zip')
    payload = {'START-HERE.md', 'CONTENTS.txt', 'verify-handoff.py'}
    payload.update('kits/' + name + suffix for name in kits for suffix in ('', '.sha256'))
    payload.update('wheels/' + name for name in WHEELS)
    android = metadata['android']
    need(android is None or type(android) is dict, 'Invalid optional Android metadata.')
    if android is not None:
        need(set(android) == {'version', 'package', 'mode', 'sha256', 'cert', 'commit',
             'prior_receipt_sha256', 'signature_check'}, 'Unknown or incomplete Android metadata.')
        need(type(android['version']) is int and type(android['package']) is str
             and (android['version'], android['package']) in APKS and android['mode'] == 'private',
             'Unsupported Android package, version or mode.')
        need(all(type(android[key]) is str and re.fullmatch(DIGEST, android[key])
                 for key in ('sha256', 'cert', 'prior_receipt_sha256'))
             and type(android['commit']) is str and re.fullmatch(COMMIT, android['commit'])
             and android['signature_check'] ==
             'Not performed by assembler; metadata comes from the supplied prior verified receipt',
             'Invalid prior APK receipt metadata.')
        apk_name = APKS[android['version'], android['package']]
        payload.update('android/' + name for name in
                       (apk_name, apk_name + '.sha256', 'VERIFIED-APK.json'))
    inventory = metadata['input_files']
    need(type(inventory) is dict and set(inventory) == payload, 'Unexpected or missing payload inventory.')
    total = 0
    for row in inventory.values():
        need(type(row) is dict and set(row) == {'sha256', 'size_bytes'}, 'Invalid inventory row.')
        need(type(row['sha256']) is str and re.fullmatch(DIGEST, row['sha256']), 'Invalid inventory digest.')
        need(type(row['size_bytes']) is int and 0 < row['size_bytes'] <= MAX_FILE, 'Invalid inventory size.')
        total += row['size_bytes']
    need(total + ordinary(root / 'BUILD.json').st_size
         + ordinary(root / 'SHA256SUMS.txt').st_size <= MAX_TOTAL, 'Handoff exceeds total size bound.')
    listed = {}
    for line in contents(root / 'SHA256SUMS.txt', MAX_METADATA).decode('ascii').splitlines():
        row = re.fullmatch('(' + DIGEST + r')  ([A-Za-z0-9][A-Za-z0-9._/-]*)', line)
        need(row is not None, 'Malformed checksum list.')
        digest, name = row.groups()
        need(name in payload | {'BUILD.json'} and name not in listed, 'Unexpected or duplicate checksum entry.')
        listed[name] = digest
    need(set(listed) == payload | {'BUILD.json'}, 'Incomplete checksum list.')
    need(all(listed[name] == row['sha256'] for name, row in inventory.items()),
         'The two supplied inventories disagree.')
    layout(root, payload | {'BUILD.json', 'SHA256SUMS.txt'})
    for name, digest in listed.items():
        size = inventory[name]['size_bytes'] if name in inventory else ordinary(root / name).st_size
        need(size <= (MAX_FILE if name in inventory else MAX_METADATA), 'File size outside bounds.')
        need(file_digest(root / name, size) == digest, 'Checksum differs: ' + name)
    for name in kits:
        sidecar = contents(root / 'kits' / (name + '.sha256'), 512).decode('ascii').split()
        need(sidecar == [listed['kits/' + name], name], 'Kit receipt does not match its ZIP.')
    if android is not None:
        need(document(root / 'android/VERIFIED-APK.json') == android, 'Android metadata disagrees.')
        sidecar = contents(root / 'android' / (apk_name + '.sha256'), 512).decode('ascii').split()
        need(sidecar == [listed['android/' + apk_name], apk_name] and android['sha256'] == sidecar[0],
             'APK receipt does not match its file.')
    return {'source_commit': commit, 'files_checked': len(listed), 'integrity_only': True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', nargs='?', default=Path(__file__).absolute().parent)
    args = parser.parse_args()
    try:
        checked = verify(args.folder)
    except Refused as error:
        parser.exit(2, 'Refused: ' + str(error) + '\n')
    except (OSError, UnicodeError, ValueError, RecursionError):
        parser.exit(2, 'Refused: unreadable or malformed handoff. Keep the folder unchanged and check access.\n')
    print('Handoff payload integrity passed; ' + str(checked['files_checked']) + ' files checked.')
    print('Kit revision in supplied metadata: ' + checked['source_commit'])
    print('Compare the outer ZIP hash with the sender separately. No publisher, signing, installation or radio qualification.')


if __name__ == '__main__':
    main()
