"""Pure, pinned candidate OCI assembly. No registry, subprocess, or runtime operations.

Writes new blobs/descriptors, not a complete OCI layout: parent blobs remain in
the qualified private repository. This is not a Dockerfile rebuild or signature.
"""
import argparse
import copy
import gzip
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import tarfile
import platform
import zlib

RELATIVE_RE = re.compile(r'lib/[A-Za-z_][A-Za-z0-9_]*\.py')
MANIFEST_TYPE = 'application/vnd.docker.distribution.manifest.v2+json'
CONFIG_TYPE = 'application/vnd.docker.container.image.v1+json'
LAYER_TYPE = 'application/vnd.docker.image.rootfs.diff.tar.gzip'
HEX = re.compile(r'[0-9a-f]{64}')
DIGEST = re.compile(r'sha256:[0-9a-f]{64}')
CONTROLS = ('containers/pr-repair/Dockerfile', 'containers/pr-repair/Dockerfile.dockerignore',
            'containers/pr-repair/requirements-runtime.txt', 'containers/pr-repair/runtime-check.py')
PLAN_KEYS = {'schema_version', 'source_sha', 'base_manifest_digest', 'base_config_digest',
             'old_inventory_sha256', 'new_inventory_sha256', 'old_archive_sha256',
             'new_archive_sha256', 'base_cache_audit_sha256', 'module_path',
             'old_module_sha256', 'new_module_sha256', 'base_pod_uid', 'base_image'}


def validate_plan(raw, expected_sha):
    need(isinstance(expected_sha, str) and HEX.fullmatch(expected_sha)
         and sha(raw) == expected_sha, 'reviewed plan pin')
    plan = parse(raw)
    need(isinstance(plan, dict) and set(plan) == PLAN_KEYS
         and type(plan['schema_version']) is int and plan['schema_version'] == 1, 'plan fields')
    need(isinstance(plan['source_sha'], str) and re.fullmatch(r'[0-9a-f]{40}', plan['source_sha']), 'source revision')
    for key in ('base_manifest_digest', 'base_config_digest'):
        need(isinstance(plan[key], str) and DIGEST.fullmatch(plan[key]), 'plan digest')
    for key in PLAN_KEYS:
        if key.endswith('_sha256'):
            need(isinstance(plan[key], str) and HEX.fullmatch(plan[key]), 'plan hash')
    need(plan['old_module_sha256'] != plan['new_module_sha256'], 'changed module required')
    need(isinstance(plan['module_path'], str) and RELATIVE_RE.fullmatch(plan['module_path']), 'single library module required')
    need(isinstance(plan['base_pod_uid'], str) and re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', plan['base_pod_uid']), 'base pod UID')
    need(isinstance(plan['base_image'], str) and re.fullmatch(r'[a-z0-9.-]+/[a-z0-9_./-]+@sha256:[0-9a-f]{64}', plan['base_image'])
         and plan['base_image'].endswith('@' + plan['base_manifest_digest']), 'base image pin')
    return plan

def need(ok, message):
    if not ok:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'),
                      ensure_ascii=True, allow_nan=False).encode()


def parse(data):
    def pairs(items):
        result = {}
        for key, value in items:
            need(key not in result, 'duplicate JSON key')
            result[key] = value
        return result
    return json.loads(data, object_pairs_hook=pairs,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError('nonfinite JSON')))


def read(path, limit):
    path = Path(path)
    need(path.is_absolute() and path.resolve() == path, 'canonical absolute input required')
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        before = os.fstat(stream.fileno())
        need(stat.S_ISREG(before.st_mode) and before.st_uid == os.getuid()
             and 0 < before.st_size <= limit, 'bounded owned regular input required')
        data = stream.read(limit + 1)
        after = os.fstat(stream.fileno())
        fields = ('st_dev', 'st_ino', 'st_size', 'st_mtime_ns', 'st_ctime_ns')
        need(len(data) == before.st_size and all(getattr(before, k) == getattr(after, k)
             for k in fields), 'input changed while reading')
        return data


def descriptor(row, media_type):
    need(isinstance(row, dict) and {'mediaType', 'digest', 'size'} <= set(row)
         and not set(row) - {'mediaType', 'digest', 'size', 'annotations'}, 'descriptor fields')
    need(row['mediaType'] == media_type and isinstance(row['digest'], str)
         and DIGEST.fullmatch(row['digest']) and type(row['size']) is int
         and 0 < row['size'] <= 4 * 1024**3, 'descriptor identity')
    if 'annotations' in row:
        need(isinstance(row['annotations'], dict)
             and all(isinstance(k, str) and isinstance(v, str)
                     for k, v in row['annotations'].items()), 'descriptor annotations')


