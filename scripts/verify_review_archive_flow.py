#!/usr/bin/env python3
"""按任务叙述驱动复核撤回归档联全流程，断言关键不变量。仅用标准库。"""
import json
import sys
import time
import urllib.request
import urllib.error
import urllib.parse

import os
BASE = os.environ.get("WORKBENCH_BASE", "http://127.0.0.1:8000")
PASS, FAIL = [], []


def call(method, path, body=None, query=None, expect_status=None):
    url = BASE + path
    if query:
        url += "?" + urllib.parse.urlencode(query)
    data = None
    headers = {"Content-Type": "application/json"}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8")
            status = resp.status
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8")
        status = e.code
    try:
        payload = json.loads(raw)
    except Exception:
        payload = {"_raw": raw}
    if expect_status and status != expect_status:
        raise AssertionError(f"{method} {path} 期望 HTTP {expect_status}，实际 {status}: {raw[:500]}")
    return status, payload


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print(f"  ✅ {name}")
    else:
        FAIL.append((name, detail))
        print(f"  ❌ {name}\n     {detail}")


def action(module, entry_id, act, **extra):
    body = {"action": act}
    body.update(extra)
    status, res = call("POST", f"/api/{module}/{entry_id}/actions", body)
    return res


def get(module, entry_id):
    _, res = call("GET", f"/api/{module}/{entry_id}")
    return res


def list_mod(module, **query):
    q = {"size": "200"}
    q.update({k: str(v) for k, v in query.items() if v is not None})
    _, res = call("GET", f"/api/{module}", query=q)
    return res.get("items", [])


# ---------------------------------------------------------------- 场景一
print("== 场景一：甲领旧解释 → 查看留痕 → 管理员更正归档 → 乙只领新解释 → 甲资格核对 → 交叠确认 → 重办办结 → 审计重开 ==")

scene = f"SCENE-{int(time.time())}"
OLD_TEXT = "旧解释：文本出现关键词「退款」，旧模型据此判定类别为「退款咨询」（V1 关键词依据，后被认定误判）"
NEW_TEXT = "新解释：结合整句语义，用户表达的是扣费争议与账单异议，关键词「退款」仅为引述；更正类别为「账单争议」（V2 语义依据）"

# 1. 登记同一预测
_, created = call("POST", "/api/prediction", {"values": {
    "案例编号": f"CASE-{scene}", "预测类别": "退款咨询", "置信度": "0.31",
    "模型版本": "model-v1", "登记编号": f"PRED-{scene}", "负责人": "分析员",
    "预测依据": OLD_TEXT,
}})
check("创建预测成功", created.get("ok"), created)
P = created["entry"]
pid = P["id"]
print(f"    预测 id={pid} 编号=PRED-{scene}")

# 2. 质检员先登记旧依据 V1（模拟更正前的解释材料）
_, b1 = call("POST", "/api/basis", {"values": {
    "预测编号": str(pid), "解释内容": OLD_TEXT, "版本号": 1, "发布人": "质检员-管理员",
    "依据类型": "模型判断解释",
}})
check("旧依据 V1 登记成功", b1.get("ok"), b1)
old_basis = b1["entry"]
check("旧依据版本号=1", old_basis.get("版本号") == 1, old_basis)
check("旧依据编号含 V1", str(old_basis.get("依据编号")).endswith("-V1"), old_basis.get("依据编号"))

# 3. 甲从预测结果领取旧依据（通用动作通道）
r = action("prediction", pid, "领取依据", 复核人员="甲", 复核意见="甲初核：疑似退款咨询")
check("甲领取依据动作 ok", r.get("ok"), r.get("message"))
check("领取回执说明绑定当前有效依据", "当前有效依据" in r.get("message", ""), r.get("message"))
jia_reviews = [x for x in list_mod("review", **{"复核人员": "甲"}) if x.get("预测ID") == pid]
check("甲的复核单已建立且可按复核人员检索", len(jia_reviews) == 1,
      f"got {[(x.get('id'), x.get('复核人员'), x.get('预测ID')) for x in jia_reviews]}")
R1 = jia_reviews[0]
check("甲单绑定旧依据 V1", R1.get("依据版本") == 1 and R1.get("依据编号") == old_basis["依据编号"],
      f"{R1.get('依据编号')} V{R1.get('依据版本')}")
check("甲单冻结旧解释原文快照", (R1.get("依据快照") or {}).get("解释内容") == OLD_TEXT,
      str(R1.get("依据快照"))[:200])
