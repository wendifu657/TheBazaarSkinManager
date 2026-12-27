from dataclasses import asdict
from pathlib import Path

from studio_v2 import Studio, save_json

studio = Studio()
slots = {
    key: [asdict(form) for form in studio.scale.slots(target)]
    for key, target in studio.targets.items()
}
save_json(Path("build-metrics.json"), slots)
print(len(slots), len(studio.scale.metrics))