def validate_base(manifest_raw, config_raw, plan):
    need('sha256:' + sha(manifest_raw) == plan['base_manifest_digest'], 'base manifest pin')
    manifest, config = parse(manifest_raw), parse(config_raw)
    need(isinstance(manifest, dict) and manifest.get('schemaVersion') == 2
         and manifest.get('mediaType') == MANIFEST_TYPE
         and set(manifest) == {'schemaVersion', 'mediaType', 'config', 'layers'}, 'Docker V2 manifest required')
    descriptor(manifest['config'], CONFIG_TYPE)
    need(manifest['config']['digest'] == plan['base_config_digest'] == 'sha256:' + sha(config_raw)
         and manifest['config']['size'] == len(config_raw), 'base config pin')
    layers = manifest['layers']
    need(isinstance(layers, list) and 1 <= len(layers) <= 100, 'base layer count')
    for layer in layers:
        descriptor(layer, LAYER_TYPE)
    need(isinstance(config, dict) and config.get('architecture') == 'amd64'
         and config.get('os') == 'linux', 'base platform')
    rootfs = config.get('rootfs')
    need(isinstance(rootfs, dict) and set(rootfs) == {'type', 'diff_ids'}
         and rootfs['type'] == 'layers' and isinstance(rootfs['diff_ids'], list)
         and len(rootfs['diff_ids']) == len(layers)
         and all(isinstance(x, str) and DIGEST.fullmatch(x) for x in rootfs['diff_ids']), 'base diffID chain')
    history = config.get('history')
    need(isinstance(history, list) and all(isinstance(x, dict) for x in history)
         and sum(x.get('empty_layer') is not True for x in history) == len(layers), 'base history chain')
    runtime = config.get('config')
    need(isinstance(runtime, dict) and isinstance(runtime.get('Labels', {}), dict), 'base runtime config')
    need(runtime.get('User') == '1000:1000', 'base runtime user')
    env = runtime.get('Env', [])
    need(isinstance(env, list) and all(isinstance(x, str) for x in env)
         and not any(x.startswith('PYTHONPYCACHEPREFIX=') and x != 'PYTHONPYCACHEPREFIX=' for x in env),
         'external Python cache prefix refused')
    return manifest, config


def archive_contents(raw):
    content, members = {}, {}
    with tarfile.open(fileobj=io.BytesIO(raw), mode='r:') as tar:
        rows = tar.getmembers()
        need(len(rows) <= 10000, 'archive member limit')
        for member in rows:
            name = member.name.rstrip('/') if member.isdir() else member.name
            need(name and '\\' not in name and str(PurePosixPath(name)) == name and not name.startswith('/')
                 and '..' not in PurePosixPath(name).parts and name not in members, 'unsafe or duplicate archive path')
            members[name] = member
            if member.isfile():
                need(0 <= member.size <= 4 * 1024**2, 'archive file bound')
                content[name] = tar.extractfile(member).read()
    return content, members


def validate_source(old_raw, new_raw, old_archive, new_archive, plan):
    need(sha(old_raw) == plan['old_inventory_sha256'] and sha(new_raw) == plan['new_inventory_sha256'], 'inventory pins')
    old, new = parse(old_raw), parse(new_raw)
    for inventory, archive, key in ((old, old_archive, 'old_archive_sha256'), (new, new_archive, 'new_archive_sha256')):
        need(sha(archive) == plan[key] == inventory.get('source_archive_sha256')
             and len(archive) == inventory.get('source_archive_bytes'), 'source archive pin')
    need(new.get('source_sha') == plan['source_sha'], 'source revision')
    before, after = [{r['path']: r for r in v['files']} for v in (old, new)]
    need(len(before) == len(old['files']) == len(after) == len(new['files']) == 173
         and set(before) == set(after) and old['dockerfile_sha256'] == new['dockerfile_sha256'], 'runtime inventory invariant')
    relative = plan['module_path']; target = '/opt/harness/' + relative
    need([k for k in before if before[k] != after[k]] == [relative], 'only module delta allowed')
    for row, key in ((before[relative], 'old_module_sha256'), (after[relative], 'new_module_sha256')):
        need(row['sha256'] == plan[key] and row['container_path'] == target
             and row['container_mode'] == '0664' and 0 < row['bytes'] <= 1024**2, 'module inventory')
    old_content, old_members = archive_contents(old_archive)
    new_content, new_members = archive_contents(new_archive)
    for inventory, content, members in ((before, old_content, old_members), (after, new_content, new_members)):
        for name, row in inventory.items():
            container_path = ('/opt/harness/requirements-runtime.txt'
                              if name == CONTROLS[2] else '/opt/harness/' + name)
            need(name in content and members[name].isfile() and len(content[name]) == row['bytes']
                 and sha(content[name]) == row['sha256']
                 and row['container_path'] == container_path
                 and row['archive_mode'] == format(members[name].mode & 0o777, '04o'), 'archive runtime inventory mismatch')
    for name in CONTROLS:
        need(name in old_content and old_content[name] == new_content.get(name), 'dependency or Docker control changed')
    need(sha(new_content[CONTROLS[0]]) == new['dockerfile_sha256'], 'Dockerfile inventory pin')
    member = new_members[relative]
    need(member.mode == 0o664 and type(member.mtime) is int and member.mtime >= 0, 'source member metadata')
    return new_content[relative], member.mtime


