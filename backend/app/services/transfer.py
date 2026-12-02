"""跨班组调拨领用凭据领域服务。

凭据由保管人（保管班组）签发，借领班组凭凭据按注明的保管方与规格核销领件；
保管方可在发料前申请收回，库房按签发时授权的两项事实裁决“立即生效/暂缓”。

并发口径：所有动作都在 store.edit_many 的整库写事务内完成，
两处同时提交时只有先落库者能改变凭据状态，有效收回与实际领用互斥且各只发生一次。
"""
from __future__ import annotations

from typing import Any

from app.services import inventory as inv
from app.services.base import BaseModuleService
from app.store import store


class TransferService(BaseModuleService):
    MODULE = "transfer"
    ENTITY = "跨班组调拨领用凭据"
    OPERATION_TERM = "签发凭据"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "凭据编号", "保管班组", "借领班组", "备件名称", "规格型号", "备件标识",
        "数量", "收回申请事实", "收回裁决", "收回理由", "当前可发料班组", "去向班组", "附注",
    ]
    REQUIRED_FIELDS = ["凭据编号", "保管班组", "借领班组", "备件名称", "规格型号"]
    STATUS_ORDER = ["草稿", "已签发", "核验中", "收回暂缓", "已收回", "已核销", "已撤回"]
    ACTION_RULES = {
        "签发凭据": "已签发",
        "提交核验": "核验中",
        "申请收回": "__ADJUDICATE__",
        "核销领用": "已核销",
        "撤回记录": "已撤回",
    }
    NEGATIVE_ACTIONS: list[str] = []

    # ---- 登记 -------------------------------------------------------------
    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        with store.edit_many(self.MODULE):
            missing = [
                field for field in self.REQUIRED_FIELDS
                if not str(values.get(field) or "").strip()
            ]
            if missing:
                return None, missing
            rows = store.rows(self.MODULE)
            if any(row.get("凭据编号") == values["凭据编号"] for row in rows):
                return None, ["凭据编号已存在，不得重复签出"]
            custodian = str(values["保管班组"]).strip()
            borrower = str(values["借领班组"]).strip()
            if custodian not in inv.TEAMS or borrower not in inv.TEAMS:
                return None, ["保管班组、借领班组必须是甲班/乙班/丙班之一"]
            if custodian == borrower:
                return None, ["保管班组与借领班组相同，无需跨班组调拨"]
            entry: dict[str, Any] = {"id": inv.next_id(rows)}
            entry.update({field: values.get(field, "") for field in self.LIST_FIELDS})
            entry["备件标识"] = int(entry["备件标识"]) if str(entry.get("备件标识", "")).strip() else ""
            try:
                entry["数量"] = max(1, int(entry.get("数量") or 1))
            except (TypeError, ValueError):
                return None, ["数量必须是正整数"]
            entry["status"] = "草稿"
            entry["pending"] = True
            entry["abnormal"] = False
            entry["收回裁决"] = ""
            entry["收回理由"] = ""
            entry["收回申请事实"] = ""
            entry["当前可发料班组"] = ""
            entry["去向班组"] = ""
            entry["去向"] = ""
            entry["借领方核验事实"] = ""
            entry["事件轨迹"] = [
                {"序号": 1, "动作": "登记凭据", "班组": custodian,
                 "说明": f"{custodian}登记向{borrower}调拨{entry['备件名称']}（{entry['规格型号']}）"}
            ]
            rows.append(entry)
            return entry, []

    def run_action(
        self, entry_id: int, action: str, team: str = ""
    ) -> tuple[dict[str, Any] | None, str]:
        with store.edit_many(self.MODULE, inv.SPARE_MODULE, inv.MAINTENANCE_MODULE):
            return self._run_action(entry_id, action, team)

    # ---- 动作 -------------------------------------------------------------
    def _run_action(
        self, entry_id: int, action: str, team: str = ""
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action not in self.ACTION_RULES:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        team = (team or "").strip()
        status = entry["status"]

        if action == "撤回记录":
            if status != "草稿":
                return None, "仅草稿凭据可撤回，已签发凭据须走收回裁决"
            entry["status"] = "已撤回"
            entry["pending"] = False
            inv.append_event(entry, action, team, "草稿凭据撤回，未锁定任何库存")
            self._sync(entry)
            return entry, "凭据已撤回"

        if action == "签发凭据":
            if status != "草稿":
                return None, f"凭据处于{status}，不能重复签发"
            if team and team != entry["保管班组"]:
                return None, f"仅保管方{entry['保管班组']}可签发该凭据"
            spare = self._resolve_spare(entry)
            if spare is None:
                return None, "保管方库存中找不到凭据注明的规格，不能签发"
            if spare.get("status") != "已确认":
                return None, "备件尚未确认登记，不能签出调拨凭据"
            if inv.available_qty(spare) < int(entry.get("数量") or 1):
                return None, "保管方可领库存不足，签发将导致超扣"
            entry["备件标识"] = spare["id"]
            entry["status"] = "已签发"
            entry["当前可发料班组"] = entry["借领班组"]
            inv.append_event(
                entry, action, entry["保管班组"],
                f"凭据生效，锁定{entry['保管班组']}{entry['备件名称']}一件，"
                f"当前仅{entry['借领班组']}可核销",
            )
            self._sync(entry)
            return entry, f"凭据已签发，{entry['借领班组']}可凭此核销领件"

        if action == "提交核验":
            if status not in ("已签发",):
                return None, f"凭据处于{status}，不能提交核验"
            if team and team != entry["借领班组"]:
                return None, f"仅借领方{entry['借领班组']}可提交核验"
            entry["status"] = "核验中"
            entry["借领方核验事实"] = "已拆开待修设备、缺件不能合装"
            entry["当前可发料班组"] = entry["借领班组"]
            inv.append_event(
                entry, action, entry["借领班组"],
                "借领方已凭有效调拨拆开待修设备，进入发料核验",
            )
            self._sync(entry)
            return entry, "核验已提交，等待仓管发料裁决"

        if action == "申请收回":
            return self._adjudicate_recall(entry, team)

        if action == "核销领用":
            return self._writeoff(entry, team)

        return None, f"动作「{action}」缺少处理规则"

    def _adjudicate_recall(
        self, entry: dict[str, Any], team: str
    ) -> tuple[dict[str, Any] | None, str]:
        status = entry["status"]
        custodian = entry["保管班组"]
        borrower = entry["借领班组"]
        if team and team != custodian:
            return None, f"仅保管方{custodian}可申请收回"
        if status == "已核销":
            return None, "凭据已实际核销，备件去向唯一，收回不能让已交出的那件变回可领库存"
        if status == "已收回":
            return None, "收回已生效，不得重复申请"
        if status == "收回暂缓":
            return None, "已有暂缓中的收回裁决，等待借领方核销，不能再次申请"
        if status not in ("已签发", "核验中"):
            return None, f"凭据处于{status}，未生效不能申请收回"

        # 申请时不指定由哪一班领，只登记两项事实，由系统裁决。
        facts = [f"{custodian}设备已停机、无现成替换件"]
        borrower_opened = bool(entry.get("借领方核验事实")) or status == "核验中"
        if borrower_opened:
            facts.append(f"{borrower}已凭有效调拨拆开待修设备、缺件不能合装")
        entry["收回申请事实"] = "；".join(facts)

        if borrower_opened:
            entry["status"] = "收回暂缓"
            entry["收回裁决"] = "暂缓生效"
            entry["收回理由"] = (
                f"借领方{borrower}已拆开待修设备且缺件不能合装，"
                f"暂缓期间仅{borrower}可核销；{custodian}停机事实留存备查"
            )
            entry["当前可发料班组"] = borrower
            inv.append_event(entry, "申请收回", custodian, f"裁决：{entry['收回理由']}")
            self._sync(entry)
            return entry, f"收回暂缓：{entry['收回理由']}"

        entry["status"] = "已收回"
        entry["pending"] = False
        entry["收回裁决"] = "立即生效"
        entry["收回理由"] = (
            f"借领方{borrower}尚未拆件核验，发料前收回立即生效，"
            f"此后仅{custodian}可领该件"
        )
        entry["当前可发料班组"] = custodian
        inv.append_event(entry, "申请收回", custodian, f"裁决：{entry['收回理由']}")
        self._sync(entry)
        return entry, f"收回立即生效，库存归还{custodian}，仅{custodian}可领"

    def _writeoff(
        self, entry: dict[str, Any], team: str
    ) -> tuple[dict[str, Any] | None, str]:
        status = entry["status"]
        borrower = entry["借领班组"]
        if team and team != borrower:
            return None, f"仅借领方{borrower}可凭该凭据核销，{team or '未注明班组'}无权领件"
        if status == "已核销":
            return None, "凭据已核销，同一张凭据不能再次扣减任何班组库存"
        if status == "已收回":
            return None, "收回已生效，借领方丧失领件资格，仅保管方可领"
        if status not in ("已签发", "核验中", "收回暂缓"):
            return None, f"凭据处于{status}，不允许核销"
        spare = self._resolve_spare(entry)
        if spare is None:
            return None, "凭据注明的保管方/规格已不存在，拒绝核销"
        if spare.get("status") != "已确认":
            return None, "备件登记未确认，拒绝核销"
        if inv.remaining_qty(spare) < int(entry.get("数量") or 1):
            return None, "保管方未发出库存已耗尽，核销被拒绝"
        inv.issue_one(spare)
        entry["status"] = "已核销"
        entry["pending"] = False
        entry["去向班组"] = borrower
        entry["去向"] = f"{spare['备件名称']}（{spare['规格型号']}）由{entry['保管班组']}发往{borrower}"
        entry["当前可发料班组"] = "无（已核销）"
        inv.append_event(
            entry, "核销领用", borrower,
            f"实际发料一件并扣减{entry['保管班组']}库存，去向仅记一次：{entry['去向']}",
        )
        self._sync(entry)
        return entry, f"已核销发料，{borrower}领用成功，库存归属仅记录这一次去向"

    # ---- 查询 -------------------------------------------------------------
    def spare_availability(self, spare_id: int, team: str) -> dict[str, Any]:
        """仓管核查：该件当前实际留给谁、是否仍允许为指定班组的待办预留。"""
        with store.edit_many(inv.SPARE_MODULE, self.MODULE, inv.MAINTENANCE_MODULE):
            spare = inv.find_spare(spare_id)
            if spare is None:
                return {"ok": False, "message": f"备件 {spare_id} 不存在"}
            inv.sync_spare_todo(spare_id)
            vouchers = [
                row for row in store.rows(self.MODULE)
                if inv.spare_id_of(row) == spare_id
            ]
            active = inv.active_vouchers(spare_id)
            # 无凭据备料只能动用本班库存：归属不是该班，或可领量已被在途待办占满，都不能再预留。
            # 未授权的维修不能令其他班组的库存变成不可领。
            reservable = spare.get("所属班组") == team and inv.available_qty(spare) > 0
            blocked_by = [
                f"{v.get('凭据编号')}（{v.get('status')}，可发料：{v.get('当前可发料班组')}）"
                for v in active
            ]
            return {
                "ok": True,
                "备件标识": spare_id,
                "备件名称": spare.get("备件名称"),
                "规格型号": spare.get("规格型号"),
                "所属班组": spare.get("所属班组"),
                "现有数量": inv.spare_qty(spare),
                "预留数量": inv.reserved_qty(spare_id),
                "可领数量": inv.available_qty(spare),
                "查询班组": team,
                "允许为该班待办预留": reservable,
                "当前实际留给": [
                    {"凭据编号": v.get("凭据编号"), "班组": v.get("当前可发料班组"),
                     "状态": v.get("status")}
                    for v in active
                ],
                "占用来源": blocked_by,
                "在途凭据": [
                    {"凭据编号": v.get("凭据编号"), "状态": v.get("status"),
                     "发料权": inv.issue_rights(v)}
                    for v in vouchers if v.get("status") not in ("草稿", "已撤回")
                ],
            }

    def trace(self, entry_id: int) -> dict[str, Any]:
        """凭据全程轨迹：含收回是立即生效还是暂缓的理由，以及两班当时谁可实际发料。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "message": f"凭据 {entry_id} 不存在"}
        return {
            "ok": True,
            "凭据编号": entry.get("凭据编号"),
            "状态": entry.get("status"),
            "保管班组": entry.get("保管班组"),
            "借领班组": entry.get("借领班组"),
            "规格": f"{entry.get('备件名称')}（{entry.get('规格型号')}）",
            "收回申请事实": entry.get("收回申请事实", ""),
            "收回裁决": entry.get("收回裁决", ""),
            "收回理由": entry.get("收回理由", ""),
            "当前可发料班组": entry.get("当前可发料班组", ""),
            "两班发料权": inv.issue_rights(entry),
            "去向": entry.get("去向", ""),
            "事件轨迹": entry.get("事件轨迹", []),
        }

    # ---- 内部 -------------------------------------------------------------
    def _resolve_spare(self, entry: dict[str, Any]) -> dict[str, Any] | None:
        spare_id = entry.get("备件标识")
        if spare_id not in ("", None):
            spare = inv.find_spare(int(spare_id))
            if spare and spare.get("所属班组") == entry["保管班组"] \
                    and str(spare.get("备件名称", "")).strip() == str(entry["备件名称"]).strip() \
                    and str(spare.get("规格型号", "")).strip() == str(entry["规格型号"]).strip():
                return spare
            return None
        return inv.find_spare_by_spec(
            entry["保管班组"], entry["备件名称"], entry["规格型号"])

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
