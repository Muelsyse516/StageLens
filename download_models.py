"""Fetch the three versioned MediaPipe models for StageLens."""

import hashlib
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent / "assets" / "models"
MODELS = {
    "face_landmarker": "64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff",
    "hand_landmarker": "fbc2a30080c3c557093b5ddfc334698132eb341044ccee322ccf8bcf3607cde1",
    "pose_landmarker_lite": "59929e1d1ee95287735ddd833b19cf4ac46d29bc7afddbbf6753c459690d574a",
}


def main():
    ROOT.mkdir(parents=True, exist_ok=True)
    failed = False
    for name, digest in MODELS.items():
        path = ROOT / (name + ".task")
        if path.exists():
            if hashlib.sha256(path.read_bytes()).hexdigest() != digest.lower():
                print("Different model already installed, keeping", path.name)
                failed = True
            continue
        family = name.removesuffix("_lite")
        url = f"https://storage.googleapis.com/mediapipe-models/{family}/{name}/float16/1/{path.name}"
        print("Downloading", path.name, flush=True)
        try:
            with urlopen(url, timeout=15) as response:
                data = response.read(30_000_000)
            if hashlib.sha256(data).hexdigest() != digest.lower():
                raise ValueError("Checksum mismatch")
            with NamedTemporaryFile(dir=ROOT, delete=False) as f:
                f.write(data)
            Path(f.name).replace(path)
        except (OSError, ValueError) as exc:
            print(path.name, exc)
            failed = True
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