check("甲单初始资格=可继续", R1.get("资格状态") == "可继续", R1.get("资格状态"))
r1_id = R1["id"]

# 4. 甲保存查看记录（先领取旧解释并保存查看记录）
r = action("review", r1_id, "保存查看记录", 查看人="甲")
check("甲保存查看记录 ok", r.get("ok"), r.get("message"))
R1_after_view = get("review", r1_id)
check("复核单内嵌查看记录 1 条", len(R1_after_view.get("查看记录", [])) == 1, R1_after_view.get("查看记录"))
views = list_mod("view_record", **{"复核ID": r1_id})
check("查看记录模块可检索到留痕", len(views) >= 1 and views[0].get("查看人") == "甲", views)

# 5. 管理员更正解释并撤回归档旧材料（与甲的确认交叠的前半：撤回先落库）
r = action("prediction", pid, "更正解释", 操作人员="管理员-质检",
           新解释=NEW_TEXT, 更正说明="旧解释关键词误判，发布语义新解释并撤下旧材料")
check("更正解释动作 ok", r.get("ok"), r.get("message"))
corr_msg = r.get("message", "")
check("更正回执含归档联", "复核撤回归档联-" in corr_msg, corr_msg)
check("更正回执声明旧单资格要重核", "要重核" in corr_msg, corr_msg)

rec = call("GET", f"/api/prediction/{pid}/reconcile")[1]
link = rec.get("links", [])[-1] if rec.get("links") else None
check("对账接口返回归档联", link is not None, rec.keys())
link_id = link["id"]
link_no = link.get("联号", f"复核撤回归档联-{link_id:04d}")
check("联单记录旧解释原文", link.get("旧解释") == OLD_TEXT, str(link.get("旧解释"))[:120])
check("联单记录新解释原文", link.get("新解释") == NEW_TEXT, str(link.get("新解释"))[:120])
check("联单旧依据标记归档", link.get("旧依据编号") == old_basis["依据编号"])
archived = rec.get("archived_materials", [])
check("旧材料进入失格清单且新办资格=False",
      any(a.get("依据编号") == old_basis["依据编号"] and a.get("新办资格") is False for a in archived), archived)
claim_map = {c.get("复核ID"): c for c in link.get("领用核对", [])}
check("归档联领用核对包含甲单", r1_id in claim_map, claim_map.keys())
check("甲单在联中资格=要重核", claim_map[r1_id].get("资格状态") == "要重核", claim_map[r1_id])

# 6. 乙从同一预测第一次发起复核 → 只拿到新解释
r = action("prediction", pid, "发起复核", 复核人员="乙", 复核意见="乙首次复核")
check("乙发起复核 ok", r.get("ok"), r.get("message"))
yi_reviews = [x for x in list_mod("review", **{"复核人员": "乙"}) if x.get("预测ID") == pid]
check("乙的复核单已建立", len(yi_reviews) == 1, yi_reviews)
R2 = yi_reviews[0]
new_basis_no = link.get("新依据编号")
check("乙只领取新依据 V2", R2.get("依据版本") == link.get("新版本") == 2
      and R2.get("依据编号") == new_basis_no,
      f"乙={R2.get('依据编号')} V{R2.get('依据版本')} 新={new_basis_no} V{link.get('新版本')}")
check("乙拿到的是新解释原文", (R2.get("依据快照") or {}).get("解释内容") == NEW_TEXT,
      str((R2.get('依据快照') or {}).get('解释内容'))[:120])
check("乙的快照不含旧解释关键词句", "旧模型据此判定" not in json.dumps(R2.get("依据快照"), ensure_ascii=False))
check("乙单资格=可继续", R2.get("资格状态") == "可继续", R2.get("资格状态"))

# 7. 甲中断后重新进入人工复核：用归档联核对办理资格 + 核验自己领的是哪一份
R1_refresh = get("review", r1_id)
check("刷新后甲单仍指向旧依据 V1", R1_refresh.get("依据编号") == old_basis["依据编号"]
      and R1_refresh.get("依据版本") == 1, f"{R1_refresh.get('依据编号')} V{R1_refresh.get('依据版本')}")
check("刷新后甲单旧快照仍可核验原文", (R1_refresh.get("依据快照") or {}).get("解释内容") == OLD_TEXT)
check("重新进入时办理资格=要重核", R1_refresh.get("办理资格") == "要重核"
      and R1_refresh.get("资格状态") == "要重核", R1_refresh.get("办理资格"))
