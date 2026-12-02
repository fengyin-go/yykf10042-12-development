"""跨班组库存口径：备件可用量、预留量、待办回写与实际核销都集中在这里。

调拨凭据（transfer）与维修记录（maintenance）都通过本模块读写备件，
保证“有效收回/实际领用只允许一次”“未授权不能锁定他班库存”等规则只有一份实现。
"""
from __future__ import annotations

from typing import Any

from app.store import store

SPARE_MODULE = "sparepart"
TRANSFER_MODULE = "transfer"
MAINTENANCE_MODULE = "maintenance"

TEAMS = ("甲班", "乙班", "丙班")

# 凭据仍在途、占用保管方库存的状态（一件在途凭据锁定一件库存）。
VOUCHER_RESERVING_STATUSES = ("已签发", "核验中", "收回暂缓")
# 凭据终态：已核销＝实际领用，已收回＝有效收回，已撤回＝草稿作废。互斥且只落一次。
VOUCHER_TERMINAL_STATUSES = ("已核销", "已收回", "已撤回")
# 维修备料仍在途、且没有凭据替它锁定库存的状态。
MAINT_RESERVING_STATES = ("已预留", "待回执")


def next_id(rows: list[dict[str, Any]]) -> int:
    return max((int(row.get("id", 0)) for row in rows), default=0) + 1


def find_spare(spare_id: int) -> dict[str, Any] | None:
    return next(
        (row for row in store.rows(SPARE_MODULE) if int(row.get("id", -1)) == int(spare_id)),
        None,
    )


def find_spare_by_spec(team: str, name: str, model: str) -> dict[str, Any] | None:
    """按保管方与规格定位备件：借领只可使用凭据上注明的保管方和规格。"""
    for row in store.rows(SPARE_MODULE):
        if (
            row.get("所属班组") == team
            and str(row.get("备件名称", "")).strip() == str(name).strip()
            and str(row.get("规格型号", "")).strip() == str(model).strip()
        ):
            return row
    return None


def spare_qty(row: dict[str, Any]) -> int:
    try:
        return max(0, int(row.get("现有数量", 0)))
    except (TypeError, ValueError):
        return 0


def spare_id_of(row: dict[str, Any]) -> int | None:
    raw = row.get("备件标识")
    if raw in ("", None):
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def active_vouchers(spare_id: int) -> list[dict[str, Any]]:
    return [
        row
        for row in store.rows(TRANSFER_MODULE)
        if spare_id_of(row) == int(spare_id)
        and row.get("status") in VOUCHER_RESERVING_STATUSES
    ]


def self_reserved_maintenance(spare_id: int) -> list[dict[str, Any]]:
    """本班备料（无凭据）形成的预留。

    凭据备料不再单独计数：锁定单位就是在途凭据本身，避免同一件被重复预留。
    """
    return [
        row
        for row in store.rows(MAINTENANCE_MODULE)
        if spare_id_of(row) == int(spare_id)
        and not str(row.get("调拨凭据", "")).strip()
        and row.get("备料状态") in MAINT_RESERVING_STATES
    ]


def reserved_qty(spare_id: int) -> int:
    """在途锁定量：每张在途凭据一件，加上无凭据的本班维修备料。"""
    return len(active_vouchers(spare_id)) + len(self_reserved_maintenance(spare_id))


def available_qty(row: dict[str, Any]) -> int:
    """还能新增多少个在途待办（不含已经持有锁定单位的核销动作本身）。"""
    return spare_qty(row) - reserved_qty(int(row["id"]))


def issued_qty(spare_id: int) -> int:
    """该规格已经实际发出的件数：核销凭据与已领用维修各只记一次。"""
    voucher_issued = sum(
        1 for row in store.rows(TRANSFER_MODULE)
        if spare_id_of(row) == spare_id and row.get("status") == "已核销"
    )
    maint_issued = sum(
        1 for row in store.rows(MAINTENANCE_MODULE)
        if spare_id_of(row) == spare_id and row.get("备料状态") == "已领用"
    )
    return voucher_issued + maint_issued


def remaining_qty(row: dict[str, Any]) -> int:
    """尚未实际发出的库存：核销动作只与这个值比较，不再被自身预留挡住。"""
    return spare_qty(row) - issued_qty(int(row["id"]))


def issue_one(row: dict[str, Any]) -> None:
    """实际发料核销：仅在仍有未发出库存时扣减，落一次后库存不会被同一凭据再次扣减。"""
    row["现有数量"] = str(spare_qty(row) - 1)


def append_event(voucher: dict[str, Any], action: str, team: str, detail: str) -> None:
    events = voucher.setdefault("事件轨迹", [])
    events.append(
        {
            "序号": len(events) + 1,
            "动作": action,
            "班组": team or "库房",
            "说明": detail,
        }
    )


def sync_spare_todo(spare_id: int) -> None:
    """把领用结果回写到备件待办：待办由在途凭据与在途维修备料重建，终态只保留一次去向。"""
    spare = find_spare(spare_id)
    if spare is None:
        return
    todos: list[dict[str, Any]] = []
    for voucher in active_vouchers(spare_id):
        todos.append(
            {
                "来源": "调拨凭据",
                "单号": voucher.get("凭据编号"),
                "班组": voucher.get("借领班组"),
                "状态": voucher.get("status"),
                "可发料班组": voucher.get("当前可发料班组", ""),
                "去向": voucher.get("去向", ""),
            }
        )
    for maint in self_reserved_maintenance(spare_id):
        todos.append(
            {
                "来源": "维修备料",
                "单号": maint.get("登记编号") or f"维修{maint.get('id')}",
                "班组": maint.get("所属班组"),
                "状态": maint.get("备料状态"),
                "可发料班组": maint.get("所属班组", ""),
                "去向": maint.get("去向", ""),
            }
        )
    spare["备件待办"] = todos
    spare["预留数量"] = str(len(todos))
    spare["可领数量"] = str(max(0, spare_qty(spare) - len(todos)))


def decorate_spare(row: dict[str, Any]) -> dict[str, Any]:
    """列表/详情统一附加库存口径字段。"""
    sync_spare_todo(int(row["id"]))
    return row


def issue_rights(voucher: dict[str, Any]) -> dict[str, str]:
    """各班组当前能否实际发料：收回暂缓仅借领方可核销，收回生效仅保管方可领。"""
    status = voucher.get("status")
    custodian = voucher.get("保管班组", "")
    borrower = voucher.get("借领班组", "")
    rights = {team: "不可发料" for team in TEAMS}
    if status in ("已签发", "核验中"):
        rights[borrower] = "可核销发料"
    elif status == "收回暂缓":
        rights[borrower] = "暂缓期内仅该班可核销"
    elif status == "已收回":
        rights[custodian] = "收回生效仅该班可领"
    elif status == "已核销":
        holder = voucher.get("去向班组", "")
        if holder:
            rights[holder] = "已核销（去向唯一）"
    return rights
