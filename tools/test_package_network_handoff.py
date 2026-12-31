"""Focused no-device checks. Real six-wheel/APK assembly is a separate integration result."""
from io import BytesIO
import importlib.util
import json
from pathlib import Path
import tempfile
import subprocess
import sys
import unittest
from unittest.mock import patch
from zipfile import ZipFile, ZipInfo

_spec = importlib.util.spec_from_file_location('package_network_handoff', Path(__file__).with_name('package_network_handoff.py'))
handoff = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(handoff)


class Handoff(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)/'paths with spaces'
        self.home.mkdir()

    def zipped(self, name, files, folder=None, modes=None):
        folder = folder or self.home
        folder.mkdir(parents=True, exist_ok=True)
        target = folder/(name+'.zip')
        with ZipFile(target, 'w') as archive:
            for path, body in files.items():
                info = ZipInfo(name+'/'+path, (1980, 1, 1, 0, 0, 0))
                info.create_system = 3
                info.external_attr = (0o100755 if path.endswith('.sh') else 0o100644) << 16
                if modes and path in modes:
                    info.external_attr = (0o100000 | modes[path]) << 16
                archive.writestr(info, body)
        Path(str(target)+'.sha256').write_bytes((handoff.sha(target.read_bytes())+'  '+target.name+'\n').encode())
        return target

    def network(self, commit='1'*40, extra=None):
        recipe = handoff.recipe('_test_network_recipe', handoff.ROOT/'transport-relay/kit.py')
        files = {name: (handoff.ROOT/name).read_bytes() for name in recipe.FILES}
        files.update(extra or {})
        name = 'rnode-transport-network-dev-'+commit[:12]
        rows = {name: (body, 0o755 if name.endswith('.sh') else 0o644) for name, body in files.items()}
        files['MANIFEST.txt'] = recipe.manifest(name, commit, rows).encode()
        return self.zipped(name, files), files

    def studio(self, commit='1'*40):
        recipe = handoff.recipe('_test_studio_recipe', handoff.ROOT/'tools/package_studio.py')
        files = {name: (handoff.ROOT/'studio'/name).read_bytes() for name in recipe.DEV_FILES}
        files.update({name: (handoff.ROOT/name).read_bytes() for name in recipe.DEV_SHARED})
        files['LICENSE'] = (handoff.ROOT/'LICENSE').read_bytes()
        files['REVISION.txt'] = (commit+'\n').encode()
        files['PROVENANCE.txt'] = ('Source commit: '+commit+'\n').encode()
        files['SHA256SUMS.txt'] = handoff.sums(files)
        return self.zipped('RNode-Studio-development-'+commit[:12]+'-private', files), files

    def wheel_set(self, wrong=None):
        lines = []
        for name, (version, filename, tag) in handoff.PACKAGES.items():
            data = BytesIO()
            with ZipFile(data, 'w') as archive:
                prefix = name+'-'+version+'.dist-info/'
                archive.writestr(prefix+'METADATA', 'Metadata-Version: 2.1\nName: '+name+'\nVersion: '+
                                 ('0.0' if wrong == name else version)+'\n')
                archive.writestr(prefix+'WHEEL', 'Wheel-Version: 1.0\nTag: '+tag+'\n')
            raw = data.getvalue()
            (self.home/filename).write_bytes(raw)
            lines.append(name+'=='+version+' --hash=sha256:'+handoff.sha(raw))
        return ('\n'.join(lines)+'\n').encode()

    def test_both_formats_require_full_revision_and_preserve_member_bytes(self):
        network, network_files = self.network()
        studio, studio_files = self.studio()
        with patch('subprocess.run', side_effect=AssertionError('no child allowed')):
            for path, kind, expected in ((network, 'network', network_files), (studio, 'studio', studio_files)):
                checked = handoff.kit(path, kind)
                self.assertEqual(checked['commit'], '1'*40)
                self.assertEqual(checked['files'], expected)
                self.assertEqual(checked['raw'], path.read_bytes())

    def test_an_outer_receipt_and_an_inner_checksum_are_separate_checks(self):
        path, files = self.studio()
        Path(str(path)+'.sha256').write_bytes(('0'*64+'  '+path.name+'\n').encode())
        with self.assertRaisesRegex(handoff.Refused, 'receipt mismatch'):
            handoff.kit(path, 'studio')
        files['index.html'] += b'changed\n'
        path = self.zipped(path.stem, files)  # New outer receipt, stale internal checksum.
        with self.assertRaisesRegex(handoff.Refused, 'member checksum mismatch'):
            handoff.kit(path, 'studio')

    def test_a_self_consistent_manifest_cannot_add_a_private_profile(self):
        path, _ = self.network(extra={'profile/identity': b'not an actual identity'})
        with self.assertRaisesRegex(handoff.Refused, 'membership differs'):
            handoff.kit(path, 'network')

    def test_mixed_kit_revisions_refuse_before_wheel_or_output_work(self):
        network, _ = self.network()
        studio, _ = self.studio('2'*40)
        output = self.home/'not made'
        with patch.object(handoff, 'wheels', side_effect=AssertionError('must not inspect wheels')):
            with self.assertRaisesRegex(handoff.Refused, 'different source revisions'):
                handoff.build(output, network, studio, self.home)
        self.assertFalse(output.exists())

    def test_network_permissions_must_match_the_embedded_manifest(self):
        path, files = self.network()
        path = self.zipped(path.stem, files, modes={'transport-relay/relay.sh': 0o644})
        with self.assertRaisesRegex(handoff.Refused, 'mode differs'):
            handoff.kit(path, 'network')

    def test_wheel_checks_use_actual_hash_and_metadata(self):
        lock = self.wheel_set()
        result = handoff.wheels(lock, self.home)
        self.assertEqual(set(result), {'wheels/'+row[1] for row in handoff.PACKAGES.values()})
        name = handoff.PACKAGES['rns'][1]
        (self.home/name).write_bytes(b'not that wheel')
        with self.assertRaisesRegex(handoff.Refused, 'Wheel hash mismatch'):
            handoff.wheels(lock, self.home)
        lock = self.wheel_set(wrong='rns')  # Matching digest, wrong distribution version.
        with self.assertRaisesRegex(handoff.Refused, 'distribution/version mismatch'):
            handoff.wheels(lock, self.home)

    def test_apk_receipt_is_sanitized_and_does_not_become_a_new_signature_check(self):
        apk, receipt = self.home/'fixture.apk', self.home/'verified.json'
        apk.write_bytes(b'synthetic receipt test, not an installable or signed APK')
        note = dict(version=77, mode='private', package='org.seaforged.rnode.messenger.mailboxlab',
                    source_verified=True, receiver_only=False, sha256=handoff.sha(apk.read_bytes()),
                    cert='3'*64, commit='4'*40, apk='private local path', stage_path='private staging path')
        receipt.write_bytes(handoff.encoded(note))
        files, public = handoff.apk_files(apk, receipt)
        self.assertEqual(files['android/Mailbox-77-Lab.apk'], apk.read_bytes())
        self.assertNotIn('stage_path', public)
        self.assertNotIn('apk', public)
        self.assertIn('Not performed by assembler', public['signature_check'])
        self.assertEqual(handoff.apk_files(None, None), ({}, None))
        apk.write_bytes(b'changed fixture')
        with self.assertRaisesRegex(handoff.Refused, 'does not match'):
            handoff.apk_files(apk, receipt)

    def test_normal_messenger78_assembles_and_delivered_checker_accepts_it(self):
        network, _ = self.network()
        studio, _ = self.studio()
        apk, receipt = self.home/'messenger.apk', self.home/'verified78.json'
        raw = b'Synthetic normal Messenger fixture, not an installable or signed APK.'
        apk.write_bytes(raw)
        note = dict(version=78, mode='private', package='org.seaforged.rnode.messenger',
                    source_verified=True, receiver_only=False, sha256=handoff.sha(raw),
                    cert='3'*64, commit='4'*40, apk='private local path')
        receipt.write_bytes(handoff.encoded(note))
        wheel_files = {'wheels/' + row[1]: b'Synthetic wheel fixture.' for row in handoff.PACKAGES.values()}
        with patch.object(handoff, 'wheels', return_value=wheel_files):
            made = handoff.build(self.home/'output78', network, studio, self.home,
                                 apk=apk, apk_receipt=receipt)
        extracted = self.home/'delivered78'
        with ZipFile(made) as archive:
            prefix = made.stem+'/'
            self.assertEqual(archive.read(prefix+'android/RNode-Messenger-0.1.0-alpha78.apk'), raw)
            self.assertNotIn(prefix+'android/Mailbox-77-Lab.apk', archive.namelist())
            public = json.loads(archive.read(prefix+'android/VERIFIED-APK.json'))
            self.assertEqual((public['version'], public['package'], public['mode']),
                             (78, 'org.seaforged.rnode.messenger', 'private'))
            self.assertEqual(public['prior_receipt_sha256'], handoff.sha(receipt.read_bytes()))
            self.assertNotIn('apk', public)
            self.assertIn('Not performed by assembler', public['signature_check'])
            content = archive.read(prefix+'CONTENTS.txt').decode()
            self.assertIn('android/RNode-Messenger-0.1.0-alpha78.apk', content)
            self.assertNotIn('Mailbox-77-Lab.apk', content)
            archive.extractall(extracted)  # Only the fixed member set this test just assembled.
        run = subprocess.run([sys.executable, '-IB', str(extracted/made.stem/'verify-handoff.py')],
                             cwd=self.home, capture_output=True, text=True, timeout=15)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn('17 files checked', run.stdout)

    def test_apk_receipt_rejects_other_pairs_modes_and_unverified_source(self):
        apk, receipt = self.home/'fixture.apk', self.home/'verified.json'
        apk.write_bytes(b'Synthetic receipt fixture, not an installable or signed APK.')
        valid = dict(version=78, mode='private', package='org.seaforged.rnode.messenger',
                     source_verified=True, receiver_only=False, sha256=handoff.sha(apk.read_bytes()),
                     cert='3'*64, commit='4'*40)
        mutations = (
            dict(version=77), dict(package='org.seaforged.rnode.messenger.mailboxlab'),
            dict(version=79), dict(version=78.0), dict(version='78'), dict(package=[]),
            dict(mode='direct'), dict(source_verified=False), dict(receiver_only=True),
            dict(sha256='0'*64), dict(cert='not a signer digest'), dict(commit='missing'),
        )
        for mutation in mutations:
            with self.subTest(mutation=mutation):
                receipt.write_bytes(handoff.encoded(dict(valid, **mutation)))
                with self.assertRaises(handoff.Refused):
                    handoff.apk_files(apk, receipt)
        for one, other in ((apk, None), (None, receipt)):
            with self.assertRaisesRegex(handoff.Refused, 'Supply both'):
                handoff.apk_files(one, other)

    def test_delivered_checker_is_in_both_inventories_and_runs_without_checkout(self):
        network, _ = self.network()
        studio, _ = self.studio()
        self.wheel_set()
        wheel_files = {'wheels/' + row[1]: (self.home / row[1]).read_bytes()
                       for row in handoff.PACKAGES.values()}
        with patch.object(handoff, 'wheels', return_value=wheel_files):
            made = handoff.build(self.home / 'output', network, studio, self.home)
        extracted = self.home / 'extracted handoff'
        with ZipFile(made) as archive:
            archive.extractall(extracted)  # Only this test's locally produced fixed member set.
        root = extracted / made.stem
        final_payload_size = sum(path.stat().st_size for path in root.rglob('*') if path.is_file())
        checker = root / 'verify-handoff.py'
        self.assertEqual(checker.read_bytes(), (handoff.ROOT / 'tools/verify_network_handoff.py').read_bytes())
        metadata = json.loads((root / 'BUILD.json').read_bytes())
        self.assertEqual(metadata['input_files']['verify-handoff.py']['sha256'], handoff.sha(checker.read_bytes()))
        self.assertIn('  verify-handoff.py\n', (root / 'SHA256SUMS.txt').read_text())
        spec = importlib.util.spec_from_file_location('checker_for_package_test', checker)
        checked_module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(checked_module)
        self.assertEqual(set(checked_module.WHEELS), {row[1] for row in handoff.PACKAGES.values()})
        run = subprocess.run([sys.executable, '-IB', str(checker)], cwd=self.home,
                             capture_output=True, text=True, timeout=15)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn('Handoff payload integrity passed', run.stdout)
        refused_output = self.home / 'over the bound'
        with patch.object(handoff, 'wheels', return_value=wheel_files), \
                patch.object(handoff, 'MAX_TOTAL', final_payload_size - 1):
            with self.assertRaisesRegex(handoff.Refused, 'exceeds size bound'):
                handoff.build(refused_output, network, studio, self.home)
        self.assertFalse(refused_output.exists())


if __name__ == '__main__':
    unittest.main()
