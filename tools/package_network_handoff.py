"""Assemble a private Windows tester handoff from already-built local artifacts.

    py -3.11 -IB tools/package_network_handoff.py OUTPUT NETWORK_ZIP STUDIO_ZIP WHEELS
        [--apk APK --apk-receipt VERIFIED_JSON] [--card HANDOFF_MD]

No downloads, installation, signing, device access or execution of archive contents.
The two input ZIPs and their sidecars are retained byte for byte. An APK receipt
is prior evidence, not a signature verification performed by this assembler.
"""
import argparse
from email.parser import BytesParser
import hashlib
import importlib.util
from io import BytesIO
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import sys
from zipfile import BadZipFile, ZipFile, ZipInfo, ZIP_STORED


ROOT = Path(__file__).resolve().parents[1]
COMMIT = r"(?:[0-9a-f]{40}|[0-9a-f]{64})"
MAX_FILE = 64 * 1024 * 1024
MAX_KIT = 32 * 1024 * 1024
MAX_TOTAL = 128 * 1024 * 1024
APKS = {
    (77, 'org.seaforged.rnode.messenger.mailboxlab'): 'Mailbox-77-Lab.apk',
    (78, 'org.seaforged.rnode.messenger'): 'RNode-Messenger-0.1.0-alpha78.apk',
}
PACKAGES = {
    'rns': ('1.6.2', 'rns-1.6.2-py3-none-any.whl', 'py3-none-any'),
    'lxmf': ('0.9.4', 'lxmf-0.9.4-py3-none-any.whl', 'py3-none-any'),
    'pyserial': ('3.5', 'pyserial-3.5-py2.py3-none-any.whl', 'py3-none-any'),
    'cryptography': ('46.0.4', 'cryptography-46.0.4-cp311-abi3-win_amd64.whl', 'cp311-abi3-win_amd64'),
    'cffi': ('2.0.0', 'cffi-2.0.0-cp311-cp311-win_amd64.whl', 'cp311-cp311-win_amd64'),
    'pycparser': ('3.0', 'pycparser-3.0-py3-none-any.whl', 'py3-none-any'),
}


class Refused(ValueError):
    pass


