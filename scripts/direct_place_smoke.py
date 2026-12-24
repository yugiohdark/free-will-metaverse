"""Real offline build -> XML inspection -> publisher dry-run, using trusted Rojo.

No inference, Roblox requests, upload, stream, payment, or account access.
Temporary output is deleted after successful or failed verification.
"""
import argparse
import json
from pathlib import Path
import tempfile

from elsewhere.place_build import build_place
from elsewhere.place_inspect import inspect_place
from elsewhere.place_publish import Options, run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rojo", type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="direct-place-smoke-") as directory:
        artifact = build_place(root / "examples/direct-place/default.project.json",
                               Path(directory) / "demo.rbxlx", rojo=args.rojo)
        inspection = inspect_place(artifact)
        # 1 is a synthetic placeholder, not an authorized real-world target.
        # Default dry-run is guaranteed not to read credentials or call Roblox.
        receipt = run(Options(file=artifact, place_id="1", published=False))
        assert inspection["embedded_source_properties"] > 0
        assert inspection["instances"] > 0
        assert receipt["network_used"] is False
        assert receipt["roblox_verified"] is False
        assert receipt["bytes"] == inspection["bytes"]
        print(json.dumps({
            "real_rojo_build": "passed", "xml_inspection": inspection,
            "publisher": receipt, "gameplay_tested": False,
            "live_platform_calls": 0, "paid_model_calls": 0,
            "source": "synthetic repository example; not autonomous model output",
        }, indent=2))


if __name__ == "__main__":
    main()
