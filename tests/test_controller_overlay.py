"""Synthetic, offline controls for the single-module controller overlay."""
import copy
import ast
import gzip
import importlib.util
import io
import json
from pathlib import Path
import socket
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / 'containers/pr-repair/controller_overlay.py'
spec = importlib.util.spec_from_file_location('controller_overlay', SOURCE)
p = importlib.util.module_from_spec(spec)
spec.loader.exec_module(p)


def fixture():
    relative = 'lib/example.py'
    old_files = {relative: b'VALUE = 1\n'}
    old_files.update({f'lib/fixture_{i}.py': b'PASS = True\n' for i in range(172)})
    old_files.update({name: ('fixed ' + name).encode() for name in p.CONTROLS})
    new_files = dict(old_files, **{relative: b'VALUE = 2\n'})
    def archive(files):
        stream = io.BytesIO()
        with tarfile.open(fileobj=stream, mode='w', format=tarfile.USTAR_FORMAT) as tar:
            for name, data in sorted(files.items()):
                item = tarfile.TarInfo(name); item.mode = 0o664; item.mtime = 100
                item.size = len(data); tar.addfile(item, io.BytesIO(data))
        return stream.getvalue()
    old_archive, new_archive = archive(old_files), archive(new_files)
    def inventory(files, source, raw):
        return {'source_sha': source, 'source_archive_sha256': p.sha(raw),
                'source_archive_bytes': len(raw), 'dockerfile_sha256': p.sha(files[p.CONTROLS[0]]),
                'files': [{'path': name, 'sha256': p.sha(data), 'bytes': len(data),
                           'container_path': '/opt/harness/' + name, 'container_mode': '0664', 'archive_mode': '0664'}
                          for name, data in files.items() if name.startswith('lib/')]}
    old = inventory(old_files, '1' * 40, old_archive)
    new = inventory(new_files, '2' * 40, new_archive)
    config = {'architecture': 'amd64', 'os': 'linux',
              'config': {'User': '1000:1000', 'Env': ['PATH=/usr/bin'],
                         'Entrypoint': ['python3'], 'Labels': {'original': 'retained'}},
              'rootfs': {'type': 'layers', 'diff_ids': ['sha256:' + 'a' * 64]},
              'history': [{'created_by': 'synthetic base'}]}
    config_raw = p.canonical(config)
    manifest = {'schemaVersion': 2, 'mediaType': p.MANIFEST_TYPE,
                'config': {'mediaType': p.CONFIG_TYPE, 'digest': 'sha256:' + p.sha(config_raw), 'size': len(config_raw)},
                'layers': [{'mediaType': p.LAYER_TYPE, 'digest': 'sha256:' + 'b' * 64, 'size': 123}]}
    manifest_raw = p.canonical(manifest)
    base_digest = 'sha256:' + p.sha(manifest_raw)
    image = 'ghcr.io/example/controller@' + base_digest
    uid = '11111111-2222-3333-4444-555555555555'
    audit = {'complete': True, 'base_manifest_digest': base_digest, 'pycache_prefix': None,
             'legacy_cache_path_checked': '/opt/harness/lib/example.pyc',
             'cache_directories_searched': ['/opt/harness/lib/__pycache__'],
             'matching_cache_files': [], 'native_pod_identity_bookended': {'uid': uid, 'image': image},
             'module': {'path': '/opt/harness/lib/example.py', 'sha256': p.sha(old_files[relative]),
                        'bytes': len(old_files[relative]), 'uid': 1000, 'gid': 1000, 'mode': '0664',
                        'regular_file': True, 'ancestor_symlinks': []}}
    old_raw, new_raw, audit_raw = map(p.canonical, (old, new, audit))
    plan = {'schema_version': 1, 'source_sha': '2' * 40, 'base_manifest_digest': base_digest,
            'base_config_digest': 'sha256:' + p.sha(config_raw), 'old_inventory_sha256': p.sha(old_raw),
            'new_inventory_sha256': p.sha(new_raw), 'old_archive_sha256': p.sha(old_archive),
            'new_archive_sha256': p.sha(new_archive), 'base_cache_audit_sha256': p.sha(audit_raw),
            'module_path': relative, 'old_module_sha256': p.sha(old_files[relative]),
            'new_module_sha256': p.sha(new_files[relative]), 'base_pod_uid': uid, 'base_image': image}
    return plan, manifest_raw, config_raw, old_raw, new_raw, old_archive, new_archive, audit_raw


