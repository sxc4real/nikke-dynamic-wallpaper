# -*- coding: utf-8 -*-
"""从 GameKee NIKKE 数据库同步官方大厅背景（2048×2048 原生 RGBA PNG）。

数据源：
  https://www.gamekee.com/api/games/manual-8e2a03f183644e5f8d4ee22d/catalogs/lobby-backgrounds/generic/items
  （国内 CDN 直连，对应页面 https://www.gamekee.com/nikke/database/jeix0f）

策略：
  1. 先用 CDN 缩略图 (?imageView2/2/w/64) 计算感知哈希 (dHash)，与本地 resources/background/
     现有背景逐一比对；
  2. 命中本地已有图（hamming <= 6）的仅写入 resources/metadata/background_names.json
     补充官方中文显示名，不重复下载；
  3. 真正全新的背景按 ASCII 安全文件名 gk_<id:03d>.png 并发下载到 resources/background/
     （.part 临时文件 + PNG 魔数/解码校验 + os.replace 原子落位），并自动生成 webp 缩略图。

用法：
  python tools/sync_gamekee_backgrounds.py            # 增量同步全部缺失官方背景
  python tools/sync_gamekee_backgrounds.py --dry-run  # 仅探测并统计，不下载
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import io
import json
import os
import sys
import threading
import time
from pathlib import Path

import requests
from PIL import Image

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.backgrounds import ensure_thumbnail  # noqa: E402

BG_DIR = ROOT / "resources" / "background"
MD_DIR = ROOT / "resources" / "metadata"
NAMES_PATH = MD_DIR / "background_names.json"

API_URL = (
    "https://www.gamekee.com/api/games/manual-8e2a03f183644e5f8d4ee22d"
    "/catalogs/lobby-backgrounds/generic/items"
)
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Referer": "https://www.gamekee.com/nikke/database/jeix0f",
    "game-alias": "nikke",
}
DHASH_THRESHOLD = 6


def _dhash(img: Image.Image, hash_size: int = 8) -> int:
    g = img.convert("L").resize((hash_size + 1, hash_size), Image.Resampling.LANCZOS)
    px = list(g.get_flattened_data() if hasattr(g, "get_flattened_data") else g.getdata())
    bits = 0
    for r in range(hash_size):
        row = r * (hash_size + 1)
        for c in range(hash_size):
            bits = (bits << 1) | (1 if px[row + c] > px[row + c + 1] else 0)
    return bits


def _ham(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def _make_direct_session() -> requests.Session:
    s = requests.Session()
    s.trust_env = False  # GameKee 为国内 CDN，直连更快且避免代理波动
    s.headers.update(HEADERS)
    return s


def _load_existing_names() -> dict[str, str]:
    if not NAMES_PATH.is_file():
        return {}
    try:
        data = json.loads(NAMES_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {str(k): str(v) for k, v in data.items() if v}
    except Exception:  # noqa: BLE001
        pass
    return {}


def _save_names(names: dict[str, str]) -> None:
    MD_DIR.mkdir(parents=True, exist_ok=True)
    tmp = NAMES_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(dict(sorted(names.items())), ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, NAMES_PATH)


def _index_local_hashes(bg_dir: Path) -> dict[str, int]:
    """仅索引非 gk_ 开头的本地官方背景的感知哈希（gk_<id> 已可直接按 id 去重）。"""
    out: dict[str, int] = {}
    if not bg_dir.is_dir():
        return out
    for p in sorted(bg_dir.glob("*.png")):
        if p.name.startswith("gk_"):
            continue
        try:
            with Image.open(p) as im:
                out[p.name] = _dhash(im)
        except Exception:  # noqa: BLE001
            continue
    return out


def _download_png(session: requests.Session, url: str, dest: Path, retries: int = 3) -> tuple[bool, int]:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    for attempt in range(retries):
        try:
            with session.get(url, timeout=(10, 45), stream=True) as r:
                if r.status_code != 200:
                    return False, 0
                with open(part, "wb") as f:
                    for chunk in r.iter_content(1 << 16):
                        if chunk:
                            f.write(chunk)
            with open(part, "rb") as f:
                head = f.read(8)
            if head[:4] != b"\x89PNG":
                part.unlink(missing_ok=True)
                return False, 0
            # 验证可完整解码
            with Image.open(part) as im:
                im.load()
            size = part.stat().st_size
            os.replace(part, dest)
            return True, size
        except Exception:  # noqa: BLE001
            part.unlink(missing_ok=True)
            if attempt + 1 < retries:
                time.sleep(1 + attempt)
    return False, 0


def sync_backgrounds(dry_run: bool = False, emit=None) -> dict:
    """增量/全量同步 GameKee 官方大厅背景，返回结构化结果 dict。

    - resources/background/ 为空时自动全量下载全部 242 张原生 PNG（跳过无意义的缩略图指纹比对）；
    - 已有背景时自动按 gk_<id>.png 与 dHash 感知哈希去重，仅下载新增背景。
    """
    def _log(msg: str) -> None:
        if emit is not None:
            try:
                emit(msg)
            except Exception:  # noqa: BLE001
                pass
        else:
            print(msg, flush=True)

    BG_DIR.mkdir(parents=True, exist_ok=True)
    session = _make_direct_session()
    t0 = time.time()

    _log("拉取 GameKee 官方大厅背景清单...")
    r = session.get(API_URL, timeout=(10, 20))
    r.raise_for_status()
    items = r.json().get("items") or []
    items.sort(key=lambda x: int(x.get("id") or 0))
    _log(f"清单总数: {len(items)}")

    names = _load_existing_names()
    local_hashes = _index_local_hashes(BG_DIR)
    _log(f"本地非 gk_ 背景数: {len(local_hashes)}")

    tls = threading.local()

    def _tls_sess() -> requests.Session:
        sess = getattr(tls, "s", None)
        if sess is None:
            sess = _make_direct_session()
            tls.s = sess
        return sess

    to_check: list[dict] = []
    already_gk = 0
    for it in items:
        bid = int(it.get("id") or 0)
        fname = f"gk_{bid:03d}.png"
        cn_name = str(it.get("name") or "").strip()
        if (BG_DIR / fname).is_file() and (BG_DIR / fname).stat().st_size > 0:
            if cn_name:
                names[fname] = cn_name
            already_gk += 1
        else:
            to_check.append(it)

    matched = 0
    to_download: list[dict] = []
    if to_check and local_hashes:
        _log(f"比对候选 {len(to_check)} 张（已同步 gk_ {already_gk} 张）...")

        def _check_one(it: dict) -> tuple[dict, str | None, int]:
            u = str(it.get("image") or "") + "?imageView2/2/w/64"
            try:
                rr = _tls_sess().get(u, timeout=(8, 15))
                if rr.status_code == 200:
                    im = Image.open(io.BytesIO(rr.content))
                    h = _dhash(im)
                    best_nm, best_d = None, 999
                    for nm, lh in local_hashes.items():
                        d = _ham(h, lh)
                        if d < best_d:
                            best_d = d
                            best_nm = nm
                    return it, best_nm, best_d
            except Exception:  # noqa: BLE001
                pass
            return it, None, 999

        with ThreadPoolExecutor(max_workers=12) as pool:
            for it, best_nm, best_d in pool.map(_check_one, to_check):
                cn_name = str(it.get("name") or "").strip()
                if best_nm and best_d <= DHASH_THRESHOLD:
                    if cn_name:
                        names[best_nm] = cn_name
                    matched += 1
                else:
                    to_download.append(it)
    else:
        # 空库模式：直接全量下载，省去缩略图指纹比对请求
        to_download = list(to_check)

    _log(f"去重统计: 已存在 gk_={already_gk}, 指纹匹配旧图={matched}, 待下载新图={len(to_download)}")

    def _official_count() -> int:
        return sum(1 for p in BG_DIR.iterdir() if p.is_file() and p.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".bmp"})

    if dry_run or not to_download:
        _save_names(names)
        if dry_run:
            _log("dry-run 模式结束，仅更新了已匹配背景的中文名映射。")
        else:
            _log("没有需要下载的新背景。")
        return {
            "ok": True,
            "dry_run": dry_run,
            "total_remote": len(items),
            "already_gk": already_gk,
            "matched_existing": matched,
            "to_download": len(to_download),
            "downloaded": 0,
            "failed": 0,
            "failed_items": [],
            "bytes": 0,
            "names_total": len(names),
            "official_total": _official_count(),
            "elapsed": round(time.time() - t0, 1),
        }

    ok_count = 0
    fail_list: list[str] = []
    total_bytes = 0

    def _dl_one(it: dict) -> tuple[bool, int, str, str]:
        bid = int(it.get("id") or 0)
        fname = f"gk_{bid:03d}.png"
        cn_name = str(it.get("name") or "").strip()
        dest = BG_DIR / fname
        ok, sz = _download_png(_tls_sess(), str(it.get("image") or ""), dest)
        if ok:
            ensure_thumbnail(BG_DIR, fname)
        return ok, sz, fname, cn_name

    with ThreadPoolExecutor(max_workers=6) as pool:
        futs = [pool.submit(_dl_one, it) for it in to_download]
        for idx, fut in enumerate(as_completed(futs), start=1):
            ok, sz, fname, cn_name = fut.result()
            if ok:
                ok_count += 1
                total_bytes += sz
                if cn_name:
                    names[fname] = cn_name
                if idx % 5 == 0 or idx == len(to_download):
                    _log(
                        f"进度 [{idx}/{len(to_download)}] 成功={ok_count} "
                        f"已下载={total_bytes / 1048576:.1f}MB"
                    )
            else:
                fail_list.append(f"{fname}:{cn_name}")
                _log(f"FAIL {fname} ({cn_name})")

    _save_names(names)
    elapsed = round(time.time() - t0, 1)
    _log(
        f"完成: 新下载 {ok_count}/{len(to_download)} 张 ({total_bytes / 1048576:.1f}MB), "
        f"中文名映射共 {len(names)} 条, 耗时 {elapsed}s"
    )
    return {
        "ok": len(fail_list) == 0,
        "total_remote": len(items),
        "already_gk": already_gk,
        "matched_existing": matched,
        "to_download": len(to_download),
        "downloaded": ok_count,
        "failed": len(fail_list),
        "failed_items": fail_list[:20],
        "bytes": total_bytes,
        "names_total": len(names),
        "official_total": _official_count(),
        "elapsed": elapsed,
    }


def main() -> int:
    dry_run = "--dry-run" in sys.argv[1:]
    res = sync_backgrounds(dry_run=dry_run)
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
