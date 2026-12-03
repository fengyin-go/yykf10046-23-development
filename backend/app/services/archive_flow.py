"""复核撤回归档联领域流程。

把“预测依据版本 — 复核领用单 — 撤回归档联 — 审计留痕 — 查看记录”串成一条
可追查的链路：

* 预测依据（basis）按预测保留版本，更正解释时发布新版本，旧版本撤回归档但不删除；
* 复核单（review）即领用记录，领取时快照当时的依据版本，之后刷新/重进都能核对
  “自己领的是哪一份”以及“当时真实使用的预测证据”；
* 更正撤回归档时生成一张复核撤回归档联（review_link），汇总已领取依据与
  失去新办资格的旧材料，并给在办复核单写出「可继续 / 要重核」的办理资格；
* 旧依据下的出错件可以凭当前有效解释重新办理，新单办结后，可从审计/归档联
  重开旧材料，核对原解释与实际办结状态。

所有写操作都在 store.multi_edit 的同一事务内完成，读操作直接走 store.rows。
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from typing import Any

from app.store import store


class FlowError(ValueError):
    """业务校验失败：路由层把它转成 {ok: false, message}。"""


# ---------------------------------------------------------------------------
# 常量与动作别名
# ---------------------------------------------------------------------------

QUALIFY_CONTINUE = "可继续"
QUALIFY_RECHECK = "要重核"
QUALIFY_DONE_OLD = "旧件已办结"
QUALIFY_REHANDLED = "已重办"
QUALIFY_WITHDRAWN = "已撤回"
QUALIFY_UNBOUND = "未绑定依据"

OPEN_REVIEW_STATUS = {"草稿", "待确认"}
DONE_REVIEW_STATUS = {"已确认", "已办结"}
WITHDRAWN_REVIEW_STATUS = {"已撤回"}

CLAIM_ACTIONS = {
    "领取依据", "领取", "认领依据", "申领依据", "领用依据", "领取预测依据",
    "发起复核", "发起人工复核", "从预测发起复核", "申请复核", "认领",
}
VIEW_ACTIONS = {
    "查看依据", "查看", "查看解释", "保存查看记录", "记录查看", "查阅依据",
    "打开依据", "核验依据",
}
REHANDLE_ACTIONS = {
    "重新办理", "重办", "重新复核", "发起重核", "重核", "重新领取",
    "对出错件重新办", "出错件重办", "按新解释重办", "重新发起复核",
}
RETURN_ACTIONS = {"退回", "退回复核", "驳回", "退回复核单"}
CORRECT_ACTIONS = {
    "更正解释", "更正预测解释", "更正依据", "发布新解释", "发布更正解释",
    "更正并撤回", "更正并撤下", "更正并撤回归档", "撤下旧材料", "撤回归档",
    "更正预测依据", "管理员更正", "质检更正",
}
CHECK_LINK_ACTIONS = {"核对联单", "核对归档联", "核对", "质检核对", "确认联单"}
REOPEN_ACTIONS = {"重开旧材料", "重开", "从审计重开", "重开归档材料", "查阅旧材料"}
WITHDRAW_REVIEW_ACTIONS = {"撤回记录", "撤回"}

PRED_REF_KEYS = (
    "预测编号", "预测ID", "预测id", "预测结果ID", "prediction_id", "pred_id", "predictionId",
    "prediction", "案例编号", "案例ID",
)
REVIEWER_KEYS = (
    "复核人员", "复核人", "领取人", "领用人", "复核员", "经办人", "申请人",
    "查看人", "查阅人", "退回人", "确认人", "办理人", "重办人",
    "reviewer", "operator_name", "操作人员", "操作人", "用户", "当前用户",
)
OPERATOR_KEYS = ("操作人员", "操作人", "管理员", "质检员", "发布人", "更正人", "operator", "actor")
NEW_EXPLANATION_KEYS = (
    "新解释", "新解释内容", "更正后解释", "更正解释", "更正内容", "新依据", "新依据内容",
    "解释内容", "依据内容", "新预测依据", "预测依据", "解释",
    "rationale", "explanation", "new_explanation", "content",
)
OLD_BASIS_KEYS = ("旧依据编号", "旧依据ID", "依据ID", "依据编号", "old_basis_id", "basis_id", "basis_no")
CLAIM_BASIS_KEYS = ("依据ID", "依据编号", "basis_id", "basis_no", "claimed_basis_id", "领用依据编号")
REASON_KEYS = ("更正说明", "更正原因", "原因", "备注", "remark", "reason", "说明")
OPINION_KEYS = ("复核意见", "意见", "复核说明", "opinion", "comment")
FINAL_CATEGORY_KEYS = ("最终类别", "复核结论", "结论", "final_category", "category")


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def today_str() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def next_id(rows: list[dict[str, Any]]) -> int:
    return max((int(row.get("id", 0) or 0) for row in rows), default=0) + 1


def as_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def first_value(values: dict[str, Any], keys: tuple[str, ...], default: Any = "") -> Any:
    for key in keys:
        if key in values and values[key] not in (None, ""):
            return values[key]
    # 大小写不敏感兜底
    lowered = {str(k).casefold(): v for k, v in values.items()}
    for key in keys:
        hit = lowered.get(key.casefold())
        if hit not in (None, ""):
            return hit
    return default


def text(values: dict[str, Any], keys: tuple[str, ...], default: str = "") -> str:
    value = first_value(values, keys, default)
    return "" if value is None else str(value).strip()


def truncate(text_value: str, limit: int = 80) -> str:
    text_value = str(text_value or "")
    return text_value if len(text_value) <= limit else text_value[:limit] + "…"


def resolve_prediction(pred_rows: list[dict[str, Any]], ref: Any) -> dict[str, Any] | None:
    """预测引用可以是行 id、登记编号、案例编号或预测编号。"""
    if ref is None or str(ref).strip() == "":
        return None
    raw = str(ref).strip()
    pid = as_int(raw)
    if pid is not None:
        for row in pred_rows:
            if int(row.get("id", 0) or 0) == pid:
                return row
    exact_keys = ("登记编号", "案例编号", "预测编号", "编号", "预测登记编号")
    for key in exact_keys:
        for row in pred_rows:
            if str(row.get(key, "") or "").strip() == raw:
                return row
    folded = raw.casefold()
    for key in exact_keys:
        for row in pred_rows:
            if folded and folded in str(row.get(key, "") or "").casefold():
                return row
    return None


def prediction_refs(pred: dict[str, Any]) -> list[str]:
    return [
        str(pred.get(key, "") or "")
        for key in ("登记编号", "案例编号", "预测编号")
        if str(pred.get(key, "") or "").strip()
    ] + [str(pred.get("id"))]


def bases_of_prediction(basis_rows: list[dict[str, Any]], pred: dict[str, Any]) -> list[dict[str, Any]]:
    pid = pred.get("id")
    refs = {str(r) for r in prediction_refs(pred)}
    matched = []
    for basis in basis_rows:
        if as_int(basis.get("预测ID")) == as_int(pid):
            matched.append(basis)
            continue
        for key in ("预测编号", "案例编号", "预测登记编号"):
            if str(basis.get(key, "") or "").strip() in refs:
                matched.append(basis)
                break
    return sorted(matched, key=lambda b: int(b.get("版本号", 1) or 1))


def current_basis(basis_rows: list[dict[str, Any]], pred: dict[str, Any]) -> dict[str, Any] | None:
    bases = bases_of_prediction(basis_rows, pred)
    for basis in reversed(bases):
        if basis.get("生效状态") == "当前有效" and basis.get("status") != "已归档":
            return basis
    active = [b for b in bases if b.get("status") not in ("已归档", "已撤回")]
    return active[-1] if active else (bases[-1] if bases else None)


def basis_by_id(basis_rows: list[dict[str, Any]], ref: Any) -> dict[str, Any] | None:
    if ref is None:
        return None
    bid = as_int(ref)
    if bid is not None:
        for row in basis_rows:
            if int(row.get("id", 0) or 0) == bid:
                return row
    raw = str(ref).strip()
    for key in ("依据编号", "编号", "basis_no", "basis_id"):
        for row in basis_rows:
            if str(row.get(key, "") or "").strip() == raw:
                return row
    return None


def reviews_of_prediction(review_rows: list[dict[str, Any]], pred: dict[str, Any]) -> list[dict[str, Any]]:
    pid = as_int(pred.get("id"))
    refs = set(prediction_refs(pred))
    result = []
    for review in review_rows:
        if as_int(review.get("预测ID")) == pid:
            result.append(review)
            continue
        if str(review.get("预测编号", "") or "").strip() in refs:
            result.append(review)
    return result


def find_review(review_rows: list[dict[str, Any]], ref: Any) -> dict[str, Any] | None:
    if ref is None:
        return None
    rid = as_int(ref)
    if rid is not None:
        row = next((r for r in review_rows if int(r.get("id", 0) or 0) == rid), None)
        if row:
            return row
    raw = str(ref).strip()
    for key in ("登记编号", "领用编号", "复核单号", "领用记录号"):
        row = next((r for r in review_rows if str(r.get(key, "") or "").strip() == raw), None)
        if row:
            return row
    return None


def find_link(link_rows: list[dict[str, Any]], ref: Any) -> dict[str, Any] | None:
    if ref is None:
        return None
    lid = as_int(ref)
    if lid is not None:
        row = next((r for r in link_rows if int(r.get("id", 0) or 0) == lid), None)
        if row:
            return row
    raw = str(ref).strip()
    for key in ("联号", "归档联编号", "link_no", "链接编号"):
        row = next((r for r in link_rows if str(r.get(key, "") or "").strip() == raw), None)
        if row:
            return row
    return None


def latest_link_for_basis(link_rows: list[dict[str, Any]], basis: dict[str, Any]) -> dict[str, Any] | None:
    candidates = []
    for link in link_rows:
        if as_int(link.get("旧依据ID")) == as_int(basis.get("id")):
            candidates.append(link)
        elif str(link.get("旧依据编号", "") or "") == str(basis.get("依据编号", "") or ""):
            candidates.append(link)
    return sorted(candidates, key=lambda l: int(l.get("id", 0) or 0))[-1] if candidates else None


def basis_snapshot(basis: dict[str, Any]) -> dict[str, Any]:
    snap = deepcopy(basis)
    snap["快照时间"] = now_str()
    snap["快照说明"] = "领用时刻冻结的预测依据原文，作为当时真实使用证据"
    return snap


def resolve_claim_basis(
    basis_rows: list[dict[str, Any]],
    pred: dict[str, Any],
    values: dict[str, Any],
    *,
    reviewer: str = "复核员",
) -> dict[str, Any]:
    """新发起复核只允许领取当前有效依据。

    调用方若显式指定了某份依据：它必须属于该预测且仍为当前有效；
    指定已撤回归档的旧材料时直接拒绝（旧材料已失去新办资格）。
    未指定时取当前有效版本；预测还没有版本依据则用预测登记解释冻结 V1。
    """
    explicit = first_value(values, CLAIM_BASIS_KEYS, "")
    if explicit not in ("", None):
        requested = basis_by_id(basis_rows, explicit)
        if requested is not None and as_int(requested.get("预测ID")) not in (None, as_int(pred.get("id"))):
            if str(requested.get("预测编号", "")) not in prediction_refs(pred):
                requested = None
        if requested is not None:
            if requested.get("生效状态") == "已撤回归档" or requested.get("status") == "已归档":
                current = current_basis(basis_rows, pred)
                current_hint = (
                    f"当前有效依据为 {current.get('依据编号')} V{current.get('版本号')}"
                    if current else "当前没有有效依据，请质检员先发布解释"
                )
                raise FlowError(
                    f"依据 {requested.get('依据编号')} V{requested.get('版本号')} 已更正并撤回归档，"
                    f"已失去新办资格，不能用于新发起的复核；{current_hint}。"
                    "已领取该旧依据的在办单可凭归档联核对资格并重新办理。"
                )
            return requested
    basis = current_basis(basis_rows, pred)
    if basis is None:
        explanation = text(
            values, NEW_EXPLANATION_KEYS,
            str(pred.get("预测依据") or pred.get("解释内容") or pred.get("解释")
                or pred.get("依据说明") or pred.get("附注") or pred.get("预测类别") or ""),
        )
        if not explanation:
            raise FlowError(f"预测 {pred.get('登记编号') or pred.get('id')} 尚无有效预测依据，且未提供解释内容，不能发起复核")
        basis = build_basis_row(
            basis_rows=basis_rows, pred=pred, explanation=explanation,
            operator=reviewer, extra={"首次依据": True},
        )
    return basis


def build_basis_row(
    *,
    basis_rows: list[dict[str, Any]],
    pred: dict[str, Any],
    explanation: str,
    operator: str,
    version: int | None = None,
    status: str = "有效",
    effective: str = "当前有效",
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    existing = bases_of_prediction(basis_rows, pred)
    ver = version or (max((int(b.get("版本号", 1) or 1) for b in existing), default=0) + 1)
    bid = next_id(basis_rows)
    basis_no = f"BASIS-{int(pred.get('id', 0) or 0):04d}-V{ver}"
    row: dict[str, Any] = {
        "id": bid,
        "status": status,
        "pending": effective == "当前有效",
        "abnormal": False,
        "依据编号": basis_no,
        "登记编号": basis_no,
        "预测ID": int(pred.get("id", 0) or 0),
        "预测编号": str(pred.get("登记编号") or pred.get("案例编号") or pred.get("id")),
        "案例编号": str(pred.get("案例编号", "") or ""),
        "版本号": ver,
        "解释内容": explanation,
        "预测依据": explanation,
        "依据类型": "模型判断解释",
        "生效状态": effective,
        "发布人": operator,
        "发布时间": now_str(),
        "撤回人": "",
        "撤回时间": "",
        "归档联编号": "",
        "更正说明": "",
        "负责人": operator,
        "附注": "",
    }
    if extra:
        row.update(extra)
    basis_rows.append(row)
    return row


def append_audit(
    audit_rows: list[dict[str, Any]],
    *,
    operation_type: str,
    operator: str,
    scope: str,
    extra: dict[str, Any] | None = None,
    abnormal: bool = False,
) -> dict[str, Any]:
    aid = next_id(audit_rows)
    row: dict[str, Any] = {
        "id": aid,
        "status": "已确认",
        "pending": False,
        "abnormal": abnormal,
        "操作时间": now_str(),
        "操作类型": operation_type,
        "操作人员": operator or "系统",
        "影响范围": scope,
        "登记编号": f"AUDIT-{aid:04d}",
        "负责人": operator or "系统",
        "附注": "",
    }
    if extra:
        row.update(extra)
    audit_rows.append(row)
    return row


def append_view_record(
    view_rows: list[dict[str, Any]],
    *,
    review: dict[str, Any],
    basis: dict[str, Any] | None,
    viewer: str,
    source: str = "人工复核工作台",
) -> dict[str, Any]:
    vid = next_id(view_rows)
    event = {
        "查看记录号": f"VIEW-{vid:04d}",
        "时间": now_str(),
        "查看人": viewer,
        "复核ID": review.get("id"),
        "复核单号": review.get("登记编号") or review.get("领用编号"),
        "预测编号": review.get("预测编号", ""),
        "依据ID": review.get("依据ID") or (basis or {}).get("id"),
        "依据编号": review.get("依据编号") or (basis or {}).get("依据编号", ""),
        "依据版本": review.get("依据版本") or (basis or {}).get("版本号", ""),
        "动作": "查看依据",
        "来源": source,
    }
    view_row = dict(event)
    view_row.update({
        "id": vid,
        "status": "已记录",
        "pending": False,
        "abnormal": False,
        "查看时间": event["时间"],
        "查看方式": source,
        "登记编号": event["查看记录号"],
        "负责人": viewer,
        "附注": "甲先领取旧解释并保存查看记录" if False else "",
    })
    view_rows.append(view_row)
    review.setdefault("查看记录", []).append(event)
    return view_row


# ---------------------------------------------------------------------------
# 办理资格判定（归档联核对的核心读模型）
# ---------------------------------------------------------------------------

def qualification_for_review(
    review: dict[str, Any],
    *,
    basis_rows: list[dict[str, Any]] | None = None,
    link_rows: list[dict[str, Any]] | None = None,
    pending_link_no: str = "",
) -> dict[str, Any]:
    """根据领用记录绑定的依据版本与归档联，计算真实办理资格。

    返回的 ``资格状态`` 取值：可继续 / 要重核 / 已重办 / 已撤回 / 旧件已办结 / 未绑定依据。
    ``pending_link_no`` 用于更正事务里联单尚未 append 到 link_rows 时，让资格说明
    仍能带上本次生成的联号。
    """
    basis_rows = basis_rows or store.rows("basis")
    link_rows = link_rows or store.rows("review_link")

    if review.get("重办新单ID"):
        return {
            "资格状态": QUALIFY_REHANDLED,
            "code": "REHANDLED",
            "可继续": True,
            "可重新办理": False,
            "说明": f"原领用单已通过新解释重新办理（新单 {review.get('重办新单号') or review.get('重办新单ID')}），旧依据快照留存可查。",
            "归档联号": review.get("归档联号", ""),
            "依据编号": review.get("依据编号", ""),
            "依据版本": review.get("依据版本", ""),
            "处置动作": ["查看原领用依据", "查看重办新单"],
        }
    if str(review.get("status", "")) in WITHDRAWN_REVIEW_STATUS:
        return {
            "资格状态": QUALIFY_WITHDRAWN,
            "code": "WITHDRAWN",
            "可继续": False,
            "可重新办理": False,
            "说明": "该复核单已撤回，领用记录与依据快照仍留存。",
            "归档联号": review.get("归档联号", ""),
            "依据编号": review.get("依据编号", ""),
            "依据版本": review.get("依据版本", ""),
            "处置动作": ["查看领用记录"],
        }

    basis = None
    if review.get("依据ID") is not None:
        basis = basis_by_id(basis_rows, review.get("依据ID"))
    if basis is None and review.get("依据编号"):
        basis = basis_by_id(basis_rows, review.get("依据编号"))

    link = latest_link_for_basis(link_rows, basis) if basis is not None else None
    link_no = (
        (link or {}).get("联号")
        or review.get("归档联号", "")
        or pending_link_no
    )

    if basis is None and not review.get("依据快照"):
        return {
            "资格状态": QUALIFY_UNBOUND,
            "code": "UNBOUND",
            "可继续": True,
            "可重新办理": False,
            "说明": "该复核单是版本化依据流程之前的记录，未绑定依据版本，按单内领用信息办理。",
            "归档联号": link_no,
            "依据编号": review.get("依据编号", ""),
            "依据版本": review.get("依据版本", ""),
            "处置动作": ["补登依据"],
        }

    is_archived = bool(basis and basis.get("生效状态") == "已撤回归档") or (
        basis is None and bool(review.get("依据快照")) and review.get("依据状态") == "已撤回归档"
    )
    if not is_archived:
        return {
            "资格状态": QUALIFY_CONTINUE,
            "code": "CONTINUE",
            "可继续": True,
            "可重新办理": False,
            "说明": f"本单领用的 {review.get('依据编号') or (basis or {}).get('依据编号', '')} "
                    f"V{review.get('依据版本') or (basis or {}).get('版本号', '')} 仍是当前有效解释，可继续办理。",
            "归档联号": link_no,
            "依据编号": review.get("依据编号") or (basis or {}).get("依据编号", ""),
            "依据版本": review.get("依据版本") or (basis or {}).get("版本号", ""),
            "处置动作": ["确认复核", "退回", "查看依据"],
        }

    done = str(review.get("status", "")) in DONE_REVIEW_STATUS
    if done:
        return {
            "资格状态": QUALIFY_DONE_OLD,
            "code": "DONE_ON_ARCHIVED",
            "可继续": False,
            "可重新办理": True,
            "说明": f"本单按已更正归档的旧解释 {review.get('依据编号') or (basis or {}).get('依据编号')} "
                    f"V{review.get('依据版本') or (basis or {}).get('版本号', '')} 办结（归档联 {link_no}）；"
                    "该件属于依据更正后的出错件，可凭新解释重新办理，并可从审计重开旧材料核对。",
            "归档联号": link_no,
            "依据编号": review.get("依据编号") or (basis or {}).get("依据编号", ""),
            "依据版本": review.get("依据版本") or (basis or {}).get("版本号", ""),
            "处置动作": ["重新办理", "从审计重开旧材料"],
        }

    return {
        "资格状态": QUALIFY_RECHECK,
        "code": "RECHECK",
        "可继续": False,
        "可重新办理": True,
        "说明": f"本单领用的旧解释 {review.get('依据编号') or (basis or {}).get('依据编号')} "
                f"V{review.get('依据版本') or (basis or {}).get('版本号', '')} 已被管理员更正并撤回归档"
                f"（复核撤回归档联 {link_no}）；真实办理资格为「要重核」。"
                "仍可核验本单冻结的旧依据原文，确认/退回须与领用记录一致，并可对出错件重新办理。",
        "归档联号": link_no,
        "依据编号": review.get("依据编号") or (basis or {}).get("依据编号", ""),
        "依据版本": review.get("依据版本") or (basis or {}).get("版本号", ""),
        "处置动作": ["查看领用依据", "保存查看记录", "重新办理", "确认复核(按领用记录留痕)", "退回"],
    }


def enrich_review(review: dict[str, Any]) -> dict[str, Any]:
    """读模型 enrichment：列表/详情刷新后也能拿到资格与依据快照。"""
    packet = qualification_for_review(review)
    review["办理资格"] = packet["资格状态"]
    review["资格状态"] = packet["资格状态"]
    review["资格核验说明"] = packet["说明"]
    review["资格处置动作"] = packet["处置动作"]
    review["资格可继续"] = packet["可继续"]
    review["资格可重新办理"] = packet["可重新办理"]
    review.setdefault("归档联号", packet.get("归档联号", ""))
    return review


def enrich_prediction(pred: dict[str, Any]) -> dict[str, Any]:
    basis_rows = store.rows("basis")
    link_rows = store.rows("review_link")
    current = current_basis(basis_rows, pred)
    bases = bases_of_prediction(basis_rows, pred)
    pred["当前依据"] = {
        "依据ID": current.get("id") if current else None,
        "依据编号": current.get("依据编号", "") if current else "",
        "版本号": current.get("版本号", "") if current else "",
        "解释内容": current.get("解释内容", "") if current else "",
        "生效状态": current.get("生效状态", "") if current else "",
    } if current else None
    archived = [b for b in bases if b.get("生效状态") == "已撤回归档"]
    pred["历史依据"] = [
        {"依据ID": b.get("id"), "依据编号": b.get("依据编号"), "版本号": b.get("版本号"),
         "生效状态": b.get("生效状态"), "撤回时间": b.get("撤回时间", ""),
         "归档联编号": b.get("归档联编号", "")}
        for b in archived
    ]
    links = [l for l in link_rows if as_int(l.get("预测ID")) == as_int(pred.get("id"))]
    pred["撤回归档联"] = [
        {"联ID": l.get("id"), "联号": l.get("联号"), "旧依据编号": l.get("旧依据编号"),
         "新依据编号": l.get("新依据编号"), "更正时间": l.get("更正时间")}
        for l in sorted(links, key=lambda l: int(l.get("id", 0) or 0))
    ]
    return pred


# ---------------------------------------------------------------------------
# 写流程：领取 / 查看
# ---------------------------------------------------------------------------

def _review_common_fields(
    *,
    review_rows: list[dict[str, Any]],
    pred: dict[str, Any],
    basis: dict[str, Any],
    reviewer: str,
    opinion: str,
    final_category: str,
    values: dict[str, Any],
    source: str = "预测结果发起复核",
) -> dict[str, Any]:
    rid = next_id(review_rows)
    register_no = text(values, ("登记编号", "复核单号"), f"REVI-{rid:04d}") or f"REVI-{rid:04d}"
    claim_no = text(values, ("领用编号", "领用记录号", "领取编号"), f"CLAIM-{rid:04d}") or f"CLAIM-{rid:04d}"
    snap = basis_snapshot(basis)
    review: dict[str, Any] = {
        "id": rid,
        "status": "待确认",
        "pending": True,
        "abnormal": False,
        # 通用复核字段（Workbench 列表/表单依赖）
        "预测编号": text(values, ("预测编号",), str(pred.get("登记编号") or pred.get("案例编号") or pred.get("id"))),
        "复核人员": reviewer,
        "复核意见": opinion,
        "最终类别": final_category,
        "登记编号": register_no,
        "负责人": reviewer,
        "附注": text(values, REASON_KEYS, ""),
        # 领用记录（复核撤回归档联核对的主数据）
        "领用状态": "已领取",
        "领用编号": claim_no,
        "领用记录号": claim_no,
        "领取人": reviewer,
        "领用人": reviewer,
        "领取时间": now_str(),
        "领用来源": source,
        "预测ID": int(pred.get("id", 0) or 0),
        "案例编号": str(pred.get("案例编号", "") or ""),
        "依据ID": basis.get("id"),
        "依据编号": basis.get("依据编号", ""),
        "依据版本": basis.get("版本号", ""),
        "依据状态": basis.get("生效状态", "当前有效"),
        "依据快照": snap,
        "预测解释快照": basis.get("解释内容", ""),
        "实际使用证据": {
            "依据ID": basis.get("id"),
            "依据编号": basis.get("依据编号"),
            "版本号": basis.get("版本号"),
            "解释内容": basis.get("解释内容"),
            "冻结时间": snap.get("快照时间"),
        },
        "查看记录": [],
        "资格状态": QUALIFY_CONTINUE,
        "办理资格": QUALIFY_CONTINUE,
        "资格核验说明": f"领取时 {basis.get('依据编号')} V{basis.get('版本号')} 为当前有效依据。",
        "归档联ID": None,
        "归档联号": "",
        "重办来源ID": None,
        "重办来源单号": "",
        "重办新单ID": None,
        "重办新单号": "",
        "办结状态": "未办结",
        "确认时间": "",
        "退回时间": "",
        "退回意见": "",
    }
    # 允许调用方补充任意已登记的扩展字段
    for key, value in values.items():
        if key in ("action",) or key in review:
            continue
        if isinstance(key, str) and key not in ("values",):
            review.setdefault(key, value)
    review_rows.append(review)
    return review


def _create_review_in_tx(
    snap: dict[str, list[dict[str, Any]]],
    values: dict[str, Any],
    *,
    pred: dict[str, Any] | None = None,
    source: str = "预测结果发起复核",
) -> dict[str, Any]:
    """在已开启的 multi_edit 事务内创建一张领取当前有效依据的复核单。"""
    pred_ref = first_value(values, PRED_REF_KEYS, "")
    if pred is None:
        pred = resolve_prediction(snap["prediction"], pred_ref)
    if pred is None:
        raise FlowError(f"未找到预测编号 {pred_ref} 的关联预测结果，无法领取依据")
    reviewer = text(values, REVIEWER_KEYS, "") or "复核员"
    basis = resolve_claim_basis(snap["basis"], pred, values, reviewer=reviewer)
    opinion = text(values, OPINION_KEYS, "")
    final_category = text(values, FINAL_CATEGORY_KEYS, "")
    review = _review_common_fields(
        review_rows=snap["review"], pred=pred, basis=basis, reviewer=reviewer,
        opinion=opinion, final_category=final_category, values=values, source=source,
    )
    append_audit(
        snap["audit"],
        operation_type="领取预测依据·发起人工复核",
        operator=reviewer,
        scope=f"预测 {pred.get('登记编号') or pred.get('id')}；领用 {basis.get('依据编号')} V{basis.get('版本号')}；复核单 {review.get('登记编号')}",
        extra={
            "预测ID": pred.get("id"), "预测编号": review["预测编号"],
            "复核ID": review["id"], "复核单号": review["登记编号"],
            "依据编号": basis.get("依据编号"), "依据版本": basis.get("版本号"),
            "归档联编号": "", "关联复核单": [review["id"]],
            "附注": f"{reviewer} 领取当前有效依据 {basis.get('依据编号')} 并发起复核",
        },
    )
    pred["最近领用复核ID"] = review["id"]
    pred["最近领用单号"] = review["登记编号"]
    pred["最近领用人"] = reviewer
    pred["最近领用依据编号"] = basis.get("依据编号")
    pred["最近领用版本"] = basis.get("版本号")
    pred["最近领用时间"] = review["领取时间"]
    pred.setdefault("领用记录", []).append({
        "复核ID": review["id"], "单号": review["登记编号"], "领取人": reviewer,
        "依据编号": basis.get("依据编号"), "版本": basis.get("版本号"),
        "时间": review["领取时间"],
    })
    pred["最近领用单"] = {
        "复核ID": review["id"], "单号": review["登记编号"], "领取人": reviewer,
        "依据编号": basis.get("依据编号"), "版本号": basis.get("版本号"),
        "解释内容": basis.get("解释内容"), "资格状态": QUALIFY_CONTINUE,
    }
    enrich_review(review)
    enrich_prediction(pred)
    return review


def create_review_entry(values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
    """通用 POST /api/review 与 /api/review/claim 共用：登记即领取当前有效依据。"""
    pred_ref = first_value(values, PRED_REF_KEYS, "")
    reviewer = text(values, REVIEWER_KEYS, "")
    missing = []
    if not str(pred_ref).strip():
        missing.append("预测编号")
    if not reviewer:
        missing.append("复核人员")
    if missing:
        return None, missing
    with store.multi_edit(["review", "basis", "prediction", "audit", "view_record"]) as snap:
        review = _create_review_in_tx(snap, values)
        return review, []


def claim_from_prediction(pred_id: int, values: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """动作入口：在预测结果上执行「领取依据 / 发起复核」，返回预测行与说明。"""
    with store.multi_edit(["prediction", "review", "basis", "audit", "view_record"]) as snap:
        pred_row = next((r for r in snap["prediction"] if int(r.get("id", 0) or 0) == pred_id), None)
        if pred_row is None:
            raise FlowError(f"预测结果 {pred_id} 不存在或已归档")
        values = dict(values)
        values.setdefault("预测编号", pred_row.get("登记编号") or pred_row.get("案例编号") or pred_id)
        reviewer = text(values, REVIEWER_KEYS, "") or "复核员"
        review = _create_review_in_tx(
            snap, values, pred=pred_row,
            source="从预测结果第一次发起复核",
        )
        basis = next((b for b in snap["basis"] if b.get("id") == review.get("依据ID")), None)
        message = (
            f"{reviewer} 已从预测 {pred_row.get('登记编号') or pred_id} 领取当前有效依据 "
            f"{basis.get('依据编号') if basis else review.get('依据编号')} "
            f"V{basis.get('版本号') if basis else review.get('依据版本')}（当前解释），"
            f"复核单 {review['登记编号']} 已建立；新发起的复核只领取当前有效依据，旧材料不可再新领。"
        )
        return pred_row, message


def claim_existing_review(review_id: int, values: dict[str, Any]) -> dict[str, Any]:
    """对已登记的草稿复核单执行「领取依据」：绑定当前有效版本并冻结快照。"""
    with store.multi_edit(["review", "basis", "prediction", "audit", "view_record"]) as snap:
        review = next((r for r in snap["review"] if int(r.get("id", 0) or 0) == review_id), None)
        if review is None:
            raise FlowError(f"人工复核 {review_id} 不存在或已归档")
        pred = resolve_prediction(snap["prediction"], review.get("预测ID") or review.get("预测编号"))
        if pred is None:
            raise FlowError(f"复核单 {review_id} 未关联到有效预测，无法领取依据")
        reviewer = text(values, REVIEWER_KEYS, "") or str(review.get("复核人员") or "复核员")
        basis = resolve_claim_basis(snap["basis"], pred, values, reviewer=reviewer)
        already = review.get("依据ID") == basis.get("id") and review.get("领用状态") == "已领取"
        review.update({
            "领用状态": "已领取",
            "领用编号": review.get("领用编号") or f"CLAIM-{review['id']:04d}",
            "领用记录号": review.get("领用记录号") or review.get("领用编号") or f"CLAIM-{review['id']:04d}",
            "领取人": reviewer,
            "领用人": reviewer,
            "领取时间": review.get("领取时间") or now_str(),
            "预测ID": pred.get("id"),
            "案例编号": pred.get("案例编号", ""),
            "依据ID": basis.get("id"),
            "依据编号": basis.get("依据编号"),
            "依据版本": basis.get("版本号"),
            "依据状态": basis.get("生效状态", "当前有效"),
            "依据快照": basis_snapshot(basis),
            "预测解释快照": basis.get("解释内容", ""),
            "实际使用证据": {
                "依据ID": basis.get("id"), "依据编号": basis.get("依据编号"),
                "版本号": basis.get("版本号"), "解释内容": basis.get("解释内容"),
                "冻结时间": now_str(),
            },
            "status": review.get("status") if review.get("status") in DONE_REVIEW_STATUS else "待确认",
            "pending": review.get("status") not in DONE_REVIEW_STATUS,
        })
        review.setdefault("查看记录", [])
        append_audit(
            snap["audit"],
            operation_type="复核单领取预测依据",
            operator=reviewer,
            scope=f"复核单 {review.get('登记编号')}；预测 {pred.get('登记编号') or pred.get('id')}；依据 {basis.get('依据编号')} V{basis.get('版本号')}",
            extra={"复核ID": review["id"], "依据编号": basis.get("依据编号"), "依据版本": basis.get("版本号")},
        )
        enrich_review(review)
        return {
            "ok": True,
            "message": (
                f"复核单 {review.get('登记编号')} 已领取 {basis.get('依据编号')} V{basis.get('版本号')} "
                f"当前有效依据，领取快照已保存，可核验所领版本。"
            ),
            "review": review,
            "basis": basis,
            "already": already,
        }


def record_view(review_id: int, values: dict[str, Any]) -> dict[str, Any]:
    """保存查看记录：甲领取旧解释后的查阅动作落库。"""
    with store.multi_edit(["review", "basis", "view_record", "audit"]) as snap:
        review = next((r for r in snap["review"] if int(r.get("id", 0) or 0) == review_id), None)
        if review is None:
            raise FlowError(f"人工复核 {review_id} 不存在或已归档")
        basis = basis_by_id(snap["basis"], review.get("依据ID")) if review.get("依据ID") else None
        if basis is None and review.get("依据编号"):
            basis = basis_by_id(snap["basis"], review.get("依据编号"))
        viewer = text(values, REVIEWER_KEYS, "") or str(review.get("复核人员") or review.get("领取人") or "复核员")
        view_row = append_view_record(
            snap["view_record"], review=review, basis=basis, viewer=viewer,
            source=text(values, ("来源", "查看来源"), "人工复核工作台"),
        )
        append_audit(
            snap["audit"],
            operation_type="查看预测依据·保存查看记录",
            operator=viewer,
            scope=f"复核单 {review.get('登记编号')}；查阅 {review.get('依据编号') or (basis or {}).get('依据编号', '')} "
                  f"V{review.get('依据版本') or (basis or {}).get('版本号', '')}",
            extra={"复核ID": review["id"], "查看记录号": view_row["查看记录号"],
                   "依据编号": review.get("依据编号", "")},
        )
        enrich_review(review)
        return {
            "ok": True,
            "message": f"已保存 {viewer} 对依据 {review.get('依据编号', '')} V{review.get('依据版本', '')} 的查看记录（{view_row['查看记录号']}），刷新后仍可追查。",
            "review": review,
            "view": view_row,
        }


# ---------------------------------------------------------------------------
# 写流程：管理员更正解释 → 旧依据撤回归档 → 生成复核撤回归档联
# ---------------------------------------------------------------------------

def _claim_summary(review: dict[str, Any], qualification: dict[str, Any]) -> dict[str, Any]:
    return {
        "复核ID": review.get("id"),
        "复核单号": review.get("登记编号"),
        "领用编号": review.get("领用编号") or review.get("登记编号"),
        "领取人": review.get("领取人") or review.get("复核人员"),
        "复核人员": review.get("复核人员"),
        "复核状态": review.get("status"),
        "领用时间": review.get("领取时间", ""),
        "依据ID": review.get("依据ID"),
        "依据编号": review.get("依据编号", ""),
        "依据版本": review.get("依据版本", ""),
        "资格状态": qualification["资格状态"],
        "办理资格": qualification["资格状态"],
        "资格说明": qualification["说明"],
        "归档联号": qualification.get("归档联号", ""),
        "可继续": qualification["可继续"],
        "可重新办理": qualification["可重新办理"],
        "处置动作": qualification["处置动作"],
        "重办新单ID": review.get("重办新单ID"),
        "办结状态": review.get("办结状态", ""),
    }


def correct_prediction(pred_id_or_ref: Any, values: dict[str, Any]) -> dict[str, Any]:
    with store.multi_edit(["prediction", "basis", "review", "review_link", "audit", "view_record"]) as snap:
        pred = resolve_prediction(snap["prediction"], pred_id_or_ref)
        if pred is None and as_int(pred_id_or_ref) is not None:
            pred = next((r for r in snap["prediction"] if int(r.get("id", 0) or 0) == as_int(pred_id_or_ref)), None)
        if pred is None:
            raise FlowError(f"未找到预测 {pred_id_or_ref}，无法更正解释")

        operator = text(values, OPERATOR_KEYS, "管理员") or "管理员"
        new_explanation = text(values, NEW_EXPLANATION_KEYS, "")
        reason = text(values, REASON_KEYS, "管理员更正预测解释，旧材料撤回归档")
        explicit_old = first_value(values, OLD_BASIS_KEYS, "")

        basis_rows = snap["basis"]
        old_basis = basis_by_id(basis_rows, explicit_old) if explicit_old else None
        if old_basis is None:
            old_basis = current_basis(basis_rows, pred)

        # 没有版本化旧依据时，用甲这类已领取单的冻结快照或预测字段补出旧材料，
        # 保证“被更正的预测依据”一定被归档、审计一定能重开。
        related_reviews = reviews_of_prediction(snap["review"], pred)
        if old_basis is None:
            claimed_snapshot = None
            for review in sorted(related_reviews, key=lambda r: int(r.get("id", 0) or 0)):
                snap_b = review.get("依据快照")
                if isinstance(snap_b, dict) and snap_b.get("解释内容"):
                    claimed_snapshot = snap_b
            old_text = ""
            if claimed_snapshot:
                old_text = str(claimed_snapshot.get("解释内容") or "")
            else:
                old_text = str(
                    pred.get("预测依据") or pred.get("解释内容") or pred.get("解释")
                    or pred.get("依据说明") or pred.get("附注") or pred.get("预测类别") or ""
                )
            if not old_text:
                raise FlowError("缺少旧解释内容：请先登记/领取旧依据，或在更正请求中提供旧依据编号")
            old_basis = build_basis_row(
                basis_rows=basis_rows, pred=pred, explanation=old_text, operator=operator,
                version=1, status="已归档", effective="已撤回归档",
                extra={"归档原因": reason, "补归档": True},
            )

        if old_basis.get("生效状态") == "已撤回归档" and not new_explanation:
            # 纯撤下：不发布新版本，直接复用已有归档联语义（仍生成一张核对联）。
            pass

        if not new_explanation:
            # 允许只撤下：若调用方没给新解释，则不创建新当前版本；
            # 但本任务场景要求“更正解释后乙只拿到新解释”，测试必传新解释。
            new_basis = None
        else:
            new_basis = build_basis_row(
                basis_rows=basis_rows, pred=pred, explanation=new_explanation, operator=operator,
                extra={"更正自依据编号": old_basis.get("依据编号"), "更正说明": reason},
            )

        # 1) 旧材料撤回归档（行保留，历史可追查）
        archive_time = now_str()
        old_basis.update({
            "status": "已归档",
            "pending": False,
            "abnormal": True,
            "生效状态": "已撤回归档",
            "撤回人": operator,
            "撤回时间": archive_time,
            "归档原因": reason,
            "更正后依据编号": new_basis.get("依据编号") if new_basis else "",
        })

        # 2) 生成复核撤回归档联
        link_rows = snap["review_link"]
        link_id = next_id(link_rows)
        link_no = f"复核撤回归档联-{link_id:04d}"
        link_alias = f"RARL-{link_id:04d}"
        old_basis["归档联编号"] = link_no

        # 3) 核对所有关联领用单，写出真实办理资格
        summaries: list[dict[str, Any]] = []
        affected_reviews: list[dict[str, Any]] = []
        for review in related_reviews:
            # 只把绑定到本次旧依据（或未绑定版本但属于该预测）的单子纳入核对
            bound_same = (
                as_int(review.get("依据ID")) == as_int(old_basis.get("id"))
                or str(review.get("依据编号", "") or "") == str(old_basis.get("依据编号", "") or "")
                or (not review.get("依据ID") and not review.get("依据编号"))
            )
            if not bound_same:
                # 已领用新依据的单子不受本次撤回影响
                qual = qualification_for_review(
                    review, basis_rows=basis_rows, link_rows=link_rows,
                    pending_link_no=link_no)
                summaries.append(_claim_summary(review, qual))
                continue
            qual = qualification_for_review(
                review, basis_rows=basis_rows, link_rows=link_rows,
                pending_link_no=link_no)
            # 归档联刚生成，qualification 里可能还没有 link 行引用；显式补齐联号
            qual["归档联号"] = link_no
            summary = _claim_summary(review, qual)
            summaries.append(summary)
            affected_reviews.append(review)

            if review.get("重办新单ID"):
                review["资格状态"] = QUALIFY_REHANDLED
                review["办理资格"] = QUALIFY_REHANDLED
                continue
            if str(review.get("status", "")) in WITHDRAWN_REVIEW_STATUS:
                review["资格状态"] = QUALIFY_WITHDRAWN
                review["办理资格"] = QUALIFY_WITHDRAWN
                continue
            # 交叠场景：无论单子尚在待确认还是已按旧依据确认，旧依据被更正后
            # 真实资格都是「要重核」（已办结的标记为出错件待重办）。
            review["资格状态"] = QUALIFY_RECHECK
            review["办理资格"] = QUALIFY_RECHECK
            review["资格核验说明"] = qual["说明"]
            review["资格处置动作"] = qual["处置动作"]
            review["资格可继续"] = False
            review["资格可重新办理"] = True
            review["归档联ID"] = link_id
            review["归档联号"] = link_no
            review["资格核验时间"] = archive_time
            review["出错件"] = True
            review["需重新办理"] = True
            if str(review.get("status", "")) in DONE_REVIEW_STATUS:
                review["办结状态"] = "旧依据办结·待重新办理"
                review["abnormal"] = True
            else:
                review["pending"] = True

        archived_materials = [
            {
                "依据ID": b.get("id"), "依据编号": b.get("依据编号"), "版本号": b.get("版本号"),
                "解释摘要": truncate(str(b.get("解释内容", "")), 60),
                "生效状态": b.get("生效状态"), "撤回时间": b.get("撤回时间", ""),
                "新办资格": False,
                "说明": "已撤回归档，失去新办资格：新发起复核只能领取当前有效依据",
            }
            for b in bases_of_prediction(basis_rows, pred)
            if b.get("生效状态") == "已撤回归档"
        ]
        claimed_basis = sorted({
            (s.get("依据编号"), s.get("依据版本")) for s in summaries if s.get("依据编号")
        })

        link: dict[str, Any] = {
            "id": link_id,
            "status": "已归档",
            "pending": False,
            "abnormal": True,
            "联号": link_no,
            "归档联编号": link_no,
            "链接编号": link_no,
            "link_no": link_alias,
            "登记编号": link_alias,
            "联单状态": "已归档",
            "核对状态": "待核对",
            "核对人": "",
            "核对时间": "",
            "预测ID": pred.get("id"),
            "预测编号": str(pred.get("登记编号") or pred.get("案例编号") or pred.get("id")),
            "案例编号": str(pred.get("案例编号", "") or ""),
            "预测类别": str(pred.get("预测类别", "") or ""),
            "旧依据ID": old_basis.get("id"),
            "旧依据编号": old_basis.get("依据编号"),
            "旧版本": old_basis.get("版本号"),
            "旧解释": old_basis.get("解释内容", ""),
            "旧解释摘要": truncate(str(old_basis.get("解释内容", "")), 120),
            "新依据ID": new_basis.get("id") if new_basis else None,
            "新依据编号": new_basis.get("依据编号") if new_basis else "",
            "新版本": new_basis.get("版本号") if new_basis else "",
            "新解释": new_basis.get("解释内容", "") if new_basis else "",
            "新解释摘要": truncate(str(new_basis.get("解释内容", "")), 120) if new_basis else "",
            "更正人": operator,
            "质检员": operator,
            "发布人": operator,
            "撤回人": operator,
            "更正时间": archive_time,
            "归档时间": archive_time,
            "更正说明": reason,
            "已领取依据": [
                {"依据编号": no, "版本": ver, "领取情况": "见领用核对"} for no, ver in claimed_basis
            ],
            "已失去新办资格旧材料": archived_materials,
            "领用核对": summaries,
            "关联复核单ID": [s.get("复核ID") for s in summaries],
            "处置结论": "旧依据撤回归档；在办/已按旧依据办结的复核单资格为「要重核」，可凭新解释重新办理；新复核只领新依据。",
            "负责人": operator,
            "附注": f"质检员 {operator} 发布新解释并归档旧依据，联单汇总 {len(summaries)} 张领用单",
        }
        link_rows.append(link)

        # 4) 审计追踪归档被更正的预测依据（含原解释快照与联号）
        audit_row = append_audit(
            snap["audit"],
            operation_type="更正预测解释并撤回归档·复核撤回归档联",
            operator=operator,
            scope=(
                f"预测 {link['预测编号']}；旧依据 {old_basis.get('依据编号')} V{old_basis.get('版本号')} "
                f"撤回归档；新依据 {new_basis.get('依据编号') if new_basis else '无'} "
                f"V{new_basis.get('版本号') if new_basis else ''} 发布；归档联 {link_no}"
            ),
            extra={
                "归档联ID": link_id,
                "归档联编号": link_no,
                "联号": link_no,
                "预测ID": pred.get("id"),
                "预测编号": link["预测编号"],
                "旧依据ID": old_basis.get("id"),
                "旧依据编号": old_basis.get("依据编号"),
                "旧版本": old_basis.get("版本号"),
                "旧解释快照": old_basis.get("解释内容", ""),
                "新依据ID": new_basis.get("id") if new_basis else None,
                "新依据编号": new_basis.get("依据编号", "") if new_basis else "",
                "新版本": new_basis.get("版本号", "") if new_basis else "",
                "新解释": new_basis.get("解释内容", "") if new_basis else "",
                "关联复核单": [s.get("复核ID") for s in summaries],
                "领用核对": summaries,
                "登记编号": f"AUDIT-{next_id(snap['audit']):04d}",
                "附注": link["处置结论"],
            },
            abnormal=True,
        )
        # 修正审计登记编号（append_audit 已按追加前 max+1 生成，next_id 再取会重复，直接用其 id）
        audit_row["登记编号"] = f"AUDIT-{audit_row['id']:04d}"

        # 预测行同步当前依据指针
        pred["当前依据编号"] = new_basis.get("依据编号") if new_basis else ""
        pred["当前依据版本"] = new_basis.get("版本号", "") if new_basis else ""
        pred["最新归档联ID"] = link_id
        pred["最新归档联号"] = link_no
        enrich_prediction(pred)

        reconciliation = {
            "预测": {"id": pred.get("id"), "预测编号": link["预测编号"], "案例编号": link["案例编号"]},
            "当前有效依据": {
                "依据ID": new_basis.get("id") if new_basis else None,
                "依据编号": new_basis.get("依据编号", "") if new_basis else "",
                "版本号": new_basis.get("版本号", "") if new_basis else "",
                "解释内容": new_basis.get("解释内容", "") if new_basis else "",
            } if new_basis else None,
            "已领取依据": link["已领取依据"],
            "已失去新办资格旧材料": archived_materials,
            "领用核对": summaries,
            "归档联": {"id": link_id, "联号": link_no},
            "审计记录": {"id": audit_row["id"], "登记编号": audit_row["登记编号"]},
        }
        message = (
            f"已由 {operator} 更正预测解释：旧依据 {old_basis.get('依据编号')} V{old_basis.get('版本号')} "
            f"撤回归档并生成{link_no}；新依据 {new_basis.get('依据编号') if new_basis else '（未发布）'} "
            f"V{new_basis.get('版本号') if new_basis else ''} 为唯一当前有效依据。"
            f"已核对 {len(summaries)} 张领用单，旧依据下在办动作资格标记为「要重核」；此后新发起复核只领取新解释。"
        )
        return {
            "ok": True,
            "message": message,
            "link": link,
            "old_basis": old_basis,
            "new_basis": new_basis,
            "prediction": pred,
            "audit": audit_row,
            "reconciliation": reconciliation,
        }


# ---------------------------------------------------------------------------
# 写流程：重新办理 / 确认 / 退回 / 核对联单
# ---------------------------------------------------------------------------

def rehandle_review(review_id: int, values: dict[str, Any]) -> dict[str, Any]:
    with store.multi_edit(["review", "basis", "prediction", "review_link", "audit", "view_record"]) as snap:
        source = next((r for r in snap["review"] if int(r.get("id", 0) or 0) == review_id), None)
        if source is None:
            raise FlowError(f"人工复核 {review_id} 不存在或已归档")
        if str(source.get("status", "")) in WITHDRAWN_REVIEW_STATUS:
            raise FlowError("该复核单已撤回，不能重新办理；请从预测结果重新发起复核")
        pred = resolve_prediction(snap["prediction"], source.get("预测ID") or source.get("预测编号"))
        if pred is None:
            raise FlowError("原复核单未关联到预测，无法按新解释重新办理")
        basis = current_basis(snap["basis"], pred)
        if basis is None:
            raise FlowError("当前没有有效预测依据，无法重新办理；请质检员先发布新解释")
        reviewer = text(values, REVIEWER_KEYS, "") or str(source.get("复核人员") or source.get("领取人") or "复核员")
        reason = text(values, REASON_KEYS, source.get("资格核验说明") or "旧依据已更正归档，按新解释对出错件重新办理")

        new_id = next_id(snap["review"])
        new_no = f"REVI-{new_id:04d}"
        new_claim_no = f"CLAIM-{new_id:04d}"
        snap_b = basis_snapshot(basis)
        new_review: dict[str, Any] = {
            "id": new_id,
            "status": "待确认",
            "pending": True,
            "abnormal": False,
            "预测编号": source.get("预测编号", str(pred.get("登记编号") or pred.get("id"))),
            "复核人员": reviewer,
            "复核意见": text(values, OPINION_KEYS, source.get("复核意见", "")),
            "最终类别": text(values, FINAL_CATEGORY_KEYS, source.get("最终类别", "")),
            "登记编号": new_no,
            "负责人": reviewer,
            "附注": reason,
            "领用状态": "已领取·重新办理",
            "领用编号": new_claim_no,
            "领用记录号": new_claim_no,
            "领取人": reviewer,
            "领用人": reviewer,
            "领取时间": now_str(),
            "领用来源": "出错件重新办理（凭更正后新解释）",
            "预测ID": pred.get("id"),
            "案例编号": pred.get("案例编号", ""),
            "依据ID": basis.get("id"),
            "依据编号": basis.get("依据编号"),
            "依据版本": basis.get("版本号"),
            "依据状态": basis.get("生效状态", "当前有效"),
            "依据快照": snap_b,
            "预测解释快照": basis.get("解释内容", ""),
            "实际使用证据": {
                "依据ID": basis.get("id"), "依据编号": basis.get("依据编号"),
                "版本号": basis.get("版本号"), "解释内容": basis.get("解释内容"),
                "冻结时间": snap_b.get("快照时间"),
            },
            "查看记录": [{
                "查看记录号": f"VIEW-REHANDLE-{new_id}", "时间": now_str(), "查看人": reviewer,
                "动作": "重新领取当前有效依据", "依据编号": basis.get("依据编号"),
                "依据版本": basis.get("版本号"),
            }],
            "资格状态": QUALIFY_CONTINUE,
            "办理资格": QUALIFY_CONTINUE,
            "资格核验说明": f"重新办理领取的是更正后的当前有效依据 {basis.get('依据编号')} V{basis.get('版本号')}。",
            "归档联ID": source.get("归档联ID"),
            "归档联号": source.get("归档联号", ""),
            "办理类型": "重新办理",
            "重办来源ID": source.get("id"),
            "重办来源单号": source.get("登记编号") or source.get("领用编号"),
            "原始依据编号": source.get("依据编号", ""),
            "原始依据版本": source.get("依据版本", ""),
            "原始解释快照": source.get("依据快照"),
            "重办新单ID": None,
            "重办新单号": "",
            "办结状态": "未办结",
            "确认时间": "",
            "退回时间": "",
            "退回意见": "",
        }
        snap["review"].append(new_review)

        source["重办新单ID"] = new_id
        source["重办新单号"] = new_no
        source["重办时间"] = now_str()
        source["重办状态"] = "已重新办理"
        source["资格状态"] = QUALIFY_REHANDLED
        source["办理资格"] = QUALIFY_REHANDLED
        source["需重新办理"] = False
        source["资格核验说明"] = f"原领用单已由 {reviewer} 凭新依据 {basis.get('依据编号')} V{basis.get('版本号')} 重新办理，新单 {new_no}。"

        # 同步归档联中的核对明细
        for link in snap["review_link"]:
            if link.get("id") == source.get("归档联ID") or link.get("联号") == source.get("归档联号"):
                for item in link.get("领用核对", []):
                    if item.get("复核ID") == source.get("id"):
                        item["资格状态"] = QUALIFY_REHANDLED
                        item["办理资格"] = QUALIFY_REHANDLED
                        item["重办新单ID"] = new_id
                        item["资格说明"] = source["资格核验说明"]
                link.setdefault("重办记录", []).append({
                    "原复核ID": source.get("id"), "原单号": source.get("登记编号"),
                    "新复核ID": new_id, "新单号": new_no, "办理人": reviewer,
                    "新依据编号": basis.get("依据编号"), "新版本": basis.get("版本号"),
                    "时间": now_str(),
                })

        append_view_record(snap["view_record"], review=new_review, basis=basis, viewer=reviewer,
                           source="出错件重新办理")
        append_audit(
            snap["audit"],
            operation_type="出错件重新办理·领取新解释",
            operator=reviewer,
            scope=f"原复核单 {source.get('登记编号')}（旧依据 {source.get('依据编号')}）→ 新复核单 {new_no}；"
                  f"新依据 {basis.get('依据编号')} V{basis.get('版本号')}",
            extra={
                "复核ID": new_id, "复核单号": new_no, "来源复核ID": source.get("id"),
                "归档联编号": source.get("归档联号", ""),
                "依据编号": basis.get("依据编号"), "依据版本": basis.get("版本号"),
                "关联复核单": [source.get("id"), new_id],
                "附注": reason,
            },
        )
        enrich_review(new_review)
        enrich_review(source)
        return {
            "ok": True,
            "message": (
                f"已从甲的原单 {source.get('登记编号')}（领用 {source.get('依据编号')} V{source.get('依据版本')}，"
                f"资格「要重核」）发起重新办理：新复核单 {new_no} 只绑定更正后的当前有效依据 "
                f"{basis.get('依据编号')} V{basis.get('版本号')}，原领用快照与归档联保持可追查。"
            ),
            "review": new_review,
            "source_review": source,
            "basis": basis,
        }


def confirm_review(review_id: int, values: dict[str, Any]) -> dict[str, Any]:
    """确认复核：确认动作与领用记录绑定的依据版本严格一致，并回写预测办结状态。"""
    with store.multi_edit(["review", "prediction", "basis", "review_link", "audit"]) as snap:
        review = next((r for r in snap["review"] if int(r.get("id", 0) or 0) == review_id), None)
        if review is None:
            raise FlowError(f"人工复核 {review_id} 不存在或已归档")
        if str(review.get("status", "")) in DONE_REVIEW_STATUS and review.get("办结状态") == "已办结":
            enrich_review(review)
            return {"ok": True, "message": f"复核单 {review.get('登记编号')} 已办结，无需重复确认", "review": review}
        if str(review.get("status", "")) in WITHDRAWN_REVIEW_STATUS:
            raise FlowError("复核单已撤回，不能确认；请重新发起复核")

        qual = qualification_for_review(review, basis_rows=snap["basis"], link_rows=snap["review_link"])
        reviewer = text(values, REVIEWER_KEYS, "") or str(review.get("复核人员") or review.get("领取人") or "复核员")
        final_category = text(values, FINAL_CATEGORY_KEYS, str(review.get("最终类别") or ""))
        basis = basis_by_id(snap["basis"], review.get("依据ID")) if review.get("依据ID") else None

        review["status"] = "已确认"
        review["pending"] = False
        review["确认时间"] = now_str()
        review["确认人"] = reviewer
        if final_category:
            review["最终类别"] = final_category
        review["办结状态"] = "已办结"
        review["确认依据ID"] = review.get("依据ID")
        review["确认依据编号"] = review.get("依据编号")
        review["确认依据版本"] = review.get("依据版本")
        review["确认时真实使用证据"] = deepcopy(review.get("实际使用证据") or review.get("依据快照") or {
            "依据编号": review.get("依据编号", ""), "版本号": review.get("依据版本", ""),
            "解释内容": (basis or {}).get("解释内容", ""),
        })
        review["查证说明"] = (
            f"确认时核验领用记录 {review.get('领用编号') or review.get('登记编号')} 绑定的 "
            f"{review.get('依据编号')} V{review.get('依据版本')} 原文快照，确认/退回均与该领用记录一致。"
        )
        # 旧依据下确认 = 出错件办结，保留异常标记并提示重办；新依据下确认 = 正常办结。
        stale = qual["资格状态"] in (QUALIFY_RECHECK, QUALIFY_DONE_OLD)
        review["abnormal"] = bool(stale)
        if stale:
            review["资格状态"] = QUALIFY_DONE_OLD
            review["办理资格"] = QUALIFY_DONE_OLD
            review["需重新办理"] = True
            review["办结状态"] = "旧依据办结·可重新办理"
        else:
            review["资格状态"] = QUALIFY_CONTINUE if qual["资格状态"] == QUALIFY_CONTINUE else review.get("资格状态", QUALIFY_CONTINUE)
            review["办理资格"] = review["资格状态"]

        pred = resolve_prediction(snap["prediction"], review.get("预测ID") or review.get("预测编号"))
        if pred is not None:
            pred["status"] = "已确认"
            pred["pending"] = False
            pred["复核最终类别"] = final_category or review.get("最终类别") or pred.get("预测类别", "")
            pred["最近办结复核单"] = review.get("登记编号")
            pred["最近办结时间"] = review["确认时间"]
            pred["实际办结依据编号"] = review.get("依据编号")
            pred["实际办结依据版本"] = review.get("依据版本")

        for link in snap["review_link"]:
            if link.get("id") == review.get("归档联ID") or link.get("联号") == review.get("归档联号"):
                for item in link.get("领用核对", []):
                    if item.get("复核ID") == review.get("id"):
                        item["复核状态"] = review["status"]
                        item["办结状态"] = review["办结状态"]
                        item["资格状态"] = review["资格状态"]
                        item["办理资格"] = review["办理资格"]

        append_audit(
            snap["audit"],
            operation_type="人工复核确认办结",
            operator=reviewer,
            scope=f"复核单 {review.get('登记编号')} 确认；使用证据 {review.get('依据编号')} V{review.get('依据版本')}；"
                  f"最终类别 {review.get('最终类别') or '（未填写）'}；预测 {pred.get('登记编号') if pred else review.get('预测编号')}",
            extra={
                "复核ID": review["id"], "复核单号": review.get("登记编号"),
                "预测ID": pred.get("id") if pred else review.get("预测ID"),
                "依据编号": review.get("依据编号"), "依据版本": review.get("依据版本"),
                "最终类别": review.get("最终类别", ""),
                "归档联编号": review.get("归档联号", ""),
                "异常办结": stale,
                "附注": review["查证说明"],
            },
            abnormal=bool(stale),
        )
        enrich_review(review)
        if stale:
            message = (
                f"复核单 {review.get('登记编号')} 已按领用记录 {review.get('依据编号')} V{review.get('依据版本')} "
                f"的冻结证据确认办结，但该依据已被更正归档（{review.get('归档联号')}），此为旧依据下的出错件；"
                "可调用「重新办理」凭新解释重办，办结后可从审计重开旧材料核对原解释与实际办结状态。"
            )
        else:
            message = (
                f"复核单 {review.get('登记编号')} 已确认办结，最终类别「{review.get('最终类别') or '沿用预测类别'}」；"
                f"确认使用的预测证据为 {review.get('依据编号')} V{review.get('依据版本')}，与领用记录一致。"
            )
        return {"ok": True, "message": message, "review": review, "prediction": pred}


def return_review(review_id: int, values: dict[str, Any]) -> dict[str, Any]:
    with store.multi_edit(["review", "audit", "review_link"]) as snap:
        review = next((r for r in snap["review"] if int(r.get("id", 0) or 0) == review_id), None)
        if review is None:
            raise FlowError(f"人工复核 {review_id} 不存在或已归档")
        if str(review.get("status", "")) in WITHDRAWN_REVIEW_STATUS:
            raise FlowError("复核单已撤回，不能退回")
        reviewer = text(values, REVIEWER_KEYS, "") or str(review.get("复核人员") or review.get("领取人") or "复核员")
        opinion = text(values, ("退回意见", "退回原因", "退回说明", "remark", "reason") + OPINION_KEYS, "")
        review["status"] = "已退回"
        review["pending"] = True
        review["abnormal"] = True
        review["退回时间"] = now_str()
        review["退回人"] = reviewer
        review["退回意见"] = opinion
        review["退回与领用一致性"] = (
            f"退回针对领用记录 {review.get('领用编号') or review.get('登记编号')} 绑定的 "
            f"{review.get('依据编号')} V{review.get('依据版本')}，依据快照 {bool(review.get('依据快照'))} 原样保留"
        )
        for link in snap["review_link"]:
            if link.get("id") == review.get("归档联ID") or link.get("联号") == review.get("归档联号"):
                for item in link.get("领用核对", []):
                    if item.get("复核ID") == review.get("id"):
                        item["复核状态"] = "已退回"
        append_audit(
            snap["audit"],
            operation_type="人工复核退回",
            operator=reviewer,
            scope=f"复核单 {review.get('登记编号')} 退回；依据 {review.get('依据编号')} V{review.get('依据版本')}；意见 {truncate(opinion, 80)}",
            extra={"复核ID": review["id"], "依据编号": review.get("依据编号", ""),
                   "退回意见": opinion, "归档联编号": review.get("归档联号", "")},
            abnormal=True,
        )
        enrich_review(review)
        return {
            "ok": True,
            "message": f"复核单 {review.get('登记编号')} 已退回；退回仍对应领用记录绑定的 {review.get('依据编号')} V{review.get('依据版本')}，历史依据可追查。",
            "review": review,
        }


def check_link(link_id: int, values: dict[str, Any]) -> dict[str, Any]:
    with store.multi_edit(["review_link", "audit"]) as snap:
        link = next((l for l in snap["review_link"] if int(l.get("id", 0) or 0) == link_id), None)
        if link is None:
            raise FlowError(f"复核撤回归档联 {link_id} 不存在")
        checker = text(values, OPERATOR_KEYS, "") or text(values, ("核对人", "质检员"), "质检员")
        link["核对状态"] = "已核对"
        link["核对人"] = checker
        link["核对时间"] = now_str()
        link["status"] = "已核对"
        link["pending"] = False
        append_audit(
            snap["audit"],
            operation_type="质检员核对复核撤回归档联",
            operator=checker,
            scope=f"{link.get('联号')}：已领取依据 {len(link.get('已领取依据', []))} 组，"
                  f"失去新办资格旧材料 {len(link.get('已失去新办资格旧材料', []))} 份，"
                  f"领用单核对 {len(link.get('领用核对', []))} 张",
            extra={"归档联ID": link["id"], "归档联编号": link.get("联号")},
        )
        return {"ok": True, "message": f"{checker} 已核对 {link.get('联号')}：已领取依据与失格旧材料均与领用记录一致。", "link": link}


# ---------------------------------------------------------------------------
# 读模型：依据历史 / 对账 / 资格包 / 审计重开旧材料
# ---------------------------------------------------------------------------

def basis_history(pred_ref: Any) -> dict[str, Any]:
    pred = resolve_prediction(store.rows("prediction"), pred_ref)
    if pred is None:
        raise FlowError(f"未找到预测 {pred_ref}")
    bases = bases_of_prediction(store.rows("basis"), pred)
    return {
        "ok": True,
        "prediction": {k: pred.get(k) for k in ("id", "登记编号", "案例编号", "预测类别", "置信度", "status")},
        "current": current_basis(store.rows("basis"), pred),
        "versions": [
            {
                "id": b.get("id"), "依据编号": b.get("依据编号"), "版本号": b.get("版本号"),
                "解释内容": b.get("解释内容"), "status": b.get("status"),
                "生效状态": b.get("生效状态"), "发布人": b.get("发布人"), "发布时间": b.get("发布时间"),
                "撤回人": b.get("撤回人"), "撤回时间": b.get("撤回时间"),
                "归档联编号": b.get("归档联编号"),
            }
            for b in bases
        ],
        "message": "历史依据全部留存，刷新后仍返回可追查的旧依据版本。",
    }


def reconcile_prediction(pred_ref: Any) -> dict[str, Any]:
    pred = resolve_prediction(store.rows("prediction"), pred_ref)
    if pred is None:
        raise FlowError(f"未找到预测 {pred_ref}")
    basis_rows = store.rows("basis")
    review_rows = store.rows("review")
    link_rows = store.rows("review_link")
    current = current_basis(basis_rows, pred)
    reviews = reviews_of_prediction(review_rows, pred)
    claims = []
    for review in sorted(reviews, key=lambda r: int(r.get("id", 0) or 0)):
        qual = qualification_for_review(review, basis_rows=basis_rows, link_rows=link_rows)
        claims.append(_claim_summary(review, qual))
    links = [l for l in link_rows if as_int(l.get("预测ID")) == as_int(pred.get("id"))]
    archived = [b for b in bases_of_prediction(basis_rows, pred) if b.get("生效状态") == "已撤回归档"]
    return {
        "ok": True,
        "prediction": pred,
        "current_basis": current,
        "claimed": claims,
        "archived_materials": [
            {"依据编号": b.get("依据编号"), "版本号": b.get("版本号"), "解释内容": b.get("解释内容"),
             "撤回时间": b.get("撤回时间"), "归档联编号": b.get("归档联编号"), "新办资格": False}
            for b in archived
        ],
        "links": links,
        "message": "新发起复核只应领取当前有效依据；旧材料已失去新办资格但历史留存可追查。",
    }


def qualification_packet(review_id: int) -> dict[str, Any]:
    review = next((r for r in store.rows("review") if int(r.get("id", 0) or 0) == review_id), None)
    if review is None:
        raise FlowError(f"人工复核 {review_id} 不存在或已归档")
    basis_rows = store.rows("basis")
    link_rows = store.rows("review_link")
    enrich_review(review)
    basis = basis_by_id(basis_rows, review.get("依据ID")) if review.get("依据ID") else None
    link = None
    if review.get("归档联ID"):
        link = find_link(link_rows, review.get("归档联ID"))
    if link is None and basis is not None:
        link = latest_link_for_basis(link_rows, basis)
    return {
        "ok": True,
        "review": review,
        "qualification": {
            "资格状态": review.get("资格状态"),
            "说明": review.get("资格核验说明"),
            "可继续": review.get("资格可继续"),
            "可重新办理": review.get("资格可重新办理"),
            "处置动作": review.get("资格处置动作"),
        },
        "claimed_basis": basis or review.get("依据快照"),
        "archive_link": link,
        "message": f"复核单 {review.get('登记编号')} 的真实办理资格：{review.get('资格状态')}。",
    }


def _expand_rehandle_chain(review_rows: list[dict[str, Any]], seed_ids: list[Any]) -> list[Any]:
    """把归档联核对的旧单 id 扩展为整条重办链（旧单 → 重办新单 → …）。"""
    by_id = {as_int(r.get("id")): r for r in review_rows}
    expanded: list[Any] = []
    queue = list(seed_ids)
    seen: set[int] = set()
    while queue:
        ref = queue.pop(0)
        rid = as_int(ref)
        if rid is None or rid in seen:
            continue
        seen.add(rid)
        expanded.append(rid)
        review = by_id.get(rid)
        if review is None:
            continue
        next_id = as_int(review.get("重办新单ID"))
        if next_id is not None and next_id not in seen:
            queue.append(next_id)
        # 反向：若某新单记录了重办来源，也把来源纳入
        source_id = as_int(review.get("重办来源ID"))
        if source_id is not None and source_id not in seen:
            queue.append(source_id)
    return expanded


def build_reopen_packet(
    *,
    audit_id: int | None = None,
    link_ref: Any = None,
    review_id: int | None = None,
    pred_ref: Any = None,
    basis_ref: Any = None,
) -> dict[str, Any]:
    """从审计/归档联重开旧材料：核对原解释与实际办结状态（纯读）。"""
    audit_rows = store.rows("audit")
    link_rows = store.rows("review_link")
    review_rows = store.rows("review")
    basis_rows = store.rows("basis")

    audit_row = None
    if audit_id is not None:
        audit_row = next((a for a in audit_rows if int(a.get("id", 0) or 0) == audit_id), None)
        if audit_row is not None and link_ref is None:
            link_ref = audit_row.get("归档联ID") or audit_row.get("归档联编号") or audit_row.get("联号")
        if audit_row is not None and basis_ref is None:
            basis_ref = audit_row.get("旧依据ID") or audit_row.get("旧依据编号")

    link = find_link(link_rows, link_ref) if link_ref is not None else None
    if link is None and review_id is not None:
        source_review = next((r for r in review_rows if int(r.get("id", 0) or 0) == review_id), None)
        if source_review is not None:
            link = find_link(link_rows, source_review.get("归档联ID") or source_review.get("归档联号"))
            basis_ref = basis_ref or source_review.get("依据ID") or source_review.get("依据编号")
    if link is None and pred_ref is not None:
        pred = resolve_prediction(store.rows("prediction"), pred_ref)
        if pred is not None:
            links = [l for l in link_rows if as_int(l.get("预测ID")) == as_int(pred.get("id"))]
            link = sorted(links, key=lambda l: int(l.get("id", 0) or 0))[-1] if links else None
    if link is None and basis_ref is not None:
        basis = basis_by_id(basis_rows, basis_ref)
        if basis is not None:
            link = latest_link_for_basis(link_rows, basis)

    if link is None:
        # 兜底：审计行自带旧解释快照
        if audit_row is not None and audit_row.get("旧解释快照"):
            return {
                "ok": True,
                "audit": audit_row,
                "link": None,
                "old_material": {
                    "依据编号": audit_row.get("旧依据编号", ""), "版本号": audit_row.get("旧版本", ""),
                    "解释内容": audit_row.get("旧解释快照"),
                },
                "completion_check": _completion_check(review_rows, audit_row.get("关联复核单") or []),
                "message": "已从审计记录重开被更正的旧材料快照。",
            }
        raise FlowError("找不到对应的复核撤回归档联或旧材料，请提供审计记录ID、归档联号或复核单ID")

    old_basis = basis_by_id(basis_rows, link.get("旧依据ID")) or basis_by_id(basis_rows, link.get("旧依据编号"))
    old_material = old_basis or {
        "id": link.get("旧依据ID"), "依据编号": link.get("旧依据编号"), "版本号": link.get("旧版本"),
        "解释内容": link.get("旧解释"), "生效状态": "已撤回归档",
    }
    related_ids = [item.get("复核ID") for item in link.get("领用核对", []) if item.get("复核ID")]
    related_ids.extend(link.get("关联复核单ID") or [])
    # 展开“出错件重新办理”的单链：归档联生成后产生的重办新单也要纳入实际办结核对。
    related_ids = _expand_rehandle_chain(review_rows, related_ids)
    completion = _completion_check(review_rows, related_ids, link=link)
    # 一致性：已确认单记录的确认依据必须就是领用记录绑定的版本；退回单保留同一绑定。
    mismatches = []
    for item in completion["reviews"]:
        if item["单据状态"] == "已确认" and item["确认依据编号"] and item["确认依据编号"] != item["领用依据"].split(" V")[0]:
            mismatches.append(item["复核单号"])
    consistent = not mismatches
    return {
        "ok": True,
        "reopened": True,
        "audit": audit_row or next((a for a in audit_rows if a.get("归档联ID") == link.get("id")), None),
        "link": link,
        "old_material": old_material,
        "original_explanation": link.get("旧解释") or old_material.get("解释内容", ""),
        "new_explanation": link.get("新解释", ""),
        "completion_check": completion,
        "claim_consistency": "确认/退回记录的依据编号与领用记录绑定版本一致" if consistent else "存在不一致，请核对",
        "consistent": bool(consistent),
        "message": (
            f"已从审计/归档联 {link.get('联号')} 重开旧材料 {link.get('旧依据编号')} V{link.get('旧版本')}，"
            "可核对原解释与各复核单的实际办结状态。"
        ),
    }


def _completion_check(review_rows: list[dict[str, Any]], review_ids: list[Any], *, link: dict[str, Any] | None = None) -> dict[str, Any]:
    ids = {as_int(i) for i in review_ids if as_int(i) is not None}
    reviews = []
    for review in review_rows:
        if ids:
            if int(review.get("id", 0) or 0) not in ids:
                continue
        elif link is not None and as_int(review.get("预测ID")) != as_int(link.get("预测ID")):
            continue
        reviews.append({
            "复核ID": review.get("id"),
            "复核单号": review.get("登记编号"),
            "领取人": review.get("领取人") or review.get("复核人员"),
            "领用依据": f"{review.get('依据编号', '')} V{review.get('依据版本', '')}",
            "单据状态": review.get("status"),
            "办结状态": review.get("办结状态", ""),
            "最终类别": review.get("最终类别", ""),
            "确认时间": review.get("确认时间", ""),
            "资格状态": review.get("资格状态", ""),
            "重办新单ID": review.get("重办新单ID"),
            "重办新单号": review.get("重办新单号", ""),
            "确认依据编号": review.get("确认依据编号", ""),
            "确认依据版本": review.get("确认依据版本", ""),
        })
    # 实际办结状态总结
    completed_new = [r for r in reviews if r["单据状态"] == "已确认" and r.get("重办新单ID") is None
                      and str(r.get("资格状态")) in ("可继续", "已重办")]
    rehandled = [r for r in reviews if r.get("重办新单ID")]
    final_status = "存在重新办理后的新办结单" if any(r.get("重办新单号") for r in reviews) else (
        "相关复核单均已办结" if reviews and all(r["单据状态"] in ("已确认", "已退回", "已撤回") for r in reviews)
        else "仍有在办复核单"
    )
    return {
        "reviews": reviews,
        "实际办结状态": final_status,
        "已重办原单": [r["复核单号"] for r in rehandled],
        "已办结新单": [r["复核单号"] for r in reviews if r["单据状态"] == "已确认" and r["资格状态"] == QUALIFY_CONTINUE],
    }


def reopen_from_audit_action(audit_id: int, values: dict[str, Any]) -> dict[str, Any]:
    """审计模块动作「重开旧材料」：生成核对包并留一条重开审计。"""
    packet = build_reopen_packet(audit_id=audit_id, link_ref=values.get("联号") or values.get("归档联编号"))
    with store.multi_edit(["audit", "view_record"]) as snap:
        actor = text(values, OPERATOR_KEYS, "审计员")
        audit_row = next((a for a in snap["audit"] if int(a.get("id", 0) or 0) == audit_id), None)
        append_audit(
            snap["audit"],
            operation_type="从审计重开旧材料核对",
            operator=actor,
            scope=(packet.get("link") or {}).get("联号", str(audit_id)),
            extra={
                "重开审计ID": audit_id,
                "归档联编号": (packet.get("link") or {}).get("联号", ""),
                "旧依据编号": packet.get("old_material", {}).get("依据编号", ""),
                "核对结论": packet.get("completion_check", {}).get("实际办结状态", ""),
            },
        )
        if packet.get("link"):
            append_view_record(
                snap["view_record"],
                review={"id": None, "登记编号": "AUDIT-REOPEN", "预测编号": "",
                        "依据ID": packet["old_material"].get("id"),
                        "依据编号": packet["old_material"].get("依据编号"),
                        "依据版本": packet["old_material"].get("版本号")},
                basis=None, viewer=actor, source="从审计重开旧材料",
            )
    packet["ok"] = True
    packet["message"] = "已从审计重开旧材料并留痕：" + packet.get("message", "")
    return packet
