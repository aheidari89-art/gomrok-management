"""Print the base images used by Dockerfiles and compose as a GitHub Actions matrix."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def base_images():
    images = []
    dockerfiles = sorted({p for folder in (ROOT, ROOT / "backend", ROOT / "deployment")
                          for p in folder.glob("Dockerfile*")})
    for dockerfile in dockerfiles:
        for line in dockerfile.read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if parts and parts[0].upper() == "FROM" and len(parts) > 1:
                image = parts[1]
                if not image.startswith("$") and image not in images:
                    images.append(image)
    compose = ROOT / "deployment" / "docker-compose.yml"
    for line in compose.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith("image:"):
            image = stripped.split(":", 1)[1].strip()
            if image and "${" not in image and image not in images:
                images.append(image)
    return images


if __name__ == "__main__":
    print("images=" + json.dumps(base_images()))