check("甲单带出归档联号", bool(R1_refresh.get("归档联号")), R1_refresh.get("归档联号"))
q = call("GET", f"/api/review/{r1_id}/qualification")[1]
check("资格接口返回要重核", q.get("qualification", {}).get("资格状态") == "要重核", q.get("qualification"))
check("资格接口可重新办理=True", q.get("qualification", {}).get("可重新办理") is True)
link_detail = get("review_link", link_id)
check("归档联详情可查领用核对（更正时点含甲单）", len(link_detail.get("领用核对", [])) >= 1
      and link_detail["领用核对"][0].get("复核ID") == r1_id, link_detail.get("领用核对"))
check("联单核对说明携带联号", link_no in link_detail["领用核对"][0].get("资格说明", ""),
      link_detail["领用核对"][0].get("资格说明"))
# 乙领取后，实时对账应同时看到甲（要重核）与乙（可继续）
rec2 = call("GET", f"/api/prediction/{pid}/reconcile")[1]
live_claims = {c.get("复核ID"): c for c in rec2.get("claimed", [])}
check("乙领取后实时对账含甲单", r1_id in live_claims and live_claims[r1_id].get("资格状态") == "要重核",
      live_claims.get(r1_id))
yi_id = R2["id"]
check("乙领取后实时对账含乙单且可继续", yi_id in live_claims and live_claims[yi_id].get("资格状态") == "可继续",
      live_claims.get(yi_id))

# 8. 撤回与甲确认交叠：甲按自己的领用记录确认旧单（系统留痕真实证据并标记出错件）
r = action("review", r1_id, "确认复核", 复核人员="甲", 最终类别="退款咨询")
check("甲交叠确认动作有回执", r.get("ok"), r.get("message"))
R1_conf = get("review", r1_id)
check("甲旧单状态=已确认（与领用记录一致）", R1_conf.get("status") == "已确认", R1_conf.get("status"))
check("确认时使用证据仍为旧 V1", R1_conf.get("确认依据编号") == old_basis["依据编号"]
      and R1_conf.get("确认依据版本") == 1, (R1_conf.get("确认依据编号"), R1_conf.get("确认依据版本")))
check("旧依据下办结被标记为出错件/可重办", R1_conf.get("abnormal") is True
      and R1_conf.get("需重新办理") is True, (R1_conf.get("abnormal"), R1_conf.get("需重新办理"), R1_conf.get("办结状态")))

# 9. 从甲的单对出错件重新办理 → 新单只绑新解释
r = action("review", r1_id, "重新办理", 办理人="甲", 复核意见="按新解释重核")
check("甲重新办理 ok", r.get("ok"), r.get("message"))
R3 = r.get("entry") or r.get("review") or {}
check("重办生成新复核单", R3.get("id") and R3.get("id") != r1_id, R3.get("id"))
check("重办新单绑定新依据 V2", R3.get("依据编号") == new_basis_no and R3.get("依据版本") == 2,
      f"{R3.get('依据编号')} V{R3.get('依据版本')}")
check("重办新单携带新解释", (R3.get("依据快照") or {}).get("解释内容") == NEW_TEXT)
check("新单记录来源旧单", R3.get("重办来源ID") == r1_id, R3.get("重办来源ID"))
R1_rehandled = get("review", r1_id)
check("甲原单回写重办新单且资格=已重办",
      R1_rehandled.get("重办新单ID") == R3["id"] and R1_rehandled.get("资格状态") == "已重办",
      (R1_rehandled.get("重办新单ID"), R1_rehandled.get("资格状态")))
r3_id = R3["id"]

# 10. 甲办结新单（确认）
r = action("review", r3_id, "确认复核", 复核人员="甲", 最终类别="账单争议")
check("新单确认办结 ok", r.get("ok"), r.get("message"))
R3_done = get("review", r3_id)
check("新单已确认且最终类别=账单争议", R3_done.get("status") == "已确认"
      and R3_done.get("最终类别") == "账单争议", (R3_done.get("status"), R3_done.get("最终类别")))
check("新单确认依据=新 V2", R3_done.get("确认依据编号") == new_basis_no and R3_done.get("确认依据版本") == 2)
P_done = get("prediction", pid)
check("预测结果回写已确认与最终类别", P_done.get("status") == "已确认"
      and P_done.get("复核最终类别") == "账单争议", (P_done.get("status"), P_done.get("复核最终类别")))

