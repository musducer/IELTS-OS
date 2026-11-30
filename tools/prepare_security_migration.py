"""Offline CLI wrapper for the Vercel-importable security projection core."""
import argparse
import json
from pathlib import Path
import sys

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from api.security_projection import build_plan


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', required=True)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    target = Path(args.output)
    if target.exists(): parser.error('Output exists; never overwrite a previous plan/backup')
    plan = build_plan(json.loads(Path(args.input).read_text(encoding='utf-8')))
    target.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'counts': plan['counts'], 'planSha256': plan['planSha256'], 'cloudWrites': 0, 'deletes': 0}))


if __name__ == '__main__': main()
