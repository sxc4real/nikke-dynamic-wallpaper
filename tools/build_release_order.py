# -*- coding: utf-8 -*-
"""生成 NIKKE 角色与皮肤的「最新更新」排序索引 resources/metadata/release_order.json。

排序依据（全部取自真实元数据，不编造历史上线日期）：
1. resources/metadata/update_report.json：最近一次联网更新新增的皮肤（置顶，带真实收录日期）
2. resources/metadata/seen_history.json：本地历次更新捕获的真实新增日期（YYYY-MM-DD）
3. NIKKE 官方 ID 编号规律（主编号 c010..c872 越大越新，同角色皮肤后缀 _03 > _02 > _01 > _00；
   国服特供 c800x 与事件小人 ce009_* 单独归组，避免压过常规新角色）
4. skins.json / ships.json 的原始顺序 sort 兜底

用法：python tools/build_release_order.py
"""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

ROOT = Path(__file__).resolve().parents[1]
MD = ROOT / "resources" / "metadata"
OUT = MD / "release_order.json"
REPORT_PATH = MD / "update_report.json"
SEEN_PATH = MD / "seen_history.json"

C_ID_RE = re.compile(r"^c(\d+)(?:_(\d+))?$", re.I)


def _read_json(path: Path, default):
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


def _date_num(date_str: str) -> int:
    try:
        return int(str(date_str or "").replace("-", "")[:8])
    except Exception:  # noqa: BLE001
        return 0


def _id_tier_and_num(painting: str) -> tuple[int, int, int]:
    """返回 (梯队, 主编号, 皮肤后缀)：梯队越大越靠前。

    - 常规角色 / 联动 c001..c999 -> tier=2
    - 国服/特殊高编号 c1000+     -> tier=1
    - 事件/其他 id (ce009_*)     -> tier=0
    """
    m = C_ID_RE.match(str(painting or "").strip())
    if not m:
        return (0, 0, 0)
    main_num = int(m.group(1))
    sub_num = int(m.group(2) or 0)
    if main_num < 1000:
        return (2, main_num, sub_num)
    return (1, main_num, sub_num)


def main() -> int:
    skins = _read_json(MD / "skins.json", [])
    ships = _read_json(MD / "ships.json", [])
    report = _read_json(REPORT_PATH, {})
    seen = _read_json(SEEN_PATH, {})
    if not isinstance(seen, dict):
        seen = {}

    added_items = report.get("added") if isinstance(report, dict) else []
    if not isinstance(added_items, list):
        added_items = []
    latest_added_ids: set[str] = set()
    for it in added_items:
        if isinstance(it, dict):
            pid = str(it.get("painting") or it.get("id") or "").strip().lower()
            if pid:
                latest_added_ids.add(pid)
                if it.get("date") and pid not in seen:
                    seen[pid] = str(it["date"])

    all_dates = sorted({str(v) for v in seen.values() if v and re.match(r"^\d{4}-\d{2}-\d{2}", str(v))})
    latest_version = str((report or {}).get("latest_date") or (all_dates[-1] if all_dates else ""))

    # 排序分计算：保证严格可比较整数
    # [is_recent_added (0/1)] * 1e14 + [date_num] * 1e6 + [tier] * 1e5 + [main_num] * 100 + [sub_num]
    # 无真实日期的条目 date_num 为 0，按真实 ID 规律倒序
    skins_order: dict[str, int] = {}
    skins_date: dict[str, str] = {}
    ships_order: dict[str, int] = {}
    ships_date: dict[str, str] = {}
    recent_added: list[dict] = []
    seen_recent: set[str] = set()

    for sk in skins:
        if not isinstance(sk, dict):
            continue
        p = str(sk.get("painting") or sk.get("bundle") or "").strip().lower()
        if not p:
            continue
        sort_val = int(sk.get("sort") or 0)
        d_str = str(seen.get(p) or "")
        d_num = _date_num(d_str)
        tier, main_num, sub_num = _id_tier_and_num(p)
        is_latest = 1 if p in latest_added_ids else 0
        id_score = tier * 1000000 + main_num * 100 + min(sub_num, 99)
        score = is_latest * 10_000_000_000_000 + d_num * 10_000_000 + id_score
        if score == 0:
            score = sort_val
        skins_order[p] = score
        if d_str:
            skins_date[p] = d_str[:10]

        ship_name = str(sk.get("ship") or "").strip()
        if ship_name:
            if score > ships_order.get(ship_name, -1):
                ships_order[ship_name] = score
            if d_str and d_str[:10] > ships_date.get(ship_name, ""):
                ships_date[ship_name] = d_str[:10]

        if is_latest and p not in seen_recent:
            seen_recent.add(p)
            recent_added.append({
                "ship": ship_name,
                "name": str(sk.get("name") or ""),
                "painting": p,
                "date": d_str[:10] if d_str else latest_version,
                "sort": sort_val,
            })

    for sh in ships:
        if not isinstance(sh, dict):
            continue
        nm = str(sh.get("name") or "").strip()
        if nm and nm not in ships_order:
            tier, main_num, sub_num = _id_tier_and_num(str(sh.get("id") or ""))
            ships_order[nm] = tier * 1000000 + main_num * 100 + min(sub_num, 99) or int(sh.get("sort") or 0)

    recent_added.sort(key=lambda x: (x.get("date") or "", skins_order.get(x.get("painting", ""), 0)), reverse=True)
    recent_added = recent_added[:24]

    payload = {
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "latest_version": latest_version,
        "snapshots_count": len(all_dates),
        "skins_covered": len(skins_order),
        "ships_covered": len(ships_order),
        "skins_order": skins_order,
        "skins_date": skins_date,
        "ships_order": ships_order,
        "ships_date": ships_date,
        "recent_added": recent_added,
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    print(
        f"[nikke release_order] generated: skins={len(skins_order)}, ships={len(ships_order)}, "
        f"latest={latest_version or '-'}, recent={len(recent_added)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
