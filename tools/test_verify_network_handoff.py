"""File-only refusal and standalone checks; fixture ZIP/wheel bytes are not installs."""
import hashlib
import importlib.util
import json
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest


spec = importlib.util.spec_from_file_location('verify_handoff', Path(__file__).with_name('verify_network_handoff.py'))
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)


def sha(body):
    return hashlib.sha256(body).hexdigest()


def encoded(value):
    return (json.dumps(value, indent=2) + '\n').encode()


class VerifyHandoff(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)

    def fixture(self, name, android=None):
        root = self.home / name
        root.mkdir()
        commit = '1' * 40
        payload = {'START-HERE.md': b'Fixture instructions.\n', 'CONTENTS.txt': b'Fixture content list.\n',
                   'verify-handoff.py': Path(checker.__file__).read_bytes()}
        for kit in ('rnode-transport-network-dev-' + commit[:12] + '.zip',
                    'RNode-Studio-development-' + commit[:12] + '-private.zip'):
            body = b'Fixture payload, deliberately not an installable ZIP.\n'
            payload['kits/' + kit] = body
            payload['kits/' + kit + '.sha256'] = (sha(body) + '  ' + kit + '\n').encode()
        payload.update({'wheels/' + name: b'Fixture wheel bytes.\n' for name in checker.WHEELS})
        note = None
        if android is not None:
            apk = b'Fixture APK bytes, not signed or installable.\n'
            package, apk_name = (
                ('org.seaforged.rnode.messenger.mailboxlab', 'Mailbox-77-Lab.apk') if android == 77 else
                ('org.seaforged.rnode.messenger', 'RNode-Messenger-0.1.0-alpha78.apk'))
            note = dict(version=android, package=package, mode='private', sha256=sha(apk),
                        cert='3'*64, commit='4'*40, prior_receipt_sha256='5'*64,
                        signature_check='Not performed by assembler; metadata comes from the supplied prior verified receipt')
            payload['android/'+apk_name] = apk
            payload['android/'+apk_name+'.sha256'] = (sha(apk) + '  '+apk_name+'\n').encode()
            payload['android/VERIFIED-APK.json'] = encoded(note)
        for name, body in payload.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)
        metadata = dict(format_version=1, kind='private_windows_network_handoff', source_commit=commit,
                        recipe_sha256='2' * 64, operator_card_source='fixture', android=note,
                        installation_or_hardware_test_performed=False, input_files={})
        self.reindex(root, metadata)
        return root

    def reindex(self, root, metadata=None):
        metadata = metadata or json.loads((root / 'BUILD.json').read_bytes())
        payload = {path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob('*')
                   if path.is_file() and path.name not in ('BUILD.json', 'SHA256SUMS.txt')}
        metadata['input_files'] = {name: {'sha256': sha(body), 'size_bytes': len(body)}
                                  for name, body in payload.items()}
        (root / 'BUILD.json').write_bytes(encoded(metadata))
        payload['BUILD.json'] = (root / 'BUILD.json').read_bytes()
        (root / 'SHA256SUMS.txt').write_bytes(b''.join(
            (sha(body) + '  ' + name + '\n').encode() for name, body in sorted(payload.items())))

    def test_valid_optional_apk_and_standalone_script_are_read_only(self):
        for android in (None, 77, 78):
            with self.subTest(android=android):
                root = self.fixture('folder with spaces ' + str(android), android)
                before = {path.relative_to(root): path.read_bytes() for path in root.rglob('*') if path.is_file()}
                checked = checker.verify(root)
                self.assertTrue(checked['integrity_only'])
                self.assertEqual(checked['files_checked'], 17 if android is not None else 14)
                result = subprocess.run([sys.executable, '-IB', str(root / 'verify-handoff.py')],
                                        cwd=self.home, capture_output=True, text=True, timeout=15)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('Handoff payload integrity passed', result.stdout)
                self.assertIn('No publisher, signing, installation or radio qualification', result.stdout)
                self.assertEqual(before, {path.relative_to(root): path.read_bytes()
                                         for path in root.rglob('*') if path.is_file()})

    def test_missing_altered_and_extra_files_or_empty_directories_refuse(self):
        for case in ('missing', 'altered', 'extra', 'empty-directory'):
            with self.subTest(case=case):
                root = self.fixture(case)
                target = root / 'wheels' / checker.WHEELS[0]
                if case == 'missing':
                    target.unlink()
                elif case == 'altered':
                    original = target.read_bytes()
                    target.write_bytes(b'X' + original[1:])
                elif case == 'extra':
                    (root / 'private-profile.txt').write_bytes(b'Fixture, not an identity.')
                else:
                    (root / 'extra-directory').mkdir()
                with self.assertRaises(checker.Refused):
                    checker.verify(root)

    def test_duplicate_metadata_or_checksum_and_unsafe_member_refuse(self):
        for case in ('json', 'checksum', 'traversal', 'omitted-helper'):
            with self.subTest(case=case):
                root = self.fixture(case)
                if case == 'json':
                    path = root / 'BUILD.json'
                    path.write_bytes(path.read_bytes().replace(b'{', b'{"format_version": 1,', 1))
                else:
                    path = root / 'SHA256SUMS.txt'
                    body = path.read_bytes()
                    if case == 'checksum':
                        body += body.splitlines(keepends=True)[0]
                    elif case == 'traversal':
                        body = body.replace(b'  verify-handoff.py', b'  ../verify-handoff.py')
                    else:
                        body = b''.join(line for line in body.splitlines(keepends=True)
                                        if not line.endswith(b'  verify-handoff.py\n'))
                    path.write_bytes(body)
                with self.assertRaises(checker.Refused):
                    checker.verify(root)

    def test_self_consistent_wrong_sidecar_still_refuses(self):
        for android in (None, 77, 78):
            with self.subTest(android=android):
                root = self.fixture('wrong receipt ' + str(android), android)
                if android is not None:
                    path = next((root / 'android').glob('*.apk.sha256'))
                else:
                    path = next((root / 'kits').glob('rnode-*.sha256'))
                path.write_bytes(('0' * 64 + '  ' + path.name.removesuffix('.sha256') + '\n').encode())
                self.reindex(root)
                with self.assertRaisesRegex(checker.Refused, 'receipt does not match'):
                    checker.verify(root)

    def test_reindexed_wrong_android_identity_or_receipt_metadata_refuses(self):
        mutations = (
            dict(version=77), dict(package='org.seaforged.rnode.messenger.mailboxlab'),
            dict(version=79), dict(version=78.0), dict(package=[]), dict(mode='direct'),
            dict(cert='missing'), dict(commit='missing'), dict(prior_receipt_sha256='missing'),
            dict(signature_check='Signature verified by assembler'),
        )
        for index, mutation in enumerate(mutations):
            with self.subTest(mutation=mutation):
                root = self.fixture('wrong Android metadata '+str(index), 78)
                metadata = json.loads((root/'BUILD.json').read_bytes())
                metadata['android'].update(mutation)
                (root/'android/VERIFIED-APK.json').write_bytes(encoded(metadata['android']))
                self.reindex(root, metadata)  # Matching inventories cannot approve the wrong receipt fields.
                with self.assertRaises(checker.Refused):
                    checker.verify(root)

    def test_normal78_metadata_cannot_keep_the_lab77_filename(self):
        root = self.fixture('normal metadata old filename', 78)
        for suffix in ('', '.sha256'):
            (root/('android/RNode-Messenger-0.1.0-alpha78.apk'+suffix)).rename(
                root/('android/Mailbox-77-Lab.apk'+suffix))
        path = root/'android/Mailbox-77-Lab.apk.sha256'
        path.write_bytes(path.read_bytes().replace(b'RNode-Messenger-0.1.0-alpha78.apk', b'Mailbox-77-Lab.apk'))
        self.reindex(root)
        with self.assertRaisesRegex(checker.Refused, 'payload inventory'):
            checker.verify(root)

    def test_self_consistent_extra_payload_and_boolean_size_refuse(self):
        root = self.fixture('extra inventoried file')
        (root / 'profile.txt').write_bytes(b'Fixture profile placeholder.')
        self.reindex(root)
        with self.assertRaisesRegex(checker.Refused, 'payload inventory'):
            checker.verify(root)
        root = self.fixture('boolean size')
        metadata = json.loads((root / 'BUILD.json').read_bytes())
        metadata['input_files']['START-HERE.md']['size_bytes'] = True
        (root / 'BUILD.json').write_bytes(encoded(metadata))
        with self.assertRaisesRegex(checker.Refused, 'inventory size'):
            checker.verify(root)

    def test_windows_reparse_flag_and_nonregular_entry_refuse(self):
        for mode, flags in ((stat.S_IFREG, 0x400), (stat.S_IFLNK, 0), (stat.S_IFIFO, 0)):
            with self.subTest(mode=mode, flags=flags):
                fake = SimpleNamespace(stat=lambda **kwargs: SimpleNamespace(st_mode=mode, st_file_attributes=flags))
                with self.assertRaises(checker.Refused):
                    checker.ordinary(fake)


if __name__ == '__main__':
    unittest.main()