def need(ok, message):
    if not ok:
        raise Refused(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read(path, limit=MAX_FILE):
    path = Path(path).absolute()
    need(path.is_file() and not path.is_symlink() and path.resolve() == path,
         'Expected an ordinary local file without links: '+str(path))
    need(0 < path.stat().st_size <= limit, 'Input size outside bounds: '+path.name)
    with path.open('rb') as stream:
        data = stream.read(limit+1)
    need(0 < len(data) <= limit, 'Input size changed or outside bounds: '+path.name)
    return data


def recipe(name, path):
    """Load only the repository's trusted stdlib packaging recipe, never a ZIP module."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def safe_member(name):
    parts = PurePosixPath(name).parts
    return (bool(parts) and not name.startswith('/') and '\\' not in name and ':' not in name
            and all(p not in ('', '.', '..') for p in name.split('/'))
            and not any(ord(c) < 32 for c in name))


def kit(path, kind):
    """Validate the two receipt layers, exact current-recipe membership and source revision."""
    path = Path(path).absolute()
    raw = read(path, MAX_KIT)
    receipt = read(Path(str(path)+'.sha256'), 512)
    need(receipt.decode('ascii').split() == [sha(raw), path.name], 'ZIP receipt mismatch: '+path.name)
    with ZipFile(BytesIO(raw)) as archive:
        infos = archive.infolist()
        names = [info.filename for info in infos]
        need(0 < len(infos) <= 256 and len(names) == len(set(names)), 'Duplicate or excessive ZIP members')
        need(sum(info.file_size for info in infos) <= MAX_KIT, 'Expanded kit is too large')
        need(all(safe_member(info.filename) and not info.is_dir() and not info.flag_bits & 1
                 and stat.S_IFMT(info.external_attr >> 16) in (0, stat.S_IFREG)
                 for info in infos), 'Unsafe, encrypted or non-file ZIP member')
        roots = {name.split('/', 1)[0] for name in names}
        need(len(roots) == 1 and all('/' in name for name in names), 'Expected one kit root')
        bundle = next(iter(roots))
        files = {info.filename[len(bundle)+1:]: archive.read(info) for info in infos}
        modes = {info.filename[len(bundle)+1:]: (info.external_attr >> 16) & 0o777 for info in infos}
    if kind == 'network':
        tool = recipe('_handoff_network_recipe', ROOT/'transport-relay/kit.py')
        need(set(files) == set(tool.FILES) | {'MANIFEST.txt'}, 'Network kit membership differs from recipe')
        manifest = files['MANIFEST.txt'].decode('utf8')
        commits = re.findall(r'^Source commit: ('+COMMIT+r')$', manifest, re.M)
        need(len(commits) == 1, 'Network source revision missing or ambiguous')
        commit = commits[0]
        need(bundle == 'rnode-transport-network-dev-'+commit[:12], 'Network kit name/revision mismatch')
        sections = manifest.split('SHA-256, size in bytes, mode and path of each file:\n')
        need(len(sections) == 2, 'Network manifest table missing or ambiguous')
        listed = {}
        for line in sections[1].splitlines():
            row = re.fullmatch(r'([0-9a-f]{64})  +([0-9]+)  (0644|0755)  (.+)', line)
            need(row is not None, 'Malformed network manifest row')
            digest, size, mode, name = row.groups()
            need(name in files and name not in listed and name != 'MANIFEST.txt', 'Unexpected manifest member')
            need(sha(files[name]) == digest and len(files[name]) == int(size), 'Network member checksum mismatch')
            need(modes[name] == int(mode, 8), 'Network member mode differs from manifest')
            listed[name] = mode
        need(set(listed) == set(files)-{'MANIFEST.txt'}, 'Incomplete network manifest')
        lock = files['transport-relay/requirements-windows.txt']
        need(lock == read(ROOT/'transport-relay/requirements-windows.txt', 16384),
             'Windows dependency lock differs from this recipe')
    else:
        tool = recipe('_handoff_studio_recipe', ROOT/'tools/package_studio.py')
        expected = set(tool.DEV_FILES) | set(tool.DEV_SHARED) | {'LICENSE', 'REVISION.txt',
                                                                  'PROVENANCE.txt', 'SHA256SUMS.txt'}
        need(set(files) == expected, 'Studio snapshot membership differs from recipe')
        commit = files['REVISION.txt'].decode('ascii').strip()
        need(re.fullmatch(COMMIT, commit), 'Studio source revision missing')
        need(bundle == 'RNode-Studio-development-'+commit[:12]+'-private', 'Studio name/revision mismatch')
        sources = re.findall(r'^Source commit: ('+COMMIT+r')$', files['PROVENANCE.txt'].decode('utf8'), re.M)
        need(sources == [commit], 'Studio provenance/revision disagreement')
        listed = {}
        for line in files['SHA256SUMS.txt'].decode('ascii').splitlines():
            row = re.fullmatch(r'([0-9a-f]{64})  (.+)', line)
            need(row is not None, 'Malformed Studio checksum row')
            digest, name = row.groups()
            need(name in files and name not in listed and name != 'SHA256SUMS.txt', 'Unexpected Studio checksum member')
            need(sha(files[name]) == digest, 'Studio member checksum mismatch')
            listed[name] = digest
        need(set(listed) == set(files)-{'SHA256SUMS.txt'}, 'Incomplete Studio checksum list')
    need(path.name == bundle+'.zip', 'Input filename differs from embedded bundle')
    return dict(commit=commit, filename=path.name, raw=raw, receipt=receipt, files=files)


def wheels(lock, folder):
    pins = {}
    for line in lock.decode('ascii').splitlines():
        if not line or line.startswith('#'):
            continue
        match = re.fullmatch(r'([a-z]+)==([0-9.]+) --hash=sha256:([0-9a-f]{64})', line)
        need(match is not None, 'Malformed Windows lock')
        name, version, digest = match.groups()
        need(name in PACKAGES and name not in pins and version == PACKAGES[name][0], 'Unexpected Windows package pin')
        pins[name] = digest
    need(set(pins) == set(PACKAGES), 'Incomplete Windows lock')
    result = {}
    for name, (version, filename, tag) in PACKAGES.items():
        data = read(Path(folder)/filename, 16*1024*1024)
        need(sha(data) == pins[name], 'Wheel hash mismatch: '+filename)
        with ZipFile(BytesIO(data)) as archive:
            prefix = name+'-'+version+'.dist-info/'
            # Distribution names are normalized in wheel metadata paths.
            metadata = archive.read(prefix+'METADATA')
            wheel = archive.read(prefix+'WHEEL')
            need(len(metadata) <= 1024*1024 and len(wheel) <= 16384, 'Wheel metadata outside bounds')
            info = BytesParser().parsebytes(metadata)
            normalized = re.sub(r'[-_.]+', '_', info.get('Name', '')).lower()
            need(normalized == name and info.get('Version') == version, 'Wheel distribution/version mismatch')
            need(tag in BytesParser().parsebytes(wheel).get_all('Tag', []), 'Wheel target tag mismatch')
        result['wheels/'+filename] = data
    return result


def apk_files(apk, receipt):
    need((apk is None) == (receipt is None), 'Supply both APK and prior verified JSON receipt, or neither')
    if apk is None:
        return {}, None
    raw, note_raw = read(apk), read(receipt, 16384)
    note = json.loads(note_raw)
    need(type(note) is dict and type(note.get('version')) is int and type(note.get('package')) is str
         and (note['version'], note['package']) in APKS and note.get('mode') == 'private'
         and note.get('source_verified') is True and note.get('receiver_only') is False,
         'Expected prior verified Private Lab 77 or normal-package Messenger 78 receipt')
    need(note.get('sha256') == sha(raw), 'APK does not match prior receipt')
    need(isinstance(note.get('cert'), str) and re.fullmatch('[0-9a-f]{64}', note['cert'])
         and isinstance(note.get('commit'), str) and re.fullmatch(COMMIT, note['commit']),
         'Prior APK source/signer metadata missing')
    name = APKS[note['version'], note['package']]
    public = {key: note[key] for key in ('version', 'package', 'mode', 'sha256', 'cert', 'commit')}
    public.update(prior_receipt_sha256=sha(note_raw),
                  signature_check='Not performed by assembler; metadata comes from the supplied prior verified receipt')
    return {'android/'+name: raw,
            'android/'+name+'.sha256': (sha(raw)+'  '+name+'\n').encode('ascii'),
            'android/VERIFIED-APK.json': encoded(public)}, public


def encoded(value):
    return (json.dumps(value, sort_keys=True, indent=2, ensure_ascii=True)+'\n').encode('utf8')


def sums(files):
    return ''.join(sha(data)+'  '+name+'\n' for name, data in sorted(files.items())).encode('utf8')


def build(output, network, studio, wheel_folder, *, apk=None, apk_receipt=None, card=None):
    network, studio = kit(network, 'network'), kit(studio, 'studio')
    need(network['commit'] == studio['commit'], 'The two kits have different source revisions')
    guide = 'docs/network-kit-quickstart.md'
    need(network['files'][guide] == studio['files'][guide], 'The two kits contain different shared guides')
    files = {}
    for product in (network, studio):
        files['kits/'+product['filename']] = product['raw']
        files['kits/'+product['filename']+'.sha256'] = product['receipt']
    files.update(wheels(network['files']['transport-relay/requirements-windows.txt'], wheel_folder))
    android, apk_note = apk_files(apk, apk_receipt)
    files.update(android)
    card_name = 'docs/network-kit-handoff.md'
    if card is not None:
        start = read(card, 65536)
        card_source = 'explicit supplied card; its hash is recorded, not inferred from a source revision'
    elif card_name in network['files'] and card_name in studio['files']:
        start = network['files'][card_name]
        need(start == studio['files'][card_name], 'The two kits contain different handoff cards')
        card_source = 'shared handoff card embedded in both input kits'
    else:
        start = network['files'][guide]
        card_source = 'existing portable quickstart; new short card not yet integrated'
    start.decode('utf8')
    files['START-HERE.md'] = start
    files['verify-handoff.py'] = read(ROOT/'tools/verify_network_handoff.py', 65536)
    if apk_note:
        apk_name = APKS[apk_note['version'], apk_note['package']]
        description = ('the unchanged Private 77 Lab. Preserve existing app data and pairing.'
                       if apk_note['version'] == 77 else
                       'RNode Messenger 78 (normal package, full-feature private mode).')
        app_line = 'android/' + apk_name + ' is ' + description + '\n'
    else:
        app_line = 'Android APK NOT INCLUDED. A separately verified compatible Android installation is required.\n'
    files['CONTENTS.txt'] = (
        'Private Windows network tester handoff. Not published or signed.\n'
        'Compare the outer ZIP hash with the sender through another route first.\n'
        'Before extracting the inner kits or installing, keep this folder unchanged and run:\n'
        '    py -3.11 -IB verify-handoff.py\n'
        'Any refusal means stop and request a fresh handoff; nothing is installed or repaired.\n'
        'Read START-HERE.md. Extract the two ZIPs in kits/ separately into fresh folders.\n'
        'Their original .sha256 receipts are beside them. The six offline wheels are in wheels/.\n'
        'Python 3.11 x64 and desktop Chrome must already be installed.\n'+app_line+
        'No profile, identity, credential, firmware, backup or signing key is included.\n'
        'A checksum is integrity evidence, not independent publisher authentication.\n'
        'This assembly is not an install, radio, unaided-operator, Linux or third-radio test.\n'
    ).encode('utf8')
    inventory = {name: dict(sha256=sha(data), size_bytes=len(data)) for name, data in sorted(files.items())}
    files['BUILD.json'] = encoded(dict(format_version=1, kind='private_windows_network_handoff',
        source_commit=network['commit'], recipe_sha256=sha(Path(__file__).read_bytes()),
        operator_card_source=card_source, android=apk_note,
        installation_or_hardware_test_performed=False, input_files=inventory))
    content = sha(sums(files))
    bundle = 'rnode-network-handoff-'+network['commit'][:12]+'-'+content[:12]
    files['SHA256SUMS.txt'] = sums(files)
    need(sum(map(len, files.values())) <= MAX_TOTAL, 'Combined handoff exceeds size bound')
    output = Path(output).absolute()
    target = output/(bundle+'.zip')
    sidecar = Path(str(target)+'.sha256')
    need(not os.path.lexists(target) and not os.path.lexists(sidecar), 'Handoff ZIP or receipt already exists')
    data = BytesIO()
    with ZipFile(data, 'w', ZIP_STORED) as archive:
        for name, body in sorted(files.items()):
            info = ZipInfo(bundle+'/'+name, (1980, 1, 1, 0, 0, 0))
            info.compress_type, info.create_system, info.external_attr = ZIP_STORED, 3, 0o100644 << 16
            archive.writestr(info, body)
    output.mkdir(parents=True, exist_ok=True)
    # Exclusive creates never replace a caller's old archive or receipt.
    # On failure report partial output honestly; never recursively delete it.
    try:
        with target.open('xb') as stream:
            stream.write(data.getvalue())
        with sidecar.open('xb') as stream:
            stream.write((sha(data.getvalue())+'  '+target.name+'\n').encode('ascii'))
    except OSError as exc:
        raise Refused('Handoff write failed; partial output may remain at '+str(target)) from exc
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output')
    parser.add_argument('network_zip')
    parser.add_argument('studio_zip')
    parser.add_argument('wheels')
    parser.add_argument('--apk')
    parser.add_argument('--apk-receipt')
    parser.add_argument('--card')
    args = parser.parse_args()
    try:
        target = build(args.output, args.network_zip, args.studio_zip, args.wheels,
                       apk=args.apk, apk_receipt=args.apk_receipt, card=args.card)
        print(read(str(target)+'.sha256', 512).decode('ascii'), end='')
    except (Refused, OSError, UnicodeError, BadZipFile, KeyError, json.JSONDecodeError) as exc:
        parser.exit(2, 'Refused: '+str(exc)+'\n')


if __name__ == '__main__':
    main()
