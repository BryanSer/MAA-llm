"""Initialize local settings or fetch the pinned game automation source."""
import argparse
import json
from maa_source import PINS, main as source_main
from project_paths import PROJECT, local_config_dir


def initialize():
    local = local_config_dir(PROJECT)
    local.mkdir(exist_ok=True)
    created = []
    for source in sorted((PROJECT/'config.example').glob('*.json')):
        target = local/source.name
        if target.exists():
            continue
        with target.open('xb') as out:
            out.write(source.read_bytes())
        created.append(target.name)
    return {'created': created, 'execution_enabled': False}

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['init', 'download'])
    parser.add_argument('--game', choices=PINS)
    parser.add_argument('--execute', action='store_true')
    args = parser.parse_args(argv)
    if args.action == 'download' and not args.game:
        parser.error('download requires --game')
    if args.action == 'download':
        return source_main(['fetch' if args.execute else 'plan', '--game', args.game])
    result = initialize() if args.execute else {'mode': 'plan_only', 'action': 'init'}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0

if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({'status': 'blocked', 'error': str(exc)}))
        raise SystemExit(2)
