"""Measure batch inference and Parquet output in a fresh process per roster size."""

import argparse
import json
import pickle
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import pyarrow as pa
import pyarrow.parquet as pq

from src.config import ROOT, load_config, load_offer_rules
from src.forecast import iter_user_predictions
from src.preprocessing import read_dimensions
from src.storage import write_json


def peak_rss_mib():
    if sys.platform != "win32":
        import resource

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return peak / (1024**2 if sys.platform == "darwin" else 1024)

    import ctypes
    from ctypes.wintypes import BOOL, DWORD, HANDLE

    class Counters(ctypes.Structure):
        _fields_ = [
            ("size", DWORD),
            ("page_faults", DWORD),
            ("peak_working_set", ctypes.c_size_t),
            ("remaining_counters", ctypes.c_size_t * 7),
        ]

    counters = Counters()
    counters.size = ctypes.sizeof(counters)
    get_process = ctypes.windll.kernel32.GetCurrentProcess
    get_process.restype = HANDLE
    get_memory = ctypes.windll.psapi.GetProcessMemoryInfo
    get_memory.argtypes = [HANDLE, ctypes.POINTER(Counters), DWORD]
    get_memory.restype = BOOL
    if not get_memory(get_process(), ctypes.byref(counters), counters.size):
        raise OSError("GetProcessMemoryInfo failed")
    return counters.peak_working_set / 1024**2


def measure(config, clients, batch_size):
    import pandas as pd

    artifacts = ROOT / config["paths"]["artifacts"]
    manifest = json.loads((artifacts / "ml_handoff.json").read_text(encoding="utf-8"))
    with (ROOT / config["paths"]["models"] / f"{manifest['model_id']}.pkl").open("rb") as stream:
        # Only load the locally generated job artifact.
        model = pickle.load(stream)
    segments = pd.read_parquet(artifacts / "segments.parquet").sort_values("user_id")
    _, categories = read_dimensions(ROOT / config["paths"]["raw_data"])
    rules = load_offer_rules(config)
    if clients is None:
        clients = len(segments)
    synthetic = clients != len(segments)
    rows = 0
    with TemporaryDirectory() as directory:
        path = Path(directory) / "benchmark.parquet"
        writer = None
        start = perf_counter()
        try:
            for offset in range(0, clients, len(segments)):
                roster = segments.iloc[: min(clients - offset, len(segments))]
                for frame in iter_user_predictions(
                    model, None, roster, categories, config, rules=rules, batch_size=batch_size
                ):
                    if synthetic:
                        new_ids = roster.user_id.reset_index(drop=True)
                        frame["user_id"] = frame.user_id.map(
                            pd.Series(range(offset + 1, offset + len(new_ids) + 1), index=new_ids)
                        ).astype("int32")
                    table = pa.Table.from_pandas(frame, preserve_index=False)
                    if writer is None:
                        writer = pq.ParquetWriter(path, table.schema, compression="zstd")
                    writer.write_table(table)
                    rows += len(frame)
        finally:
            if writer is not None:
                writer.close()
        seconds = perf_counter() - start
        return {
            "clients": clients,
            "is_synthetic": synthetic,
            "rows": rows,
            "model": model.name,
            "batch_size": batch_size,
            "seconds": seconds,
            "rows_per_second": rows / seconds,
            "peak_rss_mib": peak_rss_mib(),
            "parquet_bytes": path.stat().st_size,
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--clients", type=int)
    parser.add_argument("--batch-size", type=int, default=512)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.clients is not None and args.clients < 1:
        parser.error("--clients must be positive")
    if args.batch_size < 1:
        parser.error("--batch-size must be positive")
    result = measure(load_config(), args.clients, args.batch_size)
    if args.output:
        write_json(args.output, result)
    print(json.dumps(result))
