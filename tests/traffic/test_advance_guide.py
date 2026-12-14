"""执行指南中的入口，使用临时目录及零面板调用的合成命令。"""

from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile
from zoneinfo import ZoneInfo

from support import ROOT
from vps_kit import __version__
from vps_kit.traffic.package import build


class AdvanceGuideTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        self.work = root / 'work'
        self.work.mkdir()
        self.install = root / 'installed'
        self.release = self.install / 'releases' / __version__
        self.executed = root / 'executed.json'
        guide = (ROOT / 'doc/schedule-advance.md').read_text(encoding='utf-8')
        code = guide.split("<<'PY_GUIDE'\n", 1)[1].split('\nPY_GUIDE\n', 1)[0]
        script = self.work / 'guide.py'
        script.write_text(code, encoding='utf-8')
        self.run_guide = runpy.run_path(str(script))['run']
        self.install_patch = patch.dict(self.run_guide.__globals__, INSTALL=self.install)
        self.install_patch.start()
        self.addCleanup(self.install_patch.stop)

    def run_doc(self, action, *args):
        return self.run_guide(self.work, action, *args)

    def package(self, label='original', expected=None):
        # 用记录 argv 的入口观察守卫是否运行了代码，无需 Linux 权限或面板。
        entry = ('import json, sys\nfrom pathlib import Path\n'
                 f'Path({str(self.executed)!r}).write_text(json.dumps([{label!r}, *sys.argv[1:]]))\n')
        manifest = {'version': __version__, 'contracts': ['schedule-advance/v1'],
                    'files': {'bin/vps-kit': {}}}
        buffer = io.BytesIO()
        with ZipFile(buffer, 'w') as archive:
            archive.writestr('bin/vps-kit', entry)
            archive.writestr('manifest.json', json.dumps(manifest))
        raw = buffer.getvalue()
        (self.work / 'candidate.zip').write_bytes(raw)
        (self.work / 'package.sha256').write_text(expected or hashlib.sha256(raw).hexdigest())

    def activate(self):
        self.release.mkdir(parents=True)
        for name in ('bin/vps-kit', 'manifest.json'):
            source = self.work / 'kit' / name
            target = self.release / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(source.read_bytes())
        # Windows CI 未必授予创建符号链接的权限。只替换指针读回，发行树仍走真实校验。
        self.current_target = 'releases/' + __version__
        active_os = SimpleNamespace(readlink=lambda _: self.current_target,
                                    open=os.open, fdopen=os.fdopen, O_WRONLY=os.O_WRONLY,
                                    O_CREAT=os.O_CREAT, O_EXCL=os.O_EXCL)
        active_patch = patch.dict(self.run_guide.__globals__, os=active_os)
        active_patch.start()
        self.addCleanup(active_patch.stop)

    def plan(self, kind, expected):
        (self.work / (kind + '-plan.json')).write_text(json.dumps({'sha256': expected}))

    def test_verified_current_package_can_run_its_entry(self):
        package = self.work / 'candidate.zip'
        result = build(ROOT, package)
        (self.work / 'package.sha256').write_text(result['sha256'])
        with patch('sys.stdout', new_callable=io.StringIO) as out:
            self.assertEqual(self.run_doc('extract'), 0)
        self.assertEqual(out.getvalue().strip(), 'CANDIDATE_ENTRY_READY ' + __version__)
        self.assertEqual(self.run_doc('kit', '--version'), 0)

    def test_wrong_archive_and_reused_mixed_tree_never_execute(self):
        self.package(expected='0' * 64)
        with self.assertRaisesRegex(SystemExit, 'ZIP 摘要不符'):
            self.run_doc('extract')
        self.assertFalse((self.work / 'kit').exists())

        self.package()
        self.assertEqual(self.run_doc('extract'), 0)
        self.package(label='different build')
        with self.assertRaisesRegex(SystemExit, '解包文件与 ZIP 不符'):
            self.run_doc('kit', '--version')
        self.assertFalse(self.executed.exists())

        self.package()
        (self.work / 'kit' / 'sitecustomize.py').touch()
        with self.assertRaisesRegex(SystemExit, '解包文件集合不符'):
            self.run_doc('kit', '--version')
        self.assertFalse(self.executed.exists())

    def test_confirmed_digest_is_replayed_for_all_mutations(self):
        self.package()
        self.assertEqual(self.run_doc('extract'), 0)
        self.activate()
        digest = 'a' * 64
        for kind, actions in (('upgrade', ('deployment-apply',)),
                              ('advance', ('prepare', 'apply', 'cancel'))):
            self.plan(kind, digest)
            self.assertEqual(self.run_doc('approve', kind, digest), 0)
            for action in actions:
                with self.subTest(action=action):
                    self.assertEqual(self.run_doc(action), 0)
                    argv = json.loads(self.executed.read_text())
                    self.assertEqual(argv[:4], ['original', 'traffic', action, '--local'])
                    self.assertEqual(argv[argv.index('--expect-sha256') + 1], digest)
                    self.executed.unlink()
                    self.plan(kind, 'b' * 64)
                    with self.assertRaisesRegex(SystemExit, '计划已替换'):
                        self.run_doc(action)
                    with self.assertRaisesRegex(FileExistsError, 'approved.sha256'):
                        self.run_doc('approve', kind, 'b' * 64)
                    self.assertFalse(self.executed.exists())
                    self.plan(kind, digest)

    def test_active_program_must_match_selected_package_before_mutation(self):
        self.package()
        self.assertEqual(self.run_doc('extract'), 0)
        self.activate()
        digest = 'a' * 64
        self.plan('advance', digest)
        self.run_doc('approve', 'advance', digest)
        for previous in ('0.5.0a6', '0.5.0a7'):
            self.current_target = 'releases/' + previous
            with self.subTest(previous=previous), self.assertRaisesRegex(SystemExit, '活动版本不符'):
                self.run_doc('prepare')
        self.current_target = 'releases/' + __version__
        (self.release / 'bin/vps-kit').write_text('raise AssertionError("must not start")')
        with self.assertRaisesRegex(SystemExit, '解包文件与 ZIP 不符'):
            self.run_doc('prepare')
        self.assertFalse(self.executed.exists())

    def test_evidence_uses_the_authorized_local_date(self):
        zone = ZoneInfo('America/Toronto')
        old = (datetime.now(zone) + timedelta(days=60)).replace(day=22, hour=18, minute=0, second=0, microsecond=0)
        audit = {'result': 'CONTROL_CONTRACT_VALID', 'maintenance': 'complete',
                 'unresolved_periods': [], 'eligibility': 'FUTURE', 'schedule_kind': 'monthly-calendar',
                 'task_id': 'synthetic-task', 'revision': 8,
                 'authorized_boundary_utc': old.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')}
        config = {'task_id': audit['task_id'], 'revision': audit['revision'],
                  'schedule': {'timezone': 'America/Toronto'}}
        (self.work / 'before-advance-audit.json').write_text(json.dumps(audit))
        (self.work / 'before-advance-config.json').write_text(json.dumps(config))
        with self.assertRaisesRegex(SystemExit, '同一本地日期提前'):
            self.run_doc('evidence', '19:00:00')
        self.assertEqual(self.run_doc('evidence', '00:00:00'), 0)
        saved = json.loads((self.work / 'advance-evidence.json').read_text(encoding='utf-8'))
        expected = old.replace(hour=0).astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')
        self.assertEqual(saved['new_boundary_utc'], expected)