def validate_audit(raw, plan):
    need(sha(raw) == plan['base_cache_audit_sha256'], 'actual audit receipt pin required')
    audit = parse(raw); target = '/opt/harness/' + plan['module_path']
    cache_dir = str(PurePosixPath(target).parent / '__pycache__')
    need(isinstance(audit, dict) and audit.get('complete') is True
         and audit.get('base_manifest_digest') == plan['base_manifest_digest']
         and audit.get('pycache_prefix', 'MISSING') is None
         and audit.get('legacy_cache_path_checked') == target[:-3] + '.pyc'
         and audit.get('cache_directories_searched') == [cache_dir], 'complete base cache audit required')
    identity = audit.get('native_pod_identity_bookended', {})
    need(identity.get('uid') == plan['base_pod_uid'] and identity.get('image') == plan['base_image'], 'native base audit identity')
    module = audit.get('module')
    need(isinstance(module, dict) and module.get('path') == target
         and module.get('sha256') == plan['old_module_sha256']
         and type(module.get('bytes')) is int and 0 < module['bytes'] <= 1024**2
         and type(module.get('uid')) is int and module['uid'] == 1000
         and type(module.get('gid')) is int and module['gid'] == 1000
         and module.get('mode') == '0664' and module.get('regular_file') is True
         and module.get('ancestor_symlinks') == [], 'actual base module metadata')
    need(audit.get('matching_cache_files') == [], 'nonempty Python cache requires separate full build')
    return audit


def make_layer(source, mtime, relative):
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode='w', format=tarfile.USTAR_FORMAT) as tar:
        info = tarfile.TarInfo('opt/harness/' + relative)
        info.type, info.uid, info.gid = tarfile.REGTYPE, 1000, 1000
        info.mode, info.mtime, info.size = 0o664, mtime, len(source)
        tar.addfile(info, io.BytesIO(source))
    uncompressed = output.getvalue()
    compressed = io.BytesIO()
    with gzip.GzipFile(filename='', mode='wb', fileobj=compressed, compresslevel=9, mtime=0) as stream:
        stream.write(uncompressed)
    return uncompressed, compressed.getvalue()


def assemble(manifest, config, source, mtime, plan):
    tar, layer = make_layer(source, mtime, plan['module_path'])
    derived = copy.deepcopy(config)
    derived['rootfs']['diff_ids'].append('sha256:' + sha(tar))
    derived['history'].append({'created_by': 'deterministic OCI source overlay; not Dockerfile build',
                               'comment': 'Candidate source ' + plan['source_sha'] + '; base ' + plan['base_manifest_digest']})
    labels = derived['config'].setdefault('Labels', {})
    labels.update({'org.opencontainers.image.revision': plan['source_sha'],
                   'org.opencontainers.image.base.digest': plan['base_manifest_digest'],
                   'io.github.4alvit.harness.packaging': 'deterministic-oci-module-overlay-v1',
                   'io.github.4alvit.harness.source-archive.sha256': plan['new_archive_sha256'],
                   'io.github.4alvit.harness.source-inventory.sha256': plan['new_inventory_sha256']})
    config_raw = canonical(derived)
    result = copy.deepcopy(manifest)
    result['config'] = dict(result['config'], digest='sha256:' + sha(config_raw), size=len(config_raw))
    result['layers'].append({'mediaType': LAYER_TYPE, 'digest': 'sha256:' + sha(layer), 'size': len(layer)})
    # Full inverse: no runtime setting, original label, parent descriptor or chain drift.
    inverse = copy.deepcopy(derived)
    inverse['rootfs'] = config['rootfs']
    inverse['history'] = config['history']
    if 'Labels' in config['config']:
        inverse['config']['Labels'] = config['config']['Labels']
    else:
        inverse['config'].pop('Labels', None)
    need(inverse == config and result['layers'][:-1] == manifest['layers'], 'assembly invariant failed')
    return {'layer.tar.gz': layer, 'config.json': config_raw, 'manifest.json': canonical(result)}, {
        'new_manifest_digest': 'sha256:' + sha(canonical(result)),
        'new_config_digest': 'sha256:' + sha(config_raw), 'new_layer_digest': 'sha256:' + sha(layer),
        'new_diff_id': 'sha256:' + sha(tar), 'source_mtime': mtime,
        'base_layers_reused': len(manifest['layers']), 'whiteout_paths': [],
        'runtime_config_inverse_exact': True, 'base_descriptors_unchanged': True}