# 11. 办结后从审计重开旧材料，核对原解释与实际办结状态
audits = list_mod("audit")
corr_audit = next((a for a in audits if a.get("归档联ID") == link_id
                   and "更正预测解释" in str(a.get("操作类型", ""))), None)
check("审计追踪存在更正归档记录", corr_audit is not None,
      [(a.get("id"), a.get("操作类型"), a.get("归档联ID")) for a in audits][:10])
aid = corr_audit["id"]
check("审计记录内含旧解释快照", corr_audit.get("旧解释快照") == OLD_TEXT)

# 11a. 通用动作通道：审计动作 重开旧材料
r = action("audit", aid, "重开旧材料", 操作人员="审计员-复核")
check("审计重开旧材料动作 ok", r.get("ok"), r.get("message"))
pack = r.get("entry", {}).get("重开材料核对", {})
check("重开核对包含原解释", pack.get("original_explanation") == OLD_TEXT, str(pack.get("original_explanation"))[:100])
comp = pack.get("completion_check", {})
review_states = {x.get("复核ID"): x for x in comp.get("reviews", [])}
check("办结核对覆盖甲旧单与重办新单", r1_id in review_states and r3_id in review_states, review_states.keys())
check("核对显示新单实际办结=已确认/账单争议",
      review_states.get(r3_id, {}).get("单据状态") == "已确认"
      and review_states[r3_id].get("最终类别") == "账单争议", review_states.get(r3_id))
check("核对显示旧单已指向重办新单", review_states.get(r1_id, {}).get("重办新单ID") == r3_id,
      review_states.get(r1_id))

# 11b. 只读语义接口
_, reopen = call("GET", f"/api/audit/reopen?audit_id={aid}")
check("GET /api/audit/reopen 返回旧材料原解释", reopen.get("original_explanation") == OLD_TEXT,
      str(reopen.get("original_explanation"))[:100])
check("重开包 claim_consistency 一致", reopen.get("consistent") is True, reopen.get("claim_consistency"))
check("重开包实际办结状态非空", bool(reopen.get("completion_check", {}).get("实际办结状态")),
      reopen.get("completion_check", {}).get("实际办结状态"))

# 12. 依据历史刷新仍返回旧依据（含归档）
hist = call("GET", f"/api/prediction/{pid}/basis")[1]
versions = hist.get("versions", [])
check("依据历史返回 V1+V2 两个版本", len(versions) == 2
      and [v["版本号"] for v in versions] == [1, 2], [(v["版本号"], v["生效状态"]) for v in versions])
v1_hist = versions[0]
check("历史中 V1 仍可追查且为已归档", v1_hist.get("生效状态") == "已撤回归档"
      and v1_hist.get("解释内容") == OLD_TEXT and bool(v1_hist.get("归档联编号")), v1_hist)

# 13. 别名模块键可用
for key in ("review-link", "archive-link", "复核撤回归档联", "prediction-basis", "view-record"):
    st, res = call("GET", f"/api/{urllib.parse.quote(key, safe='')}?size=5")
    check(f"模块别名 {key} 可列表 (HTTP {st})", st == 200 and "items" in res, str(res)[:120])

# ---------------------------------------------------------------- 场景二：确认先于撤回的交叠顺序 + 退回一致性
print("== 场景二：甲先确认旧单，撤回随后落库；联单仍查出真实资格并可重办；退回与领用一致 ==")
scene2 = f"SCENE2-{int(time.time())}"
OLD2 = "旧解释B：基于关键词「发票」判定为「报销」（V1）"
NEW2 = "新解释B：文本实为发票真伪核验与抬头异议，更正为「票据核验」（V2）"
_, c2 = call("POST", "/api/prediction", {"values": {
    "案例编号": f"CASE-{scene2}", "预测类别": "报销", "置信度": "0.2",
    "登记编号": f"PRED-{scene2}", "预测依据": OLD2}})
