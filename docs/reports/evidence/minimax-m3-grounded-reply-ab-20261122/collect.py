"""Reuse the original seven-case ledger collector for each comparison."""
import argparse
import sys
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

FOLDER = Path(__file__).resolve().parent
source = FOLDER.parent / "minimax-m3-native-output-ab-20261122" / "collect.py"
spec = spec_from_file_location("native_reply_metrics", source)
metrics = module_from_spec(spec)
spec.loader.exec_module(metrics)
parser = argparse.ArgumentParser()
parser.add_argument("--state", required=True)
parser.add_argument("--cache-control", action="store_true")
args = parser.parse_args()
metrics.FOLDER = FOLDER / "cache-control" if args.cache_control else FOLDER
sys.argv = [str(source), "--state", args.state]
metrics.main()