def write_outputs(directory, outputs):
    directory = Path(directory)
    need(directory.is_absolute() and directory.parent.resolve() == directory.parent,
         'canonical absolute output parent required')
    # --output is this workload's own argument; it must be an absolute path with a canonical parent (checked
    # just above), and every descriptor below is opened with O_NOFOLLOW on that verified parent.
    directory.mkdir(mode=0o700, exist_ok=False)  # NOSONAR
    parent = os.open(directory.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)  # NOSONAR
    try:
        os.fsync(parent)
    finally:
        os.close(parent)
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)  # NOSONAR
    try:
        for name, data in outputs.items():
            stream_fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
            with os.fdopen(stream_fd, 'wb') as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
        os.fsync(fd)
    finally:
        os.close(fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('plan', 'plan-sha256', 'base-manifest', 'base-config', 'base-cache-audit',
                 'old-inventory', 'new-inventory', 'old-source-archive', 'source-archive', 'output'):
        parser.add_argument('--' + name, required=True)
    args = parser.parse_args()
    plan_raw = read(args.plan, 65536)
    plan = validate_plan(plan_raw, args.plan_sha256)
    manifest, config = validate_base(read(args.base_manifest, 1024**2), read(args.base_config, 4 * 1024**2), plan)
    old_raw, new_raw = read(args.old_inventory, 1024**2), read(args.new_inventory, 1024**2)
    source, mtime = validate_source(old_raw, new_raw, read(args.old_source_archive, 64 * 1024**2),
                                    read(args.source_archive, 64 * 1024**2), plan)
    audit_raw = read(args.base_cache_audit, 1024**2)
    audit = validate_audit(audit_raw, plan)
    old_module = next(row for row in parse(old_raw)['files'] if row['path'] == plan['module_path'])
    need(audit['module']['bytes'] == old_module['bytes'], 'base audit module size')
    outputs, facts = assemble(manifest, config, source, mtime, plan)
    again, repeated = assemble(manifest, config, source, mtime, plan)
    need(outputs == again and facts == repeated, 'deterministic replay failed')
    report = dict(facts, status='LOCAL_BLOBS_ASSEMBLED_NOT_PUBLISHED_OR_NATIVE_QUALIFIED',
                  reviewed_plan_sha256=sha(plan_raw), source_sha=plan['source_sha'],
                  source_file_sha256=sha(source), base_manifest_digest=plan['base_manifest_digest'],
                  base_config_digest=plan['base_config_digest'], cache_audit_sha256=sha(audit_raw),
                  package_kind='OCI module overlay, not Dockerfile build', source_ci_accepted=False,
                  source_main_accepted=False, signature_inherited=False, registry_calls=0, native_calls=0, model_calls=0,
                  toolchain={'python': platform.python_version(), 'zlib_compile': zlib.ZLIB_VERSION,
                             'zlib_runtime': zlib.ZLIB_RUNTIME_VERSION, 'tar_format': 'USTAR',
                             'gzip_mtime': 0, 'gzip_compresslevel': 9,
                             'packager_sha256': sha(read(Path(__file__).resolve(), 128 * 1024))},
                  output_descriptors={name: {'bytes': len(data), 'sha256': sha(data)} for name, data in outputs.items()},
                  parent_blobs_present_locally=False,
                  note='Descriptors reference existing parent blobs; not a self-contained OCI layout.')
    outputs['PACKAGING.actual.json'] = canonical(report) + b'\n'
    write_outputs(args.output, outputs)
    print(json.dumps({'status': report['status'], 'new_manifest_digest': facts['new_manifest_digest'],
                      'receipt_sha256': sha(outputs['PACKAGING.actual.json'])}))


if __name__ == '__main__':
    main()
