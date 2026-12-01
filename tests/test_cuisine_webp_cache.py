from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
from PIL import Image

from picorganize.cuisine_publisher import optimize_image_to_webp_cache, upload_image_to_cuisine


def test_optimize_image_to_webp_cache_resizes_and_caches(tmp_path: Path) -> None:
    src = tmp_path / "sample_big.jpg"
    rng = np.random.default_rng(42)
    arr = rng.integers(0, 255, size=(2000, 3000, 3), dtype=np.uint8)
    Image.fromarray(arr, mode="RGB").save(src, format="JPEG", quality=95)

    cache_dir = tmp_path / ".webp_cache"
    webp_path, st1 = optimize_image_to_webp_cache(src, cache_dir=cache_dir, max_side=1200)
    assert webp_path.exists()
    assert webp_path.suffix == ".webp"
    assert st1["cache_hit"] is False
    assert st1["webp_bytes"] < st1["orig_bytes"]

    with Image.open(webp_path) as out_im:
        assert max(out_im.size) == 1200

    webp_path2, st2 = optimize_image_to_webp_cache(src, cache_dir=cache_dir, max_side=1200)
    assert webp_path2 == webp_path
    assert st2["cache_hit"] is True


def test_upload_image_to_cuisine_uses_webp_cache(tmp_path: Path, monkeypatch) -> None:
    src = tmp_path / "cover.jpg"
    Image.new("RGB", (1800, 1200), color=(210, 140, 80)).save(src, format="JPEG", quality=92)

    captured: dict = {}

    def fake_post(url, headers=None, files=None, timeout=60):
        captured["url"] = url
        captured["filename"] = files["file"][0]
        captured["mime"] = files["file"][2]
        resp = MagicMock()
        resp.raise_for_status = MagicMock()
        resp.json.return_value = {"url": "https://cdn.example.com/cover_1200px.webp"}
        return resp

    monkeypatch.setattr("picorganize.cuisine_publisher.requests.post", fake_post)
    stats: dict = {}
    cdn_url = upload_image_to_cuisine("https://api.example.com", "secret", src, stats_out=stats)

    assert cdn_url == "https://cdn.example.com/cover_1200px.webp"
    assert captured["filename"].endswith("_1200px.webp")
    assert captured["mime"] == "image/webp"
    assert stats["orig_total_bytes"] > stats["webp_total_bytes"] > 0
