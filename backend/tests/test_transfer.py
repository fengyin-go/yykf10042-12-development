"""跨班组调拨领用全场景端到端校验（直接跑领域服务，落真实 sqlite 事务）。

运行：.venv/bin/python -I tests/test_transfer.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# 必须在 import store 之前指定独立数据库。
_TMP = tempfile.mkdtemp(prefix="workbench-test-")
os.environ["WORKBENCH_DB"] = os.path.join(_TMP, "test.sqlite3")

from app.services import service_for, inventory as inv  # noqa: E402
from app.store import store  # noqa: E402

transfer_svc = service_for("transfer")
maint_svc = service_for("maintenance")
spare_svc = service_for("sparepart")

failures: list[str] = []


def check(label: str, cond: bool, detail: str = "") -> None:
    mark = "PASS" if cond else "FAIL"
    print(f"[{mark}] {label}" + (f" — {detail}" if detail and not cond else ""))
    if not cond:
        failures.append(label)


def spare(spare_id: int) -> dict:
    return inv.find_spare(spare_id)


def make_voucher(no: str, custodian: str, borrower: str, name: str = "S3",
                 model: str = "S3-A型", spare_id: int | str = "") -> tuple[dict | None, list[str]]:
    return transfer_svc.create_entry({
        "凭据编号": no, "保管班组": custodian, "借领班组": borrower,
        "备件名称": name, "规格型号": model, "备件标识": spare_id, "数量": 1,
    })


def make_maint(team: str, part: str, voucher_no: str = "", spare_id: int | str = "") -> dict:
    entry, missing = maint_svc.create_entry({
        "维修日期": "2026-12-02", "维修内容": f"{team}更换{part}", "更换部件": part,
        "所属班组": team, "调拨凭据": voucher_no, "备件标识": spare_id,
        "登记编号": f"MAIN-T-{team}-{part}", "维修人员": f"{team}维修员",
    })
    assert not missing, missing
    return entry


# ---------------------------------------------------------------- 场景一
print("\n=== 场景一：甲班 S3 凭据，乙班核验中遇甲班收回 → 暂缓裁决 ===")
v, missing = make_voucher("TR-S3-01", "甲班", "乙班")
check("凭据登记无缺字段", not missing, str(missing))
vid = v["id"]

entry, msg = transfer_svc.run_action(vid, "签发凭据", team="甲班")
check("保管方签发成功", entry is not None, msg)
s1 = spare(1)
check("签发即锁定一件（可领量 1→0）", inv.available_qty(s1) == 0,
      f"可领={inv.available_qty(s1)} 预留={inv.reserved_qty(1)}")
check("备件待办回写借领班组", s1["备件待办"][0]["班组"] == "乙班"
      and s1["备件待办"][0]["状态"] == "已签发")

entry, msg = transfer_svc.run_action(vid, "提交核验", team="乙班")
check("乙班凭有效调拨提交核验", entry is not None and entry["status"] == "核验中", msg)
entry, msg = transfer_svc.run_action(vid, "提交核验", team="甲班")
check("甲班不能替乙班核验", entry is None, msg)

# 丙班未授权维修不能把甲班库存变成不可领：明确指定甲班那件 S3（备件标识=1），无凭据必须拒绝
m_bing = make_maint("丙班", "S3", spare_id=1)
entry, msg = maint_svc.run_action(m_bing["id"], "申请备料", team="丙班")
check("丙班无凭据不能锁定甲班 S3", entry is None, msg)
check("拒绝后甲班库存口径不变", inv.reserved_qty(1) == 1 and inv.available_qty(spare(1)) == 0)
check("丙班自己的 S3 未被波及", inv.available_qty(spare(2)) == 1)

# 甲班另一张维修想先备同一件（本班组无凭据备料），库存已被在途凭据占满
m_jia_other = make_maint("甲班", "S3")
entry, msg = maint_svc.run_action(m_jia_other["id"], "申请备料", team="甲班")
check("库存占满时甲班待办也无法再预留", entry is None, msg)

avail = transfer_svc.spare_availability(1, "甲班")
check("仓管可查该件当前实际留给乙班",
      avail["当前实际留给"][0]["班组"] == "乙班" and avail["允许为该班待办预留"] is False,
      str(avail))

# 甲班按同一调拨提交收回，同时报本班停机；乙班已拆件 → 暂缓
entry, msg = transfer_svc.run_action(vid, "申请收回", team="甲班")
check("收回裁决为暂缓", entry is not None and entry["status"] == "收回暂缓"
      and entry["收回裁决"] == "暂缓生效", msg)
check("留存两项事实", "停机" in entry["收回申请事实"] and "拆开待修设备" in entry["收回申请事实"])
rights = inv.issue_rights(entry)
check("暂缓期间只有乙班能核销", rights["乙班"].startswith("暂缓") and rights["甲班"] == "不可发料")
trace = transfer_svc.trace(vid)
check("轨迹可查暂缓理由与两班发料权", trace["收回裁决"] == "暂缓生效"
      and trace["两班发料权"]["乙班"] != "不可发料")

# 暂缓期间甲班尝试核销 → 拒绝
entry, msg = transfer_svc.run_action(vid, "核销领用", team="甲班")
check("暂缓期甲班不能核销", entry is None, msg)
# 再次收回申请 → 拒绝
entry, msg = transfer_svc.run_action(vid, "申请收回", team="甲班")
check("暂缓中不能重复申请收回", entry is None, msg)

# 乙班核销 → 唯一去向
entry, msg = transfer_svc.run_action(vid, "核销领用", team="乙班")
check("乙班核销成功", entry is not None and entry["status"] == "已核销", msg)
check("甲班库存扣减一件（1→0）", inv.spare_qty(spare(1)) == 0)
check("去向仅记一次（乙班）", spare(1)["备件待办"] == [] and entry["去向班组"] == "乙班")

# 核销后再次收回不能把已交出的那件变回可领
entry, msg = transfer_svc.run_action(vid, "申请收回", team="甲班")
check("核销后收回被拒绝", entry is None, msg)
# 同凭据再次核销 → 不再扣库存
entry, msg = transfer_svc.run_action(vid, "核销领用", team="乙班")
check("同凭据二次核销被拒绝且库存不变", entry is None and inv.spare_qty(spare(1)) == 0, msg)

# 借领只可使用凭据注明的保管方和规格：乙班拿甲班凭据去核销丙班 S3（备件标识不符）
v2, _ = make_voucher("TR-S3-02", "甲班", "乙班", spare_id=2)  # 故意指向丙班备件
entry, msg = transfer_svc.run_action(v2["id"], "签发凭据", team="甲班")
check("凭据规格/保管方不符不能签发", entry is None, msg)


# ---------------------------------------------------------------- 场景二
print("\n=== 场景二：末件 S3，乙班未拆件时甲班收回 → 立即生效，仅甲班可领 ===")
v3, _ = make_voucher("TR-S3-03", "丙班", "乙班")  # 丙班 S3 一件
entry, msg = transfer_svc.run_action(v3["id"], "签发凭据", team="丙班")
check("丙班凭据签发", entry is not None, msg)
check("丙班 S3 被锁定", inv.available_qty(spare(2)) == 0)

entry, msg = transfer_svc.run_action(v3["id"], "申请收回", team="丙班")
check("乙未核验时收回立即生效", entry is not None and entry["status"] == "已收回"
      and entry["收回裁决"] == "立即生效", msg)
check("库存归还后丙班可领量恢复", inv.available_qty(spare(2)) == 1
      and spare(2)["备件待办"] == [])
rights = inv.issue_rights(entry)
check("收回生效只有保管方丙班可领", rights["丙班"] == "收回生效仅该班可领"
      and rights["乙班"] == "不可发料")
entry, msg = transfer_svc.run_action(v3["id"], "核销领用", team="乙班")
check("乙班在收回生效后不能核销", entry is None, msg)
entry, msg = transfer_svc.run_action(v3["id"], "申请收回", team="丙班")
check("已收回不能重复申请", entry is None, msg)

# 丙班本班维修无凭据实际领用
m_bing2 = make_maint("丙班", "S3")
entry, msg = maint_svc.run_action(m_bing2["id"], "申请备料", team="丙班")
check("丙班本班备料成功", entry is not None and entry["备料状态"] == "已预留", msg)
entry, msg = maint_svc.run_action(m_bing2["id"], "办理领用", team="丙班")
check("丙班实际领用一件", entry is not None and inv.spare_qty(spare(2)) == 0, msg)


# ---------------------------------------------------------------- 场景三
print("\n=== 场景三：M12 无凭据办理，乙班待回执期间甲班收回与备料的冲突 ===")
# 甲班 M12（id=3）、丙班 M12（id=4）各一件
m_yi = make_maint("乙班", "M12")
entry, msg = maint_svc.run_action(m_yi["id"], "申请备料", team="乙班")
check("乙班无甲班 M12 凭据不能备料", entry is None, msg)

# 乙班取得甲班 M12 凭据
v4, _ = make_voucher("TR-M12-01", "甲班", "乙班", name="M12", model="M12-B型")
entry, msg = transfer_svc.run_action(v4["id"], "签发凭据", team="甲班")
check("M12 凭据签发并锁定甲班库存", entry is not None and inv.available_qty(spare(3)) == 0, msg)
m_yi2 = make_maint("乙班", "M12", voucher_no="TR-M12-01")
entry, msg = maint_svc.run_action(m_yi2["id"], "申请备料", team="乙班")
check("乙班凭凭据备料、回执待收", entry is not None and entry["领用回执"] == "待回执", msg)

# 此时查这件料实际留给谁
avail = transfer_svc.spare_availability(3, "甲班")
check("M12 当前实际留给乙班", [x["班组"] for x in avail["当前实际留给"]] == ["乙班"], str(avail))
check("甲班待办无法再预留该件", avail["允许为该班待办预留"] is False)

# 甲班一边收回调拨、一边为本班维修申请备料
entry, msg = transfer_svc.run_action(v4["id"], "申请收回", team="甲班")
check("乙未拆件 → 收回立即生效", entry is not None and entry["status"] == "已收回", msg)
m_jia = make_maint("甲班", "M12")
entry, msg = maint_svc.run_action(m_jia["id"], "申请备料", team="甲班")
check("有效收回后甲班可继续备料", entry is not None and entry["备料状态"] == "已预留", msg)
entry, msg = maint_svc.run_action(m_jia["id"], "办理领用", team="甲班")
check("甲班实际领用 M12", entry is not None and inv.spare_qty(spare(3)) == 0, msg)

# 乙班待回执维修再办理领用 → 凭据已收回，被拒绝且不扣库存
entry, msg = maint_svc.run_action(m_yi2["id"], "办理领用", team="乙班")
check("收回后乙班不能再核销且库存不变", entry is None and inv.spare_qty(spare(3)) == 0, msg)


# ---------------------------------------------------------------- 场景四
print("\n=== 场景四：已领用凭据再办 M13 不能扣库存；丙班 M12 无凭据独立性 ===")
# TR-M12-01 已随收回终结；新建一张乙班已核销的凭据路径（用丙班 M12）
v5, _ = make_voucher("TR-M12-02", "丙班", "乙班", name="M12", model="M12-B型")
transfer_svc.run_action(v5["id"], "签发凭据", team="丙班")
entry, msg = transfer_svc.run_action(v5["id"], "核销领用", team="乙班")
check("丙班 M12 被乙班凭据核销", entry is not None and inv.spare_qty(spare(4)) == 0, msg)

# 已领用凭据再提交一张 M13 维修
m13 = make_maint("乙班", "M13", voucher_no="TR-M12-02")
entry, msg = maint_svc.run_action(m13["id"], "申请备料", team="乙班")
check("已核销凭据不能再用于备料", entry is None, msg)
entry, msg = maint_svc.run_action(m13["id"], "办理领用", team="乙班")
check("已核销凭据不能再扣任何班组库存", entry is None
      and inv.spare_qty(spare(4)) == 0 and inv.spare_qty(spare(3)) == 0, msg)

# 丙班维修误用乙班凭据
v6, _ = make_voucher("TR-M12-03", "甲班", "乙班", name="M12", model="M12-B型")
transfer_svc.run_action(v6["id"], "签发凭据", team="甲班")
m_bing3 = make_maint("丙班", "M12", voucher_no="TR-M12-03")
entry, msg = maint_svc.run_action(m_bing3["id"], "申请备料", team="丙班")
check("非凭据借领方不能使用该凭据", entry is None, msg)


# ---------------------------------------------------------------- 场景五
print("\n=== 场景五：两处同时提交，有效收回与实际领用互斥，只落一次 ===")
# 用新的库存：先登记甲班一件新 S3
created, missing = spare_svc.create_entry({
    "备件名称": "S3", "规格型号": "S3-A型", "所属班组": "甲班",
    "现有数量": 1, "安全存量": 1, "登记编号": "SPAR-NEW",
})
assert not missing, missing
new_id = created["id"]
spare_svc.run_action(new_id, "确认备件")
v7, _ = make_voucher("TR-RACE-01", "甲班", "乙班", spare_id=new_id)
transfer_svc.run_action(v7["id"], "签发凭据", team="甲班")
transfer_svc.run_action(v7["id"], "提交核验", team="乙班")  # 核验中，收回会暂缓
# 再造一张未核验凭据用于立即收回的竞速
created2, _ = spare_svc.create_entry({
    "备件名称": "S3", "规格型号": "S3-A型", "所属班组": "甲班",
    "现有数量": 1, "安全存量": 1, "登记编号": "SPAR-NEW2",
})
spare_svc.run_action(created2["id"], "确认备件")
v8, _ = make_voucher("TR-RACE-02", "甲班", "乙班", spare_id=created2["id"])
transfer_svc.run_action(v8["id"], "签发凭据", team="甲班")

results: list[str] = []
barrier = threading.Barrier(2)


def recall() -> None:
    barrier.wait()
    entry, msg = transfer_svc.run_action(v8["id"], "申请收回", team="甲班")
    results.append(f"recall:{entry['status'] if entry else 'REJECT'}")


def writeoff() -> None:
    barrier.wait()
    entry, msg = transfer_svc.run_action(v8["id"], "核销领用", team="乙班")
    results.append(f"writeoff:{entry['status'] if entry else 'REJECT'}")


t1, t2 = threading.Thread(target=recall), threading.Thread(target=writeoff)
t1.start(); t2.start(); t1.join(); t2.join()
check("两个并发动作都有确定结果", len(results) == 2, str(results))
check("恰好一个成功、一个被拒",
      sorted(results) == ["recall:已收回", "writeoff:REJECT"]
      or sorted(results) == ["recall:REJECT", "writeoff:已核销"], str(results))
final = store.find("transfer", v8["id"])
check("终态唯一且库存口径一致",
      final["status"] in ("已收回", "已核销"), final["status"])
if final["status"] == "已核销":
    check("核销路径：库存扣 1 且无残留待办",
          inv.spare_qty(spare(created2["id"])) == 0 and spare(created2["id"])["备件待办"] == [])
else:
    check("收回路径：库存仍为 1 且可领量恢复",
          inv.spare_qty(spare(created2["id"])) == 1 and inv.available_qty(spare(created2["id"])) == 1)

# 暂缓凭据（v7）并发：乙班核销 vs 甲班再收回，同样只落一次
results.clear()
barrier2 = threading.Barrier(2)


def recall2() -> None:
    barrier2.wait()
    entry, _ = transfer_svc.run_action(v7["id"], "申请收回", team="甲班")
    results.append(f"recall:{entry['status'] if entry else 'REJECT'}")


def writeoff2() -> None:
    barrier2.wait()
    entry, _ = transfer_svc.run_action(v7["id"], "核销领用", team="乙班")
    results.append(f"writeoff:{entry['status'] if entry else 'REJECT'}")


t3, t4 = threading.Thread(target=recall2), threading.Thread(target=writeoff2)
t3.start(); t4.start(); t3.join(); t4.join()
# 核验中凭据：互斥不变量是“有效去向只有一个、库存最多扣一次”。
# 核销先到 → 已核销且收回被拒；收回先到 → 暂缓（非终局），乙班仍可在暂缓窗口核销。
final7 = store.find("transfer", v7["id"])
single_outcome = final7["status"] in ("已核销", "收回暂缓")
never_double = (
    inv.spare_qty(spare(new_id)) == (0 if final7["status"] == "已核销" else 1)
    and inv.issued_qty(new_id) <= 1
)
check("暂缓凭据并发：终局唯一、有效收回与实际领用不并存",
      single_outcome and never_double, f"{results} / {final7['status']}")
if final7["status"] == "收回暂缓":
    entry, msg = transfer_svc.run_action(v7["id"], "核销领用", team="乙班")
    check("暂缓窗口内乙班仍可核销、仅扣一次",
          entry is not None and entry["status"] == "已核销" and inv.spare_qty(spare(new_id)) == 0, msg)


# ---------------------------------------------------------------- 场景六
print("\n=== 场景六：登记与凭据边界校验 ===")
entry, msg = transfer_svc.create_entry({
    "凭据编号": "TR-BAD-1", "保管班组": "甲班", "借领班组": "甲班",
    "备件名称": "S3", "规格型号": "S3-A型",
})
check("同班组不能开跨班组凭据", entry is None, str(msg))
entry, msg = transfer_svc.create_entry({
    "凭据编号": "TR-BAD-2", "保管班组": "丁班", "借领班组": "乙班",
    "备件名称": "S3", "规格型号": "S3-A型",
})
check("非法班组被拒绝", entry is None, str(msg))
entry, _ = make_voucher("TR-DUP", "甲班", "乙班")
entry2, msg = make_voucher("TR-DUP", "甲班", "乙班")
check("凭据编号不可重复", entry2 is None, str(msg))
draft, _ = make_voucher("TR-DRAFT", "甲班", "乙班")
entry, msg = transfer_svc.run_action(draft["id"], "撤回记录", team="甲班")
check("草稿可撤回且不锁库存", entry is not None and entry["status"] == "已撤回", msg)
entry, msg = transfer_svc.run_action(draft["id"], "签发凭据", team="甲班")
check("撤回后不能再签发", entry is None, msg)

# 列表回写：备件清单带可领/预留/待办
items, total = spare_svc.list_entries(size=100)
s3_jia = next(x for x in items if x["id"] == 1)
check("备件列表回写可领数量与预留数量",
      "可领数量" in s3_jia and "预留数量" in s3_jia and s3_jia["备件待办"] == [])
check("已核销后可领数量为 0、现有数量为 0",
      str(s3_jia["可领数量"]) == "0" and str(s3_jia["现有数量"]) == "0")


# ---------------------------------------------------------------- 场景七
print("\n=== 场景七：撤回备料释放预留；未确认备件不能锁定 ===")
# 丙班 S3 在场景二已被领用（数量 0），改用新登记的甲班 S3
created3, missing = spare_svc.create_entry({
    "备件名称": "S3", "规格型号": "S3-A型", "所属班组": "甲班",
    "现有数量": 1, "安全存量": 1, "登记编号": "SPAR-W1",
})
assert not missing, missing
w_id = created3["id"]
# 未确认备件不能签发凭据
vw, _ = make_voucher("TR-W-1", "甲班", "乙班", spare_id=w_id)
entry, msg = transfer_svc.run_action(vw["id"], "签发凭据", team="甲班")
check("未确认备件不能签出凭据", entry is None, msg)
spare_svc.run_action(w_id, "确认备件")
entry, msg = transfer_svc.run_action(vw["id"], "签发凭据", team="甲班")
check("确认后凭据可签发", entry is not None, msg)
entry, msg = transfer_svc.run_action(vw["id"], "申请收回", team="甲班")  # 乙未核验 → 立即收回
check("立即收回释放库存", entry is not None and inv.available_qty(spare(w_id)) == 1, msg)

# 甲班维修备料后撤回，预留必须释放
m_w = make_maint("甲班", "S3", spare_id=w_id)
entry, msg = maint_svc.run_action(m_w["id"], "申请备料", team="甲班")
check("甲班备料占用一件", entry is not None and inv.available_qty(spare(w_id)) == 0, msg)
entry, msg = maint_svc.run_action(m_w["id"], "撤回记录", team="甲班")
check("撤回备料成功", entry is not None and entry["status"] == "已撤回", msg)
check("撤回后预留释放、可领量恢复",
      inv.available_qty(spare(w_id)) == 1 and inv.reserved_qty(w_id) == 0)

# 已领用记录不能再撤回（正式核销不可逆）
m_w2 = make_maint("甲班", "S3", spare_id=w_id)
maint_svc.run_action(m_w2["id"], "申请备料", team="甲班")
maint_svc.run_action(m_w2["id"], "办理领用", team="甲班")
entry, msg = maint_svc.run_action(m_w2["id"], "撤回记录", team="甲班")
check("领用后撤回被拒绝", entry is None, msg)
check("已发件不会变回库存",
      inv.spare_qty(spare(w_id)) == 0 and inv.issued_qty(w_id) == 1)

print("\n" + ("=" * 60))
if failures:
    print(f"共 {len(failures)} 项失败：")
    for f in failures:
        print(" -", f)
    sys.exit(1)
print("全部场景通过")
