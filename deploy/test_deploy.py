"""Exercise the actual updater with a scratch gateway and simulated Docker/driver responses."""
import os
import pathlib
import subprocess
import tempfile
import unittest

DEPLOY = pathlib.Path(__file__).resolve().parent
SHELL = os.environ.get('EC20_TEST_SH', 'sh')

TOOLS = r'''
flock() { return 0; }
sleep() { :; }
curl() {
  case "$CASE:$(cat "$BASE/phase")" in api_*:candidate) return 1 ;; esac
  echo '{"authenticated": false}'
}
docker() {
  case "$1:$3" in
    inspect:*)
      if [ "$CASE" = api_stopped ]; then echo exited; else echo running; fi ;;
    exec:asterisk)
      if [ "$CASE:$(cat "$BASE/phase")" = api_stopped:candidate ]; then return 1; fi
      case "$5" in
        'core show channels count')
          if { [ "$CASE" = late_call ] && [ -e "$BASE/backups/panel-prev" ]; } ||
             { [ "$CASE" = in_call ] && [ "$(cat "$BASE/phase")" = candidate ]; } ||
             [ "$CASE:$(cat "$BASE/phase")" = api_in_call:candidate ]; then
            echo '1 active channel'
          else echo '0 active channels'; fi ;;
        'quectel show devices')
          echo 'ID Group State'
          echo 'quectel0 0 Free'
          if [ "$CASE" != missing ]; then echo 'quectel9 0 Free'; fi
          [ "$CASE" != cli_error ] || return 1 ;;
        'quectel show device state '*)
          dev=${5##* }
          status=Free
          if [ "$dev" = quectel9 ]; then
            case "$CASE" in
              searching|lost) status='GSM not registered' ;;
              busy) status=SMS ;;
              partial) status='' ;;
              wrong) dev=quectel0 ;;
            esac
            if [ "$(cat "$BASE/phase")" = candidate ]; then
              case "$CASE" in
                lost) status='Not connected' ;;
                regressed|in_call) status='GSM not registered' ;;
                unresponsive) return 1 ;;
              esac
            fi
          fi
          printf 'Device : %s\nState : %s\nVoice : Yes\nSMS : Yes\n' "$dev" "$status"
          printf 'Calls/Channels : 0\nTasks in queue : 0\nCommands in queue : 0\n'
          if [ "$CASE" = conflicting ]; then echo 'Tasks in queue : 1'; fi ;;
        *) return 1 ;;
      esac ;;
    tag:local/asterisk-ec20:panel)
      case "$2" in *:panel-candidate) echo candidate;; *:panel-prev) echo restored;; esac > "$BASE/phase" ;;
  esac
}
'''


class UpdateTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.base = pathlib.Path(scratch.name)
        self.stage = self.base / 'stage'
        for folder in ('panel', 'config', 'backups', 'data', 'stage/watchdog', 'stage/deploy', 'stage/backend/tests', 'stage/backend/fixtures'):
            (self.base / folder).mkdir(parents=True)
        (self.base / '.env').write_text('EC20_PUBLIC_HOST=example.org\nEC20_LAN_HOST=127.0.0.1\n')
        (self.base / 'data/panel-modems.list').write_text('quectel0 1-4 2 1\nquectel9 1-5 2 1\n')
        for path in ('compose.yaml', 'Dockerfile.panel', 'watchdog.sh', 'watchdog-run.sh', 'config/modules.conf',
                     'config/cdr.conf', 'config/quectel.conf', 'panel/server.py', 'panel/panelapi.py'):
            (self.base / path).touch(mode=0o700)
        (self.base / 'panel/server.py').write_text('import modems\n')
        for path in ('compose.yaml', 'Dockerfile.panel', 'watchdog/watchdog.sh', 'watchdog/watchdog-run.sh',
                     'watchdog/notify.py', 'watchdog/99-ec20-no-internet', 'deploy/verify.py', 'deploy/selftest.sh',
                     'deploy/update.sh', 'deploy/update-ui.sh'):
            (self.stage / path).touch()
        for file in (DEPLOY.parent / 'backend').rglob('*.py'):
            if file.parent.name in ('backend', 'tests', 'fixtures'):
                (self.stage / file.relative_to(DEPLOY.parent)).touch()

    def update(self, case, expected, exit_code=None):
        (self.base / 'phase').write_text('original')
        script = (DEPLOY / 'update.sh').read_text().replace('HOTPLUG=/etc/', 'HOTPLUG=$BASE/etc/')
        run = subprocess.run([SHELL, '-c', TOOLS + script, 'update.sh', str(self.stage)], timeout=15, text=True,
                             env={'PATH': '/usr/bin:/bin', 'EC20_BASE': str(self.base), 'CASE': case, 'TMPDIR': str(self.base)},
                             capture_output=True)
        if exit_code is None:
            exit_code = 0 if expected == 'candidate' else 1
        self.assertEqual((run.returncode, (self.base / 'phase').read_text().strip()),
                         (exit_code, expected), run.stdout + run.stderr)
        if expected == 'restored':
            self.assertIn('previous backend restored and answering', run.stdout)
            self.assertEqual((self.base / 'panel/server.py').read_text(), 'import modems\n')
        if expected == 'candidate' and exit_code:
            self.assertIn('rollback deferred', run.stdout)

    def test_unknown_or_busy_aborts_before_switch(self):
        for case in ('partial', 'missing', 'wrong', 'cli_error', 'busy', 'conflicting', 'late_call'):
            with self.subTest(case=case):
                self.update(case, 'original')

    def test_searching_modem_can_still_update(self):
        self.update('searching', 'candidate')

    def test_do_not_restart_live_service_during_new_call_or_unknown_queue(self):
        for case in ('in_call', 'unresponsive', 'api_in_call'):
            with self.subTest(case=case):
                self.update(case, 'candidate', exit_code=1)

    def test_lost_modem_or_readiness_restores_previous(self):
        for case in ('regressed', 'lost', 'api_stopped'):
            with self.subTest(case=case):
                self.update(case, 'restored')


class InstallTests(unittest.TestCase):
    def test_crontab(self):
        # Run just the installer's cron block, without installing Docker or touching host services.
        source = (DEPLOY / 'install.sh').read_text()
        start = source.index('line="* * * * * ')
        block = source[start:source.index('"$BASE/watchdog-run.sh" ||', start)].replace('/etc/init.d/cron', 'true')
        script = r'''
set -eu
die() { exit 1; }
crontab() {
  if [ "$1" = -l ]; then
    if [ "$CASE" = unreadable ]; then echo 'Permission denied' >&2; return 1; fi
    if [ ! -e "$BASE/jobs" ]; then echo 'no crontab for root' >&2; return 1; fi
    cat "$BASE/jobs"
  else
    [ "$CASE" != unwritable ] || return 1
    if [ "$CASE" = ignored ]; then cat >/dev/null; else cat > "$BASE/jobs"; fi
  fi
}
''' + block
        with tempfile.TemporaryDirectory() as root:
            def install(case='normal'):
                return subprocess.run([SHELL, '-c', script], env={'BASE': root, 'CASE': case, 'PATH': '/usr/bin:/bin'}).returncode
            jobs = pathlib.Path(root) / 'jobs'
            self.assertEqual(install(), 0)
            installed = jobs.read_text()
            self.assertIn(root + '/watchdog-run.sh', installed)
            keep = '* * * * * other-job\n# ' + installed
            jobs.write_text(keep)
            for error in ('unreadable', 'unwritable', 'ignored'):
                self.assertNotEqual(install(error), 0)
                self.assertEqual(jobs.read_text(), keep)
            self.assertEqual((install(), install(), jobs.read_text()), (0, 0, keep + installed))


if __name__ == '__main__':
    unittest.main()
