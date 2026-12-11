"""Install the pinned search-layer font and its notice at image build time."""

from hashlib import sha256
from pathlib import Path
from urllib.request import urlopen

SOURCE = "https://raw.githubusercontent.com/notofonts/noto-cjk/Sans2.004"
FILES = {
    "Sans/Variable/TTF/NotoSansCJKsc-VF.ttf": (
        36144788, "990c807e79c25662a5a9ecf7f971baeb2bf2eab9a559e5ecf15cdfdb8561d21f"
    ),
    "LICENSE": (4301, "6a73f9541c2de74158c0e7cf6b0a58ef774f5a780bf191f2d7ec9cc53efe2bf2"),
}


def fetch(target=Path("/opt/ocrhub-fonts")):
    target.mkdir(exist_ok=True)
    for relative, (size, digest) in FILES.items():
        with urlopen(f"{SOURCE}/{relative}", timeout=60) as response:
            data = response.read(size + 1)
        if len(data) != size or sha256(data).hexdigest() != digest:
            raise ValueError("Search-layer font or notice checksum mismatch")
        (target / Path(relative).name).write_bytes(data)


if __name__ == "__main__":
    fetch()
