"""將 picOrganize 的照片與文案推送至小灶私廚 (NEW_JWKL_CUISINE) 社群文章草稿匣。"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import requests

from .captions import load_captions
from .config import AppConfig
from .imaging import open_image
from .manifest import Trip


def _load_cuisine_env(root: Path | None = None) -> tuple[str, str]:
    """依序從環境變數或專案 .env 載入小灶私廚後端網址與 API Key。"""
    base = os.getenv("CUISINE_API_BASE", "").strip()
    key = os.getenv("CUISINE_API_KEY", "").strip()

    env_path = (root or Path.cwd()) / ".env"
    if (not base or not key) and env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k == "CUISINE_API_BASE" and not base:
                base = v
            elif k == "CUISINE_API_KEY" and not key:
                key = v

    return (
        (base or "https://cuisine-backend-382473631041.asia-east1.run.app").rstrip("/"),
        key,
    )


def optimize_image_to_webp_cache(
    image_path: Path,
    cache_dir: Path | None = None,
    max_side: int = 1200,
    quality: int = 82,
) -> tuple[Path, dict[str, Any]]:
    """將原圖轉為最長邊 1200px 的最佳化 WebP 縮圖並寫入快取（若未異動則直接命中快取）。"""
    orig_bytes = image_path.stat().st_size
    target_dir = cache_dir or (image_path.parent / ".webp_cache")
    target_dir.mkdir(parents=True, exist_ok=True)
    cached_path = target_dir / f"{image_path.stem}_{max_side}px.webp"

    if cached_path.exists() and cached_path.stat().st_mtime >= image_path.stat().st_mtime:
        return cached_path, {
            "orig_bytes": orig_bytes,
            "webp_bytes": cached_path.stat().st_size,
            "cache_hit": True,
        }

    im = open_image(image_path, max_side=max_side)
    im.save(cached_path, format="WEBP", quality=quality, method=6)
    return cached_path, {
        "orig_bytes": orig_bytes,
        "webp_bytes": cached_path.stat().st_size,
        "cache_hit": False,
    }


def upload_image_to_cuisine(
    api_base: str,
    api_key: str,
    image_path: Path,
    cache_dir: Path | None = None,
    optimize_webp: bool = True,
    stats_out: dict[str, Any] | None = None,
) -> str:
    """上傳單張圖片至小灶私廚後端 (/api/v1/upload)，預設自動轉為 1200px WebP 快取後上傳。"""
    upload_path = image_path
    mime_type = "image/webp" if image_path.suffix.lower() == ".webp" else "image/jpeg"

    if optimize_webp:
        try:
            upload_path, st = optimize_image_to_webp_cache(image_path, cache_dir=cache_dir)
            mime_type = "image/webp"
            if stats_out is not None:
                stats_out["orig_total_bytes"] = stats_out.get("orig_total_bytes", 0) + st["orig_bytes"]
                stats_out["webp_total_bytes"] = stats_out.get("webp_total_bytes", 0) + st["webp_bytes"]
                if st["cache_hit"]:
                    stats_out["cache_hits"] = stats_out.get("cache_hits", 0) + 1
        except Exception:
            upload_path = image_path

    url = f"{api_base}/api/v1/upload"
    with upload_path.open("rb") as fh:
        resp = requests.post(
            url,
            headers={"X-API-KEY": api_key},
            files={"file": (upload_path.name, fh, mime_type)},
            timeout=60,
        )
    resp.raise_for_status()
    data = resp.json()
    if not data.get("url"):
        raise RuntimeError(f"小灶圖片上傳回應缺少 url：{data}")
    return str(data["url"])


def _split_title_and_body(raw_text: str, fallback_title: str) -> tuple[str, str]:
    """從貼文內文抽出首行作為標題，其餘保留為 Markdown 內文。"""
    lines = [ln.rstrip() for ln in raw_text.strip().splitlines()]
    non_empty = [ln for ln in lines if ln.strip()]
    if not non_empty:
        return fallback_title, ""
    first = non_empty[0].strip().lstrip("#").strip()
    if len(first) <= 45 and len(non_empty) >= 2:
        idx = lines.index(non_empty[0])
        body = "\n".join(lines[idx + 1 :]).strip()
        return first, body or raw_text.strip()
    return fallback_title, raw_text.strip()


def publish_trip_to_cuisine(
    trip: Trip,
    cfg: AppConfig,
    platform: str = "fb",
    variant: str | None = None,
    title: str | None = None,
    category: str = "STORY",
    tags: str | None = None,
    publish_now: bool = False,
    max_extra_images: int = 4,
    dry_run: bool = False,
    root: Path | None = None,
) -> dict[str, Any]:
    """將指定旅程已排序的照片與選定文案推送至小灶私廚後台（預設 DRAFT 草稿供審閱）。"""
    resolved_root = root or trip.dir.parent.parent
    api_base, api_key = _load_cuisine_env(resolved_root)
    if not api_key:
        raise RuntimeError("尚未設定 CUISINE_API_KEY（請於 picOrganize/.env 或環境變數補上）。")

    ready_dir = trip.ready / platform
    photos = sorted(
        [p for p in ready_dir.iterdir() if p.is_file() and p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")]
    ) if ready_dir.exists() else []

    caps = load_captions(trip)
    ver_id = variant or caps.get("active_variant") or "v1"
    variants = caps.get("variants") or {}
    v_data = variants.get(ver_id) or (next(iter(variants.values())) if variants else {})
    raw_caption = str(v_data.get(platform) or v_data.get("fb") or v_data.get("ig") or "").strip()

    if not raw_caption and not photos:
        raise RuntimeError("找不到可用的文案或匯出照片，請先執行 `pic review` 或 `pic publish`。")

    resolved_title, body_md = _split_title_and_body(raw_caption, title or trip.name)
    if title:
        resolved_title = title.strip()

    if dry_run:
        return {
            "dry_run": True,
            "api_base": api_base,
            "title": resolved_title,
            "category": category,
            "status": "PUBLISHED" if publish_now else "DRAFT",
            "photo_count": len(photos),
            "preview": body_md[:120],
        }

    cover_url = ""
    extra_urls: list[str] = []
    webp_stats: dict[str, Any] = {"orig_total_bytes": 0, "webp_total_bytes": 0, "cache_hits": 0}
    cache_dir = trip.ready / ".webp_cache"
    if photos:
        cover_url = upload_image_to_cuisine(api_base, api_key, photos[0], cache_dir=cache_dir, stats_out=webp_stats)
        for extra_photo in photos[1 : 1 + max_extra_images]:
            extra_urls.append(upload_image_to_cuisine(api_base, api_key, extra_photo, cache_dir=cache_dir, stats_out=webp_stats))

    if extra_urls:
        gallery_md = "\n\n".join(f"![{trip.name}]({u})" for u in extra_urls)
        body_md = f"{body_md}\n\n{gallery_md}".strip()

    payload = {
        "title": resolved_title,
        "content": body_md or resolved_title,
        "category": category.upper(),
        "coverImageUrl": cover_url or None,
        "tags": tags or f"小灶日常,{trip.name}",
        "status": "PUBLISHED" if publish_now else "DRAFT",
    }

    resp = requests.post(
        f"{api_base}/api/v1/posts",
        headers={"X-API-KEY": api_key, "Content-Type": "application/json"},
        json=payload,
        timeout=30,
    )
    resp.raise_for_status()
    created = resp.json()
    orig_b = webp_stats["orig_total_bytes"]
    webp_b = webp_stats["webp_total_bytes"]
    saved_pct = round(((orig_b - webp_b) / orig_b) * 100, 1) if orig_b > 0 else 0.0
    return {
        "post_id": created.get("id"),
        "title": created.get("title"),
        "status": created.get("status"),
        "cover_url": cover_url,
        "uploaded_photos": (1 if cover_url else 0) + len(extra_urls),
        "orig_total_bytes": orig_b,
        "webp_total_bytes": webp_b,
        "saved_percent": saved_pct,
        "cache_hits": webp_stats["cache_hits"],
    }
