"""备件管理领域服务：登记名称、型号、数量与库存归属，回写跨班组待办。"""
from __future__ import annotations

from typing import Any

from app.services import inventory as inv
from app.services.base import BaseModuleService
from app.store import store


class SparepartService(BaseModuleService):
    MODULE = "sparepart"
    ENTITY = "备件"
    OPERATION_TERM = "确认备件"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "备件名称", "规格型号", "所属班组", "现有数量", "可领数量", "预留数量",
        "安全存量", "登记编号", "负责人", "附注",
    ]
    REQUIRED_FIELDS = ["备件名称", "规格型号", "现有数量", "所属班组"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认备件": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing
        team = str(values.get("所属班组", "")).strip()
        if team not in inv.TEAMS:
            return None, ["所属班组必须是甲班/乙班/丙班之一"]
        try:
            qty = int(values.get("现有数量"))
        except (TypeError, ValueError):
            return None, ["现有数量必须是整数"]
        if qty < 0:
            return None, ["现有数量不能为负"]
        rows = store.rows(self.MODULE)
        entry: dict[str, Any] = {"id": inv.next_id(rows)}
        entry.update({field: values.get(field, "") for field in self.LIST_FIELDS})
        entry["现有数量"] = str(qty)
        entry["预留数量"] = "0"
        entry["可领数量"] = str(qty)
        entry["备件待办"] = []
        entry["status"] = self.STATUS_ORDER[0]
        entry["pending"] = True
        entry["abnormal"] = False
        rows.append(entry)
        return entry, []

    def list_entries(self, *, filters=None, keyword=None, status=None, page=1, size=20):
        items, total = super().list_entries(
            filters=filters, keyword=keyword, status=status, page=page, size=size)
        for item in items:
            inv.decorate_spare(item)
        return items, total

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        entry = super().get_entry(entry_id)
        if entry is not None:
            inv.decorate_spare(entry)
        return entry
