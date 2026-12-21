"""Enable shared scheduling for a retained scene service while preserving accepted work."""
import argparse
import json
from pathlib import Path
import subprocess
import time
from urllib.request import urlopen

from tianshu.fleet_queue import recoverable


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('unit')
    parser.add_argument('port', type=int)
    parser.add_argument('--user', action='store_true')
    args = parser.parse_args()
    scenes = args.root.resolve(strict=True)
    manager = ['systemctl', '--user'] if args.user else ['sudo', '-n', 'systemctl']
    url = f'http://127.0.0.1:{args.port}/health'
    state = json.load(urlopen(url, timeout=5))
    if state.get('shared_scene_queue'):
        print('Active', scenes)
        return
    control = subprocess.check_output([*manager, 'show', '-p', 'ControlGroup', '--value', args.unit], text=True).strip()
    if not control or control == '/':
        raise ValueError('Scene unit is not running')
    pids = (Path('/sys/fs/cgroup') / control.lstrip('/') / 'cgroup.procs').read_text().split()
    def matches(pid):
        try:
            cmd = Path(f'/proc/{pid}/cmdline').read_bytes().decode().split(chr(0))
        except FileNotFoundError:
            return False
        return ('tianshu.worker' in cmd and 'scenes' in cmd and '--port' in cmd
                and cmd[cmd.index('--port') + 1] == str(args.port) and '--output' in cmd
                and Path(cmd[cmd.index('--output') + 1]).resolve() == scenes)
    if sum(matches(pid) for pid in pids) != 1:
        raise RuntimeError('Service does not own this exact scene endpoint')
    job = state.get('active_job')
    if job:
        directory = scenes / 'jobs' / job
        record = json.loads((directory / 'job.json').read_text())
        request = json.loads((directory / 'request.json').read_text())
        if record['state'] == 'running' and not recoverable(directory, record, request):
            raise RuntimeError(f'Waiting for a safe checkpoint in {job}')
    config = scenes / '.fleet-root'
    staged = config.with_suffix('.new')
    staged.write_text(str(scenes.parents[2]))
    staged.replace(config)
    subprocess.run([*manager, 'restart', args.unit], check=True)
    until = time.monotonic() + 150
    while time.monotonic() < until:
        try:
            state = json.load(urlopen(url, timeout=3))
            if state.get('shared_scene_queue'):
                print('Active', scenes, 'physical GPU', state['physical_gpu'])
                return
        except (OSError, ValueError):
            pass
        time.sleep(1)
    raise RuntimeError(f'{args.unit} has not completed warmup')


if __name__ == '__main__':
    main()
