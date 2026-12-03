"""复核撤回归档联的语义化工作流接口。

通用资源路由（/api/{module}、/api/{module}/{id}/actions）已经能用中文动作
驱动同一套领域流程；本路由提供更直白的场景接口，便于复核台、审计台和
场景核对脚本按业务语义调用：

* POST /api/review/claim                 登记复核并领取当前有效依据
* POST /api/prediction/{ref}/claim       从预测结果发起复核、只领新依据
* POST /api/prediction/{ref}/correct     质检员更正解释并撤回归档旧材料
* GET  /api/prediction/{ref}/basis       依据版本历史（含已归档旧依据）
* GET  /api/prediction/{ref}/reconcile  已领取依据 / 失格旧材料对账
* GET  /api/review/{id}/qualification   用归档联核对办理资格
* POST /api/review/{id}/view             保存查看记录
* POST /api/review/{id}/rehandle         出错件凭新解释重新办理
* POST /api/review/{id}/confirm         确认办结（与领用记录一致）
* POST /api/review/{id}/return          退回
* POST /api/audit/reopen                 从审计重开旧材料（POST 留痕）
* GET  /api/audit/reopen                 从审计重开旧材料（只读核对）
* POST /api/audit/{audit_id}/reopen       按审计记录重开
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, HTTPException, Query

from app.services import archive_flow

router = APIRouter(prefix="/api", tags=["复核撤回归档联工作流"])


def _ok(payload: dict[str, Any], status: int = 200) -> dict[str, Any]:
    payload.setdefault("ok", True)
    return payload


@router.get("/workflow/manifest")
def workflow_manifest() -> dict[str, Any]:
    return {
        "ok": True,
        "feature": "复核撤回归档联",
        "modules": {
            "basis": "预测依据版本（有效 / 已撤回归档，历史不删除）",
            "review_link": "复核撤回归档联（更正事件、领用核对、资格结论）",
            "view_record": "依据查看记录",
            "review": "人工复核单即领用记录（冻结所领依据快照）",
            "audit": "审计追踪（归档更正与重开旧材料留痕）",
        },
        "actions": {
            "prediction": ["领取依据", "发起复核", "更正解释", "发布新解释", "更正并撤回归档"],
            "review": ["领取依据", "查看依据", "保存查看记录", "确认复核", "退回", "重新办理", "重核", "撤回记录"],
            "review_link": ["核对联单", "核对"],
            "audit": ["重开旧材料"],
            "basis": ["更正解释", "归档依据", "撤回依据"],
        },
        "qualification_states": ["可继续", "要重核", "已重办", "旧件已办结", "已撤回", "未绑定依据"],
        "endpoints": [
            "POST /api/review/claim",
            "POST /api/prediction/{ref}/claim",
            "POST /api/prediction/{ref}/correct",
            "GET /api/prediction/{ref}/basis",
            "GET /api/prediction/{ref}/reconcile",
            "GET /api/review/{id}/qualification",
            "POST /api/review/{id}/view",
            "POST /api/review/{id}/rehandle",
            "POST /api/review/{id}/confirm",
            "POST /api/review/{id}/return",
            "GET  /api/audit/reopen?audit_id=&link=&review_id=&prediction=",
            "POST /api/audit/reopen",
            "POST /api/audit/{audit_id}/reopen",
        ],
    }


@router.post("/review/claim")
def review_claim(body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    try:
        entry, missing = archive_flow.create_review_entry(body)
    except archive_flow.FlowError as exc:
        return {"ok": False, "message": str(exc)}
    if missing:
        return {"ok": False, "message": f"缺少必填字段：{'、'.join(missing)}"}
    return _ok({"message": f"复核单 {entry.get('登记编号')} 已领取当前有效依据 {entry.get('依据编号')} V{entry.get('依据版本')}",
                "review": entry, "entry": entry})


@router.post("/reviews/claim")
def review_claim_alias(body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return review_claim(body)


@router.post("/prediction/{ref:path}/claim")
def prediction_claim(ref: str, body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    pred = archive_flow.resolve_prediction(archive_flow.store.rows("prediction"), ref)
    if pred is None:
        raise HTTPException(status_code=404, detail=f"未找到预测 {ref}")
    try:
        pred_row, message = archive_flow.claim_from_prediction(int(pred["id"]), body)
    except archive_flow.FlowError as exc:
        return {"ok": False, "message": str(exc)}
    return _ok({"message": message, "prediction": pred_row, "entry": pred_row,
                "review": pred_row.get("最近领用单")})


@router.post("/prediction/{ref:path}/correct")
def prediction_correct(ref: str, body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    try:
        result = archive_flow.correct_prediction(ref, body)
    except archive_flow.FlowError as exc:
        return {"ok": False, "message": str(exc)}
    return _ok(result)


@router.post("/prediction/{ref:path}/correct-explanation")
def prediction_correct_alias(ref: str, body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return prediction_correct(ref, body)


@router.get("/prediction/{ref:path}/basis")
def prediction_basis_history(ref: str) -> dict[str, Any]:
    try:
        return archive_flow.basis_history(ref)
    except archive_flow.FlowError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/prediction/{ref:path}/reconcile")
def prediction_reconcile(ref: str) -> dict[str, Any]:
    try:
        return archive_flow.reconcile_prediction(ref)
    except archive_flow.FlowError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/review/{review_id:int}/qualification")
def review_qualification(review_id: int) -> dict[str, Any]:
    try:
        return archive_flow.qualification_packet(review_id)
    except archive_flow.FlowError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/review/{review_id:int}/view")
def review_view(review_id: int, body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    try:
        return _ok(archive_flow.record_view(review_id, body))
    except archive_flow.FlowError as exc:
        return {"ok": False, "message": str(exc)}


@router.post("/review/{review_id:int}/rehandle")
def review_rehandle(review_id: int, body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    try:
        return _ok(archive_flow.rehandle_review(review_id, body))
    except archive_flow.FlowError as exc:
        return {"ok": False, "message": str(exc)}


@router.post("/review/{review_id:int}/confirm")
def review_confirm(review_id: int, body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    try:
        return _ok(archive_flow.confirm_review(review_id, body))
    except archive_flow.FlowError as exc:
        return {"ok": False, "message": str(exc)}


@router.post("/review/{review_id:int}/return")
def review_return(review_id: int, body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    try:
        return _ok(archive_flow.return_review(review_id, body))
    except archive_flow.FlowError as exc:
        return {"ok": False, "message": str(exc)}


@router.get("/audit/reopen")
def audit_reopen_get(
    audit_id: int | None = Query(default=None),
    link: str | None = Query(default=None),
    review_id: int | None = Query(default=None),
    prediction: str | None = Query(default=None),
    basis: str | None = Query(default=None),
) -> dict[str, Any]:
    try:
        return archive_flow.build_reopen_packet(
            audit_id=audit_id, link_ref=link, review_id=review_id,
            pred_ref=prediction, basis_ref=basis)
    except archive_flow.FlowError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/audit/reopen")
def audit_reopen_post(body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    audit_id = body.get("audit_id") or body.get("审计ID") or body.get("auditId")
    if audit_id is None:
        # 没有指定审计记录时，按联号/复核单构造只读核对包，不额外留痕
        try:
            return _ok(archive_flow.build_reopen_packet(
                link_ref=body.get("link") or body.get("联号") or body.get("归档联编号"),
                review_id=body.get("review_id") or body.get("复核ID"),
                pred_ref=body.get("prediction") or body.get("预测编号"),
                basis_ref=body.get("basis") or body.get("依据编号"),
            ))
        except archive_flow.FlowError as exc:
            return {"ok": False, "message": str(exc)}
    try:
        return _ok(archive_flow.reopen_from_audit_action(int(audit_id), body))
    except archive_flow.FlowError as exc:
        return {"ok": False, "message": str(exc)}


@router.post("/audit/{audit_id:int}/reopen")
def audit_reopen_by_id(audit_id: int, body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    try:
        return _ok(archive_flow.reopen_from_audit_action(audit_id, body))
    except archive_flow.FlowError as exc:
        return {"ok": False, "message": str(exc)}
