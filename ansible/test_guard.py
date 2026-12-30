"""Run effective guard tasks locally against a disposable observer on each CI host."""
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

mock = """import sys
_, unit, _, key, _ = sys.argv
values = dict(MainPID='10', ActiveState='inactive', LoadState='loaded', DropInPaths='',
              NeedDaemonReload='no', CPUQuotaPerSecUSec='50ms', MemoryMax='33554432',
              MemoryHigh='16777216', MemorySwapMax='0', TasksMax='8', PrivateNetwork='yes',
              Restart='no', User='ocpp-shadow', Group='ocpp-shadow-feed', Result='success',
              SubState='waiting')
if unit == 'ocpp-csms.service':
    values['ActiveState'] = 'active'
if unit.startswith('ocpp-reports-'):
    values['MainPID'] = '11'
path = '/opt/ocpp-blood-shadow/ocpp-shadow'
values['ExecStart'] = '{ path=' + path + ' ; argv[]=' + path + ' MODE ; }'
print(values[key])
"""

with TemporaryDirectory() as tmp:
    root = Path(tmp)
    host = 'ocpp-abb-1' if sys.argv[2] == 'x86_64' else 'gway-002'
    mode = '--live-absent-v1' if host == 'ocpp-abb-1' else '--live'
    (root / 'claimed').touch()
    (root / 'status.json').write_text('{"state":"DISARMED_SENT","pid":10}')
    tasks = Path('guard.yml').read_text().replace('/run/ocpp-shadow-arm', tmp)
    tasks = tasks.replace('systemctl show', f'python3 {tmp}/mock.py').replace('become: true', 'become: false')
    (root / 'guard.yml').write_text(tasks)
    (root / 'test.yml').write_text("""
- hosts: all
  connection: local
  gather_facts: false
  vars:
    incumbent: {stdout: '10'}
    reports:
      results:
        - {item: ocpp-reports-collector.service, stdout: '11'}
  tasks:
    - import_tasks: guard.yml
""")
    def exercise(program, failure=None):
        (root / 'mock.py').write_text(program)
        result = subprocess.run([sys.argv[1], '-i', host + ',', str(root / 'test.yml')],
                                capture_output=True, text=True, timeout=100)
        if failure is None:
            assert result.returncode == 0 and 'Require a terminal receipt' in result.stdout, result.stdout
        else:
            assert result.returncode == 2 and failure in result.stdout, result.stdout

    exercise(mock.replace('MODE', mode))
    exercise(mock.replace('MODE', '--live' if host == 'ocpp-abb-1' else '--live-absent-v1'),
             'Require reviewed executable path')
    if host == 'ocpp-abb-1':
        exercise(mock.replace('MODE', mode).replace("'11'", "'12'"), 'Confirm ABB Reports')