P2 = c2["entry"]; pid2 = P2["id"]
_, b2 = call("POST", "/api/basis", {"values": {"预测编号": str(pid2), "解释内容": OLD2, "版本号": 1, "发布人": "管理员"}})
old2_no = b2["entry"]["依据编号"]
r = action("prediction", pid2, "领取依据", 复核人员="丙")
check("场景二丙领取旧依据", r.get("ok"), r.get("message"))
bing = [x for x in list_mod("review", **{"复核人员": "丙"}) if x.get("预测ID") == pid2][0]
bid = bing["id"]
# 丙先按旧依据确认办结（撤回尚未发生）
r = action("review", bid, "确认复核", 复核人员="丙", 最终类别="报销")
check("场景二撤回前丙确认成功", r.get("ok"), r.get("message"))
check("撤回前资格可继续/正常办结", get("review", bid).get("abnormal") is False)
# 管理员随后更正归档
r = action("prediction", pid2, "更正解释", 操作人员="管理员", 新解释=NEW2, 更正说明="顺序交叠验证")
check("场景二更正归档成功", r.get("ok"), r.get("message"))
bing_after = get("review", bid)
check("撤回后已确认旧单在甲的单中查出真实资格=要重核(旧件已办结)",
      bing_after.get("资格状态") in ("要重核", "旧件已办结") and bing_after.get("出错件") is True,
      (bing_after.get("资格状态"), bing_after.get("办结状态"), bing_after.get("出错件")))
# 丙对出错件重办并退回新单（验证退回也与领用记录一致）
r = action("review", bid, "重新办理", 办理人="丙")
check("场景二重办 ok", r.get("ok"), r.get("message"))
R4 = r["entry"]; r4id = R4["id"]
check("场景二新单绑 V2", R4.get("依据版本") == 2 and R4.get("依据编号") != old2_no, R4.get("依据编号"))
r = action("review", r4id, "退回", 复核人员="丙", 退回意见="新解释下仍需补充材料")
check("新单退回 ok", r.get("ok"), r.get("message"))
R4_ret = get("review", r4id)
check("退回状态=已退回且绑定依据不变", R4_ret.get("status") == "已退回"
      and R4_ret.get("依据版本") == 2 and bool(R4_ret.get("退回与领用一致性")), R4_ret.get("status"))
check("退回留痕审计存在", any(a.get("操作类型") == "人工复核退回" for a in list_mod("audit")))
# 审计重开场景二旧材料
rec3 = call("GET", f"/api/prediction/{pid2}/reconcile")[1]
link2 = rec3["links"][-1]
_, reopen2 = call("GET", f"/api/audit/reopen?link={urllib.parse.quote(link2['联号'])}")
check("按联号重开场景二旧解释", reopen2.get("original_explanation") == OLD2, str(reopen2.get("original_explanation"))[:80])
check("场景二办结核对含丙旧单与退回新单",
      {x.get("复核ID") for x in reopen2.get("completion_check", {}).get("reviews", [])} >= {bid, r4id},
      reopen2.get("completion_check", {}).get("reviews"))

# ---------------------------------------------------------------- 场景三：专用 claim 端点与中文模块动作
print("== 场景三：专用 /api/review/claim 与中文动作别名 ==")
scene3 = f"SCENE3-{int(time.time())}"
_, c3 = call("POST", "/api/prediction", {"values": {
    "案例编号": f"CASE-{scene3}", "预测类别": "物流", "置信度": "0.4", "登记编号": f"PRED-{scene3}"}})
pid3 = c3["entry"]["id"]
r = call("POST", "/api/review/claim", {
    "预测编号": str(pid3), "复核人员": "丁", "复核意见": "专用端点领取",
    "新解释": "初始解释：物流轨迹停滞，判定为「配送异常」"})[1]
check("专用 claim 端点 ok 且自动建 V1 依据", r.get("ok") and r.get("review", {}).get("依据版本") == 1, r)
ding = r["review"]
check("专用端点返回的单资格可继续", ding.get("资格状态") == "可继续", ding.get("资格状态"))
# 未知动作应返回 ok=False 而不是 500
st, bad = call("POST", f"/api/review/{ding['id']}/actions", {"action": "不存在的动作"})
check("未知动作优雅失败", st == 200 and bad.get("ok") is False and "不属于" in bad.get("message", ""), bad)
# 不存在的资源详情 404
st, _ = call("GET", "/api/review/999999")
check("不存在复核单 404", st == 404, st)

print(f"\n场景一结果：{len(PASS)} 通过 / {len(FAIL)} 失败")
if FAIL:
    print("失败项：")
    for name, detail in FAIL:
        print(" -", name, "|", str(detail)[:300])
    sys.exit(1)
print("ALL_SCENARIOS_OK")
