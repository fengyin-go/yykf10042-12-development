"""维修记录领域服务。

普通维修按本班备件核销；跨班组维修必须凭有效调拨领用凭据办领用，
无凭据的维修不能让其他班组的库存变成不可领。
"""
from __future__ import annotations

from typing import Any

from app.services import inventory as inv
from app.services.base import BaseModuleService
from app.store import store


class MaintenanceService(BaseModuleService):
    MODULE = "maintenance"
    ENTITY = "维修记录"
    OPERATION_TERM = "确认维修"
    LIST_FIELDS = [
        "维修日期", "维修内容", "更换部件", "维修人员", "所属班组",
        "备件标识", "调拨凭据", "备料状态", "领用回执", "登记编号", "负责人", "附注",
    ]
    REQUIRED_FIELDS = ["维修日期", "维修内容", "更换部件"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {
        "确认维修": "已确认",
        "提交确认": "待确认",
        "撤回记录": "已撤回",
        "申请备料": "__RESERVE__",
        "办理领用": "__CLAIM__",
    }
    NEGATIVE_ACTIONS = ["撤回记录"]

    def run_action(
        self, entry_id: int, action: str, team: str = ""
    ) -> tuple[dict[str, Any] | None, str]:
        with store.edit_many(self.MODULE, inv.SPARE_MODULE, inv.TRANSFER_MODULE):
            return self._run_action(entry_id, action, team)

    def _run_action(
        self, entry_id: int, action: str, team: str = ""
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action not in self.ACTION_RULES:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

        if action == "申请备料":
            return self._reserve(entry, team)
        if action == "办理领用":
            return self._claim(entry, team)

        target = self.ACTION_RULES[action]
        if target == "已撤回":
            if entry.get("备料状态") == "已领用":
                return None, "备件已实际领用，正式核销后撤回不能让已交出的那件变回可领库存"
            # 撤回在途备料必须释放它占用的库存预留，避免库存被永久锁死。
            entry["备料状态"] = "已撤回"
            entry["领用回执"] = ""
            self._sync(entry)
        if target == "已确认" and action == "确认维修":
            return self._legacy_confirm(entry)
        entry["status"] = target
        entry["pending"] = target not in ("已确认", self.STATUS_ORDER[-1])
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        self._sync(entry)
        return entry, f"{self.ENTITY}已{action}"

    # ---- 备料预留 ---------------------------------------------------------
    def _reserve(
        self, entry: dict[str, Any], team: str
    ) -> tuple[dict[str, Any] | None, str]:
        team = (team or entry.get("所属班组") or "").strip()
        if team not in inv.TEAMS:
            return None, "申请备料必须注明维修班组（甲班/乙班/丙班）"
        entry["所属班组"] = team
        spare_id = entry.get("备件标识")
        voucher_no = str(entry.get("调拨凭据", "")).strip()

        if entry.get("备料状态") in ("已预留", "待回执"):
            return None, "该维修已在备料/待回执中，不能重复预留"
        if entry.get("备料状态") == "已领用":
            return None, "备件已实际领用，无需再次备料"

        if voucher_no:
            voucher = self._find_voucher(voucher_no)
            if voucher is None:
                return None, "调拨凭据不存在，跨班组领件必须先取得有效凭据"
            # 借领只可使用凭据上注明的保管方和规格。
            if voucher.get("借领班组") != team:
                return None, f"该凭据借领方为{voucher.get('借领班组')}，{team}无权使用"
            if voucher.get("status") == "已核销":
                return None, "凭据已核销，同一凭据不能再扣任何班组库存"
            if voucher.get("status") == "已收回":
                return None, "凭据已被有效收回，不能据此预留，可改办本班实际领用"
            if voucher.get("status") not in ("已签发", "核验中", "收回暂缓"):
                return None, f"凭据处于{voucher.get('status')}，不是有效调拨"
            if spare_id in ("", None):
                entry["备件标识"] = voucher.get("备件标识")
            elif inv.spare_id_of(voucher) != int(spare_id):
                return None, "维修备件与凭据注明的规格不一致，拒绝预留"
            linked = inv.find_spare(int(entry["备件标识"]))
            if linked is not None and linked.get("status") != "已确认":
                return None, "凭据备件尚未确认登记，不能据此备料"
            entry["备料状态"] = "已预留"
            entry["领用回执"] = "待回执"
            inv.append_event(voucher, "申请备料", team,
                             f"维修登记{entry.get('登记编号') or entry['id']}凭凭据申请备料")
            self._sync(entry)
            return entry, f"已凭{voucher_no}预留，等待{team}办理核销领用"

        # 无凭据：只能在本班库存上备料，未授权不得锁定他班库存。
        spare = self._resolve_own_spare(entry, team)
        if spare is None:
            return None, "本班库存无此规格，且未提供有效调拨凭据，不能预留他班库存"
        if spare.get("status") != "已确认":
            return None, "本班备件尚未确认登记，不能备料"
        entry["备件标识"] = spare["id"]
        if inv.available_qty(spare) <= 0:
            return None, "本班组可领库存已被在途待办占满，不能再预留"
        entry["备料状态"] = "已预留"
        entry["领用回执"] = "待回执"
        self._sync(entry)
        return entry, f"已在{team}本班库存预留{spare['备件名称']}，可办理领用"

    # ---- 实际领用 ---------------------------------------------------------
    def _claim(
        self, entry: dict[str, Any], team: str
    ) -> tuple[dict[str, Any] | None, str]:
        team = (team or entry.get("所属班组") or "").strip()
        if entry.get("备料状态") != "已预留":
            return None, "需先申请备料且预留有效，才能办理领用"
        spare_id = entry.get("备件标识")
        if spare_id in ("", None):
            return None, "维修未关联备件，不能领用"
        spare = inv.find_spare(int(spare_id))
        if spare is None:
            return None, "关联备件不存在，领用中止"
        voucher_no = str(entry.get("调拨凭据", "")).strip()

        if voucher_no:
            voucher = self._find_voucher(voucher_no)
            if voucher is None:
                return None, "调拨凭据不存在，不能办理跨班组领用"
            if voucher.get("借领班组") != team:
                return None, f"仅借领方{voucher.get('借领班组')}可核销，{team}无权领用"
            if voucher.get("status") == "已核销":
                return None, "凭据已核销，不能再扣任何班组库存"
            if voucher.get("status") == "已收回":
                return None, "凭据已有效收回，借领方不能再领用；可改办本班实际领用"
            if voucher.get("status") not in ("已签发", "核验中", "收回暂缓"):
                return None, f"凭据处于{voucher.get('status')}，不允许核销"
            if inv.remaining_qty(spare) <= 0:
                return None, "保管方未发出库存已耗尽，核销被拒绝"
            inv.issue_one(spare)
            voucher["status"] = "已核销"
            voucher["pending"] = False
            voucher["去向班组"] = team
            voucher["去向"] = (
                f"{spare['备件名称']}（{spare['规格型号']}）由"
                f"{voucher['保管班组']}发往{team}"
            )
            voucher["当前可发料班组"] = "无（已核销）"
            inv.append_event(voucher, "核销领用", team,
                             f"维修{entry.get('登记编号') or entry['id']}办理实际领用，去向仅记一次")
            entry["备料状态"] = "已领用"
            entry["领用回执"] = "已收到"
            entry["status"] = "已确认"
            entry["pending"] = False
            self._sync(entry)
            return entry, f"已凭{voucher_no}核销，{team}实际领用一件，库存只扣一次"

        # 无凭据的本班领用：只能动用本班库存。
        if spare.get("所属班组") != team:
            return None, "无凭据不能跨班组领件，该备件不属于本班"
        if inv.remaining_qty(spare) <= 0:
            return None, "本班未发出库存已耗尽，领用被拒绝"
        inv.issue_one(spare)
        entry["备料状态"] = "已领用"
        entry["领用回执"] = "已收到"
        entry["status"] = "已确认"
        entry["pending"] = False
        entry["去向"] = f"{spare['备件名称']}由{team}本班库存发料"
        self._sync(entry)
        return entry, f"{team}本班库存发料一件，领用完成"

    # ---- 兼容旧的“确认维修”动作 ------------------------------------------
    def _legacy_confirm(
        self, entry: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, str]:
        part = str(entry.get("更换部件", "")).strip()
        team = str(entry.get("所属班组", "")).strip()
        consumed = False
        if part:
            for s in store.rows(inv.SPARE_MODULE):
                if s.get("status") != "已确认":
                    continue
                if s.get("备件名称") != part:
                    continue
                if team and s.get("所属班组") not in ("", team):
                    continue
                if inv.available_qty(s) > 0:
                    inv.issue_one(s)
                    entry["备件标识"] = s["id"]
                    entry["备料状态"] = "已领用"
                    entry["领用回执"] = "已收到"
                    entry["去向"] = f"{part}由{s.get('所属班组') or '库房'}库存发料"
                    consumed = True
                    inv.sync_spare_todo(int(s["id"]))
                    break
        if not consumed:
            entry["abnormal"] = True
        entry["status"] = "已确认"
        entry["pending"] = False
        return entry, "维修已确认" if consumed else "维修已确认，但未匹配到可领备件，已标记异常"

    # ---- 内部 -------------------------------------------------------------
    def _find_voucher(self, voucher_no: str) -> dict[str, Any] | None:
        return next(
            (row for row in store.rows(inv.TRANSFER_MODULE)
             if str(row.get("凭据编号", "")).strip() == voucher_no),
            None,
        )

    def _resolve_own_spare(
        self, entry: dict[str, Any], team: str
    ) -> dict[str, Any] | None:
        spare_id = entry.get("备件标识")
        if spare_id not in ("", None):
            spare = inv.find_spare(int(spare_id))
            if spare and spare.get("所属班组") == team \
                    and str(spare.get("备件名称", "")).strip() == str(entry["更换部件"]).strip():
                return spare
            return None
        for spare in store.rows(inv.SPARE_MODULE):
            if spare.get("所属班组") == team \
                    and str(spare.get("备件名称", "")).strip() == str(entry["更换部件"]).strip():
                return spare
        return None

    def _sync(self, entry: dict[str, Any]) -> None:
        spare_id = entry.get("备件标识")
        if spare_id not in ("", None):
            inv.sync_spare_todo(int(spare_id))

    def list_entries(self, *, filters=None, keyword=None, status=None, page=1, size=20):
        items, total = super().list_entries(
            filters=filters, keyword=keyword, status=status, page=page, size=size)
        for item in items:
            spare_id = item.get("备件标识")
            if spare_id not in ("", None):
                inv.sync_spare_todo(int(spare_id))
        return items, total
