# -*- coding: utf-8 -*-
"""构建 NIKKE 元数据：nikke-db 角色清单(l2d.json) + l2d/ 目录列表 → ships/skins/characters/avatars/pinyin。

数据源：
  - 角色清单：nikke-db-vue 仓库 src/utils/json/l2d.json（含 id/英文名/cn 中文名/f 文件名前缀）
  - 可下载目录：GitHub API 列出 l2d/ 下的角色文件夹（分页，2 页 1000）
  - 头像：站点 images/sprite/si_<base>_00_s.png（PNG 内容，存为 .jpg 后缀供前端 avatars/<f>.jpg 拼接）

用法：python tools/fetch_nikke_metadata.py [--no-avatars]
网络失败时回退本地缓存（resources/metadata/l2d.json / l2d_folders.json），不阻断后续索引。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
import json
import re
import sys
import threading
from pathlib import Path
from typing import Callable

import requests

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
MD = ROOT / "resources" / "metadata"
AVATARS = ROOT / "resources" / "avatars"

from core.config import Config  # noqa: E402
from core.network import build_session, resolve_proxy  # noqa: E402
from core.pinyin_index import build_pinyin_index  # noqa: E402

L2D_SOURCES = [
    "https://cdn.jsdelivr.net/gh/nikke-db/nikke-db-vue@main/src/utils/json/l2d.json",
    "https://raw.githubusercontent.com/nikke-db/nikke-db-vue/main/src/utils/json/l2d.json",
]
L2D_DIR_API = "https://api.github.com/repos/Nikke-db/Nikke-db.github.io/contents/l2d"
SPRITE_BASE = "https://nikke-db-legacy.pages.dev/images/sprite"
MANIFEST_CACHE = MD / "l2d.json"
FOLDER_CACHE = MD / "l2d_folders.json"
UPDATE_REPORT_PATH = MD / "update_report.json"
SEEN_HISTORY_PATH = MD / "seen_history.json"


def _configured_proxy() -> str | None:
    try:
        cfg = Config(ROOT / "resources" / "config.json")
        return (cfg.get("proxy") or "").strip() or None
    except Exception:  # noqa: BLE001
        return None


def fetch_json(
    urls: list[str],
    session: requests.Session | None = None,
    timeout: tuple[int, int] = (8, 15),
):
    """依次尝试多个源，全部失败返回 None。"""
    s = session or build_session(_configured_proxy())
    for u in urls:
        try:
            with s.get(u, timeout=timeout) as r:
                if r.status_code == 200 and r.content[:9] != b"<!DOCTYPE":
                    return r.json()
        except Exception:  # noqa: BLE001
            continue
    return None


def fetch_l2d_folders(
    session: requests.Session | None = None,
    timeout: tuple[int, int] = (8, 20),
) -> list[str] | None:
    """GitHub API 分页拉 l2d/ 目录下的角色文件夹名；失败返回 None。"""
    s = session or build_session(_configured_proxy())
    ids: list[str] = []
    for page in (1, 2):
        try:
            with s.get(f"{L2D_DIR_API}?per_page=1000&page={page}", timeout=timeout) as r:
                if r.status_code != 200:
                    break
                page_ids = [e["name"] for e in r.json() if e.get("type") == "dir"]
                if not page_ids:
                    break
                ids.extend(page_ids)
        except Exception:  # noqa: BLE001
            break
    return ids or None


# 官方中文译名补全字典
NIKKE_CN_TRANSLATION = {
    "c104": "德雷克",
    "c250": "量产型 · 红色",
    "c251": "量产型 · 蓝色",
    "c252": "量产型 · 橙色",
    "c253": "量产型 · 绿色",
    "c254": "量产型 · 紫色",
    "c255": "量产型 · 白色",
    "c263": "茵迪维利亚",
    "c350_old": "马斯特 (原型)",
    "c472": "红莲：暗影",
    "c473": "长发公主：纯洁修女",
    "c482": "罗吉 (#000000)",
    "c803": "电次",
    "c804": "早川秋",
    "c853": "亚当",
}


def is_real_nikke(ship_id: str) -> bool:
    """严格判定是否为正统可玩/抽取的妮姬与联动角色（过滤掉所有 NPC、Boss、过场等）。"""
    s = str(ship_id).strip().lower()
    if not s.startswith("c"):
        return False
    if s.startswith("c9"):
        return False
    if any(s.startswith(k) for k in ["cherry", "claymore", "colorless", "coins"]):
        return False
    return True


def display(entry: dict, *keys: str) -> str:
    for k in keys:
        v = (entry or {}).get(k)
        if v:
            return str(v)
    return ""


def base_id_of(entry_id: str, known: set[str]) -> str:
    """皮肤 id（c010_02）归并到基础角色 id（c010）；无基础条目的保持自身。"""
    m = re.match(r"^(.*)_\d+$", entry_id)
    if m and m.group(1) in known:
        return m.group(1)
    return entry_id


def download_avatars(
    ships: list[dict],
    bases: dict[str, str],
    proxy: str | None = None,
    max_workers: int = 8,
    timeout: tuple[int, int] = (6, 10),
) -> int:
    """并发下载各基础角色缺失头像（si_<base>_00_s.png，PNG 内容存 .jpg 后缀）。

    returns: 本次新下载数量。已存在（>0 字节）跳过；站点缺失（HTML 错误页）跳过。
    """
    AVATARS.mkdir(parents=True, exist_ok=True)
    todo: list[tuple[str, Path]] = []
    seen_bases: set[str] = set()
    for ship in ships:
        base = bases.get(ship["name"], "")
        if not base or base in seen_bases:
            continue
        seen_bases.add(base)
        dest = AVATARS / f"{base}.jpg"
        if dest.exists() and dest.stat().st_size > 0:
            continue
        todo.append((base, dest))
    if not todo:
        return 0

    tls = threading.local()

    def _get_session() -> requests.Session:
        sess = getattr(tls, "session", None)
        if sess is None:
            sess = build_session(proxy, pool_size=max(4, max_workers))
            tls.session = sess
        return sess

    def _fetch_one(item: tuple[str, Path]) -> bool:
        base, dest = item
        url = f"{SPRITE_BASE}/si_{base}_00_s.png"
        sess = _get_session()
        for _attempt in range(2):
            try:
                with sess.get(url, timeout=timeout) as r:
                    if r.status_code != 200:
                        return False
                    if r.content[:4] == b"\x89PNG":
                        tmp = dest.with_name(dest.name + ".part")
                        tmp.write_bytes(r.content)
                        tmp.replace(dest)
                        return True
                    # Cloudflare Pages 对缺失文件返回 200 HTML 错误页，无需重试
                    return False
            except Exception:  # noqa: BLE001
                continue
        return False

    downloaded = 0
    with ThreadPoolExecutor(max_workers=max(1, min(max_workers, len(todo)))) as pool:
        futures = [pool.submit(_fetch_one, item) for item in todo]
        for fut in as_completed(futures):
            try:
                if fut.result():
                    downloaded += 1
            except Exception:  # noqa: BLE001
                continue
    return downloaded


def build_metadata(
    no_avatars: bool = False,
    proxy: str | None = None,
    emit: Callable[[str], None] | None = None,
) -> tuple[int, str]:
    """执行完整元数据重建，返回 (exit_code, log_output)。可直接被后端调用而不修改 sys.argv。"""
    lines: list[str] = []

    def _log(msg: str) -> None:
        lines.append(msg)
        if emit is not None:
            try:
                emit(msg)
            except Exception:  # noqa: BLE001
                pass
        else:
            print(msg, flush=True)

    configured_proxy = proxy if proxy is not None else _configured_proxy()
    effective_proxy = resolve_proxy(configured_proxy)
    _log(f"代理: {effective_proxy or '直连'}")
    session = build_session(configured_proxy, pool_size=8)

    MD.mkdir(parents=True, exist_ok=True)
    # 1) 角色清单：联网拉取，失败回退缓存
    l2d = fetch_json(L2D_SOURCES, session=session)
    if l2d is None and MANIFEST_CACHE.exists():
        try:
            l2d = json.loads(MANIFEST_CACHE.read_text(encoding="utf-8"))
            _log("角色清单: 联网失败，已回退本地缓存")
        except Exception:  # noqa: BLE001
            l2d = None
    if l2d is None:
        _log("FAIL 无法获取角色清单（联网失败且无本地缓存）")
        return 1, "\n".join(lines)
    MANIFEST_CACHE.write_text(json.dumps(l2d, ensure_ascii=False), encoding="utf-8")

    # 2) 可下载目录列表：失败时用本地缓存或清单 id（下载器按内容校验兜底）
    folders = fetch_l2d_folders(session=session)
    if folders is None and FOLDER_CACHE.exists():
        try:
            folders = json.loads(FOLDER_CACHE.read_text(encoding="utf-8"))
            _log("l2d 目录列表: 联网失败，已回退本地缓存")
        except Exception:  # noqa: BLE001
            folders = None
    if folders:
        FOLDER_CACHE.write_text(json.dumps(folders, ensure_ascii=False), encoding="utf-8")
        _log(f"l2d 目录列表: {len(folders)} 个")

    # 3) 合并：清单条目 + 目录里有但清单缺名的条目（名字回退 id）
    by_id: dict[str, dict] = {}
    for e in l2d:
        by_id[str(e.get("id"))] = e
    if folders:
        for fid in folders:
            by_id.setdefault(fid, {"id": fid, "name": fid})
    entries = [e for e in by_id.values() if is_real_nikke(str(e.get("id")))]
    known = set(str(e.get("id")) for e in entries)
    _log(f"有效妮姬条目: {len(entries)}（已过滤非角色与NPC）")

    # 4) 归并出基础角色
    ships: list[dict] = []
    ships_by_name: dict[str, dict] = {}
    base_of_entry: dict[str, str] = {}
    for e in entries:
        base = base_id_of(str(e.get("id")), known)
        base_of_entry[str(e.get("id"))] = base
        if base not in ships_by_name:
            nm = NIKKE_CN_TRANSLATION.get(base) or display(e, "cn", "tw", "ko", "jp", "name") or str(e.get("id"))
            ships_by_name[base] = {
                "id": base,
                "name": nm,
                "en": display(e, "name") or nm,
                "costumes": [],
                "sort": len(ships),
            }
            ships.append(ships_by_name[base])
        # 基础角色条目自身的显示名优先
        if str(e.get("id")) == base:
            nm = NIKKE_CN_TRANSLATION.get(base) or display(e, "cn", "tw", "ko", "jp", "name") or str(e.get("id"))
            ships_by_name[base]["name"] = nm
            ships_by_name[base]["en"] = display(e, "name") or nm
        ships_by_name[base]["costumes"].append(str(e.get("id")))

    # 显示名去重：NIKKE 存在多个 id 同名（如 c010/c989/c990/c994 都叫 Rapi/拉毗，
    # 量产型变体），前端按 ship 显示名挂接皮肤，重名会串组——后出现的加 (id) 后缀。
    name_count: dict[str, int] = {}
    for ship in ships:
        name_count[ship["name"]] = name_count.get(ship["name"], 0) + 1
    seen: dict[str, int] = {}
    for ship in ships:
        nm = ship["name"]
        if name_count[nm] <= 1:
            continue
        seen[nm] = seen.get(nm, 0) + 1
        if seen[nm] > 1:
            ship["name"] = f"{nm} ({ship['id']})"
            ship["en"] = f"{ship['en']} ({ship['id']})"

    # 5) skins/characters：每条目一个可下载皮肤（type=spine）
    skins: list[dict] = []
    characters: list[dict] = []
    for idx, e in enumerate(entries):
        eid = str(e.get("id"))
        base = base_of_entry[eid]
        ship = ships_by_name[base]
        nm = NIKKE_CN_TRANSLATION.get(eid) or display(e, "cn", "tw", "ko", "jp", "name") or eid
        skin = {
            "ship": ship["name"],
            "name": nm,
            "painting": eid,
            "bundle": eid,
            "type": "spine",
            "f": str(e.get("f") or ""),
            "sort": idx,
        }
        skins.append(skin)
        characters.append({"id": eid, **skin})

    # 6) 对比旧 skins.json 记录真实新增清单（update_report.json / seen_history.json）
    old_skins: list[dict] = []
    skins_path = MD / "skins.json"
    if skins_path.is_file():
        try:
            old_skins = json.loads(skins_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            old_skins = []
    old_ids = {str(s.get("painting") or s.get("bundle") or "").lower() for s in old_skins if isinstance(s, dict)}
    seen_history: dict[str, str] = {}
    if SEEN_HISTORY_PATH.is_file():
        try:
            raw_seen = json.loads(SEEN_HISTORY_PATH.read_text(encoding="utf-8"))
            if isinstance(raw_seen, dict):
                seen_history = {str(k).lower(): str(v) for k, v in raw_seen.items()}
        except Exception:  # noqa: BLE001
            seen_history = {}
    today = datetime.now().strftime("%Y-%m-%d")
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    added_now: list[dict] = []
    if old_ids:
        for sk in skins:
            pid = str(sk.get("painting") or "").lower()
            if pid and pid not in old_ids:
                seen_history.setdefault(pid, today)
                added_now.append({
                    "ship": sk["ship"],
                    "name": sk["name"],
                    "painting": pid,
                    "date": seen_history[pid],
                })
    if added_now:
        SEEN_HISTORY_PATH.write_text(json.dumps(seen_history, ensure_ascii=False, indent=1), encoding="utf-8")
        UPDATE_REPORT_PATH.write_text(
            json.dumps(
                {
                    "updated_at": now_str,
                    "latest_date": today,
                    "added_count": len(added_now),
                    "added": added_now,
                },
                ensure_ascii=False,
                indent=1,
            ),
            encoding="utf-8",
        )
        _log(f"本次新增: {len(added_now)} 个皮肤")
    elif not UPDATE_REPORT_PATH.is_file():
        UPDATE_REPORT_PATH.write_text(
            json.dumps(
                {
                    "updated_at": now_str,
                    "latest_date": "",
                    "added_count": 0,
                    "added": [],
                },
                ensure_ascii=False,
                indent=1,
            ),
            encoding="utf-8",
        )

    # 7) 先落盘核心元数据，避免头像下载慢时阻塞角色清单更新
    avatars_map = {s["name"]: s["id"] for s in ships}
    (MD / "avatars.json").write_text(
        json.dumps(avatars_map, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    (MD / "ships.json").write_text(json.dumps(ships, ensure_ascii=False, indent=1), encoding="utf-8")
    skins_path.write_text(json.dumps(skins, ensure_ascii=False, indent=1), encoding="utf-8")
    (MD / "characters.json").write_text(json.dumps(characters, ensure_ascii=False, indent=1), encoding="utf-8")
    build_pinyin_index(MD, ships, skins)

    # 8) 头像（可选，并发下载缺失项）
    bases: dict[str, str] = {s["name"]: s["id"] for s in ships}
    if no_avatars:
        _log("跳过头像下载（--no-avatars）")
    else:
        n = download_avatars(ships, bases, proxy=configured_proxy)
        _log(f"头像: 新下载 {n} 个")

    _log(f"ships: {len(ships)} / skins: {len(skins)} / pinyin: ok")
    return 0, "\n".join(lines)


def main() -> int:
    no_avatars = "--no-avatars" in sys.argv[1:]
    rc, _ = build_metadata(no_avatars=no_avatars)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
