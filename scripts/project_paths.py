"""Portable paths. Reading example configuration never authorizes execution."""
from pathlib import Path
import datetime as dt
import json
import os
import re

PROJECT = Path(__file__).resolve().parents[1]
POLICIES = PROJECT / 'policies'
VERSIONS = {'arknights': 'v6.22.0', 'gf2': 'v2.8.4', 'endfield': 'v3.1.0'}

def _explicit_directory(variable):
    value = os.environ.get(variable)
    if value is None:
        return None
    path = Path(value).expanduser()
    if not path.is_absolute() or not path.is_dir():
        raise ValueError(f"{variable} must name an existing absolute directory")
    return path.resolve()


def runtime_root(project=None):
    """Mutable receipts, locks, logs and STOP; code always stays in the checkout."""
    return _explicit_directory("MAA_RUNTIME_ROOT") or ((project or PROJECT) / "scripts")


def local_config_dir(project=None):
    override = _explicit_directory("MAA_CONFIG_DIR")
    if override is not None:
        return override
    project = project or PROJECT
    root = runtime_root(project)
    return (project if root == project / "scripts" else root) / "config.local"


def config_path(name):
    candidate = Path(name)
    if (candidate.is_absolute() or candidate.anchor or ".." in candidate.parts
            or not candidate.parts or "\\" in name or ":" in name):
        raise ValueError("Config name must remain inside its profile directory")
    local = local_config_dir() / candidate
    return local if local.is_file() else PROJECT / 'config.example' / candidate

def settings():
    return json.loads(config_path('runtime.json').read_text(encoding='utf-8-sig'))

def resolve_user_path(value):
    path = Path(value).expanduser()
    return (path if path.is_absolute() else PROJECT/path).resolve()

def install_path(game):
    from maa_source import checkout
    return checkout(game) / "install"

def configured_path(key):
    value = settings().get('paths', {}).get(key)
    if not value:
        raise RuntimeError('Set paths.' + key + ' in config.local/runtime.json')
    return resolve_user_path(value)

def select_transport(game, transport='mumu'):
    if game not in VERSIONS:
        raise ValueError('Unknown game')
    if transport not in ('mumu', 'pc'):
        raise ValueError('Unknown transport')
    if game == 'arknights' and transport != 'mumu':
        raise ValueError('Arknights supports only the MuMu transport')
    return transport


def is_loopback_adb_serial(serial):
    match = re.fullmatch(r'127\.0\.0\.1:([0-9]{1,5})', serial) if isinstance(serial, str) else None
    return bool(match and 1 <= int(match[1]) <= 65535)


def supervised_mumu_handoff(game):
    return f'{game} on MuMu requires supervised guest steps: python scripts/mumu_daily.py plan --game {game}; no Windows client or native adapter was started'


def add_native_transport_argument(parser):
    parser.add_argument('--transport', choices=('mumu', 'pc'), default='mumu',
                        help='PC adapters require explicit --transport pc for execution; default is MuMu')


def require_native_pc(game, transport='mumu'):
    if select_transport(game, transport) != 'pc':
        raise ValueError(supervised_mumu_handoff(game) + '; use --transport pc only when specifically opting in to the Windows route')


def require_execution(game, *, cloud_launch=False):
    """New checkouts cannot replay an already-used game day by default."""
    local = local_config_dir() / 'runtime.json'
    if not local.is_file():
        raise RuntimeError('Initialize and review config.local/runtime.json before execution')
    data = settings()
    activation = data.get('execution', {}).get(game, {})
    launch = activation.get("cloud_launch", {}) if game == "endfield" and cloud_launch else {}
    launch_root = Path(launch.get("runtime_root") or ".")
    allowed_launch = (launch.get("enabled") is True and launch_root.is_absolute()
                      and launch_root.resolve(strict=True) == runtime_root())
    if activation.get('enabled') is not True and not allowed_launch:
        raise RuntimeError('Execution is disabled for ' + game)
    earliest = dt.date.fromisoformat(activation.get('not_before_game_day', ''))
    today = (dt.datetime.now(dt.timezone(dt.timedelta(hours=8))) - dt.timedelta(hours=4)).date()
    if today < earliest:
        raise RuntimeError('Execution is not yet enabled for this game day')
