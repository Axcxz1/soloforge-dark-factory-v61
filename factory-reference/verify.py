"""Read-only entry checks and a small, separate, synthetic receipt exercise."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import tempfile

HERE = Path(__file__).resolve().parent


def insist(ok, msg):
    if not ok:
        raise ValueError(msg)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def load(root, name, expected):
    p = root / name
    insist(p.is_file() and not p.is_symlink() and p.resolve().is_relative_to(root), "Missing or unsafe path " + name)
    raw = p.read_bytes()
    insist(sha(raw) == expected, "Bytes differ in " + name)
    return raw


def inspect_kit():
    seen = set()
    for line in (HERE / "SHA256SUMS.txt").read_text(encoding="ascii").splitlines():
        h, name = line.split("  ", 1)
        insist(name not in seen, "Duplicate manifest path")
        seen.add(name)
        load(HERE, name, h)
    needed = {p.relative_to(HERE).as_posix() for p in HERE.rglob("*") if p.is_file()
              and "__pycache__" not in p.parts and p != HERE / "SHA256SUMS.txt"}
    insist(needed == seen, "Unlisted or missing reference files")
    catalogue = json.loads((HERE / "catalogue.json").read_bytes())
    grants = {role: {tool["name"] for tool in tools} for role, tools in catalogue.items()}
    insist(set(grants) == {"planner", "builder", "checker"} and len(set.union(*grants.values())) == 16,
           "Unexpected tool set")
    for name, role in [("sf_commit", "builder"), ("sf_write", "builder"), ("sf_verify", "checker"),
                       ("sf_retest", "checker"), ("sf_accept", "planner")]:
        insist([r for r in grants if name in grants[r]] == [role], "Unexpected role for " + name)
    print("Reference file hashes match. Three role lists, 16 distinct tools.")


def inspect_entry(root):
    root = root.resolve()
    pins = json.loads((HERE / "pins.json").read_bytes())
    room_names = {p.name for p in root.iterdir() if p.name.lower().startswith("room") and p.suffix.lower() == ".json"}
    insist(room_names == set(pins["rooms"]), "Use the four original numbered exports only")
    mandate_names = {p.relative_to(root).as_posix() for p in (root / "mandates").rglob("*") if p.is_file()}
    insist(mandate_names == set(pins["single_files"]) - {"usage.json"}, "Unexpected mandate files")
    inspect_records(pins, lambda name, expected: load(root, name, expected))


def inspect_records(pins, read_file):
    """Check recorded bytes, per-seat events and the usage total after the layout check."""
    for name, h in pins["single_files"].items():
        raw = read_file(name, h)
        insist(sha(raw) == h, "Unexpected evidence bytes in " + name)
        if name == "usage.json":
            usage = json.loads(raw)
            total = sum(row[part] for row in usage["models"].values()
                        for part in ("input", "cache_read", "cache_write", "output"))
            insist(usage["sessions"] == pins["sessions"] and total == pins["total"], "Usage mismatch")
    checks = {
        3: [(254, "SF Checker", "probe-855b859f1177"), (331, "SF Builder", "b1dd63f191"),
            (373, "SF Checker", "sf_retest"), (432, "SF Checker", "probe-b52ba47cba23", "6.612"),
            (494, "SF Checker", "sf_probe"), (501, "SF Planner", "sf_accept")],
        4: [(368, "SF Checker", "probe-70de657d4247"), (456, "SF Builder", "b46b5ec98a"),
            (503, "SF Checker", "sf_retest"), (556, "SF Checker", "probe-63112b6b0853", "6.799", "probe-70330af2ce9a"),
            (636, "SF Builder", "302ec8ea29"), (693, "SF Checker", "sf_retest"), (695, "SF Checker", "sf_retest"),
            (742, "SF Checker", "probe-dd30e1b780c1", "5.819", "probe-69ee129e73e1", "6.770"),
            (772, "SF Planner", "sf_accept")]}
    ids = set()
    for i in range(1, 5):
        name = f"room-{i}.json"
        pin = pins["rooms"][name]
        raw = read_file(name, pin["sha256"])
        insist(sha(raw) == pin["sha256"], "Unexpected export bytes in " + name)
        events = json.loads(raw)["messages"]
        insist(len(raw) == pin["size"] and len(events) == pin["events"], name)
        for event in events:
            insist(event["id"] not in ids, "Duplicate event")
            ids.add(event["id"])
        for n, seat, *terms in checks.get(i, []):
            m = events[n - 1]
            insist(m["senderName"] == seat and all(t in m["content"] for t in terms), f"{name} #{n}")
    print(f"Four room files, {len(ids)} distinct events, three mandates and the usage report match.")
    print("This confirms recorded references only. It does not run a service or reproduce elapsed times.")


def exercise(scratch):
    sys.path.insert(0, str(HERE))
    from factory import analysis, desktop_meter, witness
    with tempfile.TemporaryDirectory(dir=scratch) as folder:
        result = witness.exercise(Path(folder))
    insist(result["original_steps_replayed"] and result["unmatched_pair_blocked"], "Synthetic fixture failed")
    original = desktop_meter.reading(dict(totalTokens=15, inputTokens=12, cachedInputTokens=7, outputTokens=3))
    recalculated = analysis.count_tokens(dict(total_tokens=15, input_tokens=12, cached_input_tokens=7, output_tokens=3))
    insist(original == (5, 7, 3) and recalculated == dict(input=5, cache_read=7, cache_write=0, output=3),
           "Invalid synthetic recount")
    insist(desktop_meter.room_ceiling(4) == 51_000_000, "Unexpected four-room limit")
    print("Synthetic exercise passed. An unrelated pass was blocked, linked steps cleared only the repaired revision,")
    print("mismatched comparisons were excluded and cached inputs counted once.")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--entry", type=Path, help="Read original room, mandate and usage files from this local checkout.")
    p.add_argument("--exercise", action="store_true", help="Use synthetic data in a disposable directory.")
    p.add_argument("--scratch", type=Path, help="Existing temporary parent outside the entry for the exercise.")
    args = p.parse_args()
    inspect_kit()
    if args.entry:
        inspect_entry(args.entry)
    if args.exercise:
        if args.scratch and args.entry:
            insist(not args.scratch.resolve().is_relative_to(args.entry.resolve()), "Use scratch outside the entry")
        exercise(args.scratch)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, IndexError) as e:
        sys.exit(f"Verification stopped: {e}")