class OverlayTests(unittest.TestCase):
    def setUp(self):
        self.stack = __import__('contextlib').ExitStack()
        for target in ('socket.socket', 'socket.create_connection', 'subprocess.Popen'):
            self.stack.enter_context(patch(target, side_effect=AssertionError('network/process forbidden')))
        self.addCleanup(self.stack.close)
        (self.plan, self.manifest_raw, self.config_raw, self.old_raw, self.new_raw,
         self.old_archive, self.new_archive, self.audit_raw) = fixture()

    def assembled(self):
        plan_raw = p.canonical(self.plan)
        plan = p.validate_plan(plan_raw, p.sha(plan_raw))
        manifest, config = p.validate_base(self.manifest_raw, self.config_raw, plan)
        source, mtime = p.validate_source(self.old_raw, self.new_raw, self.old_archive, self.new_archive, plan)
        p.validate_audit(self.audit_raw, plan)
        return p.assemble(manifest, config, source, mtime, plan)

    def test_actual_synthetic_source_and_deterministic_recomposition(self):
        first, second = self.assembled(), self.assembled()
        self.assertEqual(first, second)

    def test_single_member_metadata_and_exact_source(self):
        blobs, facts = self.assembled(); raw = gzip.decompress(blobs['layer.tar.gz'])
        with tarfile.open(fileobj=io.BytesIO(raw), mode='r:') as tar:
            self.assertEqual(len(tar.getmembers()), 1); item = tar.getmembers()[0]
            self.assertEqual((item.name, item.uid, item.gid, item.mode, item.mtime),
                             ('opt/harness/lib/example.py', 1000, 1000, 0o664, 100))
            self.assertEqual(tar.extractfile(item).read(), b'VALUE = 2\n')
        self.assertEqual(facts['new_diff_id'], 'sha256:' + p.sha(raw))

    def test_parent_descriptors_and_inverse_runtime_config(self):
        blobs, _ = self.assembled(); old = p.parse(self.config_raw); new = p.parse(blobs['config.json'])
        self.assertEqual(p.parse(blobs['manifest.json'])['layers'][:-1], p.parse(self.manifest_raw)['layers'])
        new['rootfs'] = old['rootfs']; new['history'] = old['history']; new['config']['Labels'] = old['config']['Labels']
        self.assertEqual(new, old)

    def test_descriptor_digests_sizes_and_media_types(self):
        blobs, _ = self.assembled(); manifest = p.parse(blobs['manifest.json'])
        for desc, name in [(manifest['config'], 'config.json'), (manifest['layers'][-1], 'layer.tar.gz')]:
            self.assertEqual((desc['digest'], desc['size']), ('sha256:' + p.sha(blobs[name]), len(blobs[name])))
        self.assertEqual(manifest['mediaType'], p.MANIFEST_TYPE)
        self.assertEqual(manifest['config']['mediaType'], p.CONFIG_TYPE)

    def test_gzip_clock_and_filename_absent(self):
        blobs, _ = self.assembled(); self.assertEqual(blobs['layer.tar.gz'][3] & 8, 0)
        self.assertEqual(blobs['layer.tar.gz'][4:8], b'\0' * 4)

    def test_reviewed_plan_hash_and_schema_refused(self):
        with self.assertRaises(ValueError): p.validate_plan(p.canonical(self.plan), '0' * 64)
        for key, value in [('module_path', '../bad.py'), ('schema_version', True), ('source_sha', 'main')]:
            changed = dict(self.plan, **{key: value}); raw = p.canonical(changed)
            with self.assertRaises(ValueError): p.validate_plan(raw, p.sha(raw))

    def test_base_manifest_and_config_pin_tampering(self):
        for m, c in [(self.manifest_raw + b' ', self.config_raw), (self.manifest_raw, self.config_raw + b' ')]:
            with self.assertRaises(ValueError): p.validate_base(m, c, self.plan)

    def test_inventory_and_archive_pin_tampering(self):
        for position in range(4):
            values = [self.old_raw, self.new_raw, self.old_archive, self.new_archive]; values[position] += b' '
            with self.assertRaises(ValueError): p.validate_source(*values, self.plan)

    def test_second_runtime_delta_refused_even_with_reviewed_inventory_hash(self):
        new = p.parse(self.new_raw); new['files'][1]['sha256'] = 'f' * 64
        raw = p.canonical(new); self.plan['new_inventory_sha256'] = p.sha(raw)
        with self.assertRaisesRegex(ValueError, 'only module delta'): p.validate_source(self.old_raw, raw, self.old_archive, self.new_archive, self.plan)

    def test_dependency_control_change_refused_after_archive_repinned(self):
        old_contents, _ = p.archive_contents(self.new_archive); old_contents[p.CONTROLS[1]] = b'changed recipe exclusions'
        stream = io.BytesIO()
        with tarfile.open(fileobj=stream, mode='w') as tar:
            for name, data in old_contents.items():
                item = tarfile.TarInfo(name); item.mode = 0o664; item.size = len(data); tar.addfile(item, io.BytesIO(data))
        archive = stream.getvalue(); new = p.parse(self.new_raw)
        new.update(source_archive_sha256=p.sha(archive), source_archive_bytes=len(archive))
        raw = p.canonical(new); self.plan.update(new_archive_sha256=p.sha(archive), new_inventory_sha256=p.sha(raw))
        with self.assertRaisesRegex(ValueError, 'Docker control changed'): p.validate_source(self.old_raw, raw, self.old_archive, archive, self.plan)

    def test_nonempty_cache_never_creates_whiteouts(self):
        audit = p.parse(self.audit_raw); audit['matching_cache_files'] = [{'path': 'cache'}]
        raw = p.canonical(audit); self.plan['base_cache_audit_sha256'] = p.sha(raw)
        with self.assertRaisesRegex(ValueError, 'nonempty Python cache'): p.validate_audit(raw, self.plan)

    def test_audit_pin_identity_and_symlink_proof(self):
        with self.assertRaises(ValueError): p.validate_audit(self.audit_raw + b' ', self.plan)
        for field, value in [('ancestor_symlinks', ['/opt/harness']), ('uid', 0), ('mode', '0777')]:
            audit = p.parse(self.audit_raw); audit['module'][field] = value
            raw = p.canonical(audit); self.plan['base_cache_audit_sha256'] = p.sha(raw)
            with self.assertRaises(ValueError): p.validate_audit(raw, self.plan)

    def test_duplicate_json_and_unsafe_archive_members(self):
        with self.assertRaises(ValueError): p.parse(b'{"a":1,"a":2}')
        stream = io.BytesIO()
        with tarfile.open(fileobj=stream, mode='w') as tar:
            item = tarfile.TarInfo('../escape'); item.size = 1; tar.addfile(item, io.BytesIO(b'x'))
        with self.assertRaises(ValueError): p.archive_contents(stream.getvalue())

    def test_output_exclusive_and_regular_owned_inputs(self):
        blobs, _ = self.assembled()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve(); out = root / 'out'; p.write_outputs(out, blobs)
            self.assertEqual(set(x.name for x in out.iterdir()), set(blobs))
            with self.assertRaises(FileExistsError): p.write_outputs(out, blobs)
            link = root / 'link'; link.symlink_to(out / 'config.json')
            with self.assertRaises((ValueError, OSError)): p.read(link, 1024**2)

    def test_runtime_count_and_duplicate_rows_refused(self):
        for rows in (p.parse(self.new_raw)['files'][:-1],
                     p.parse(self.new_raw)['files'][:-1] + [p.parse(self.new_raw)['files'][0]]):
            new = p.parse(self.new_raw); new['files'] = rows; raw = p.canonical(new)
            self.plan['new_inventory_sha256'] = p.sha(raw)
            with self.assertRaisesRegex(ValueError, 'runtime inventory'):
                p.validate_source(self.old_raw, raw, self.old_archive, self.new_archive, self.plan)

    def test_no_network_or_process_imports_and_changed_module_required(self):
        tree = ast.parse(SOURCE.read_bytes())
        imports = {alias.name.split('.')[0] for node in ast.walk(tree)
                   if isinstance(node, ast.Import) for alias in node.names}
        self.assertFalse(imports & {'subprocess', 'socket', 'urllib', 'requests', 'http'})
        plan = dict(self.plan, new_module_sha256=self.plan['old_module_sha256'])
        raw = p.canonical(plan)
        with self.assertRaisesRegex(ValueError, 'changed module'):
            p.validate_plan(raw, p.sha(raw))


if __name__ == '__main__':
    unittest.main()
