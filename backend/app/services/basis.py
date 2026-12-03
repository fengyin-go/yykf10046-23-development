"""预测依据（解释材料）版本服务。

同一预测的依据按版本留存：当前有效版本可供新复核领取；被更正的旧版本
状态为「已撤回归档」，失去新办资格但永不删除，支持审计重开与刷新追查。
"""
from __future__ import annotations

from typing import Any

from app.services import archive_flow
from app.services.base import BaseModuleService


class BasisService(BaseModuleService):
    MODULE = "basis"
    ENTITY = "预测依据"
    LIST_FIELDS = [
        "依据编号", "登记编号", "预测ID", "预测编号", "案例编号",
        "版本号", "解释内容", "预测依据", "依据类型", "生效状态",
        "发布人", "发布时间", "撤回人", "撤回时间", "归档联编号",
        "更正说明", "负责人", "附注",
    ]
    REQUIRED_FIELDS = ["预测编号", "解释内容"]
    STATUS_ORDER = ["有效", "已归档"]
    ACTION_RULES = {
        "发布依据": "有效",
        "新增版本": "有效",
        "归档依据": "已归档",
        "撤回依据": "已归档",
        "撤下依据": "已归档",
    }
    NEGATIVE_ACTIONS = ["归档依据", "撤回依据", "撤下依据"]

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [f for f in self.REQUIRED_FIELDS if not str(values.get(f) or "").strip()]
        if missing:
            return None, missing
        with archive_flow.store.multi_edit(["basis", "prediction", "audit"]) as snap:
            pred_ref = archive_flow.first_value(
                values, archive_flow.PRED_REF_KEYS, values.get("预测编号", ""))
            pred = archive_flow.resolve_prediction(snap["prediction"], pred_ref)
            if pred is None:
                raise archive_flow.FlowError(f"未找到预测 {pred_ref}，依据无法挂载")
            explanation = archive_flow.text(values, ("解释内容", "预测依据", "依据内容", "新解释"), "")
            operator = archive_flow.text(values, archive_flow.OPERATOR_KEYS, "质检员") or "质检员"
            explicit_version = archive_flow.as_int(values.get("版本号"))
            basis = archive_flow.build_basis_row(
                basis_rows=snap["basis"], pred=pred, explanation=explanation,
                operator=operator, version=explicit_version,
                extra={k: v for k, v in values.items() if k not in (
                    "预测编号", "解释内容", "预测依据", "依据内容", "新解释", "版本号",
                    "action", "values")},
            )
            archive_flow.append_audit(
                snap["audit"],
                operation_type="登记预测依据版本",
                operator=operator,
                scope=f"预测 {pred.get('登记编号') or pred.get('id')}；依据 {basis['依据编号']} V{basis['版本号']}",
                extra={"依据编号": basis["依据编号"], "版本号": basis["版本号"],
                       "预测ID": pred.get("id"), "预测编号": basis["预测编号"]},
            )
            return basis, []

    def run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        action = (action or "").strip()
        values = dict(values or {})
        try:
            if action in archive_flow.CORRECT_ACTIONS:
                basis = archive_flow.store.find(self.MODULE, entry_id)
                if basis is None:
                    return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
                result = archive_flow.correct_prediction(
                    values.get("预测编号") or basis.get("预测ID") or basis.get("预测编号"),
                    values,
                )
                return result["new_basis"] or result["old_basis"], result["message"]
            if action in ("归档依据", "撤回依据", "撤下依据"):
                return self._archive_basis(entry_id, values)
            return super().run_action(entry_id, action, values)
        except archive_flow.FlowError as exc:
            return None, str(exc)

    def _archive_basis(self, entry_id: int, values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        with archive_flow.store.multi_edit(["basis", "review_link", "audit", "review", "prediction"]) as snap:
            basis = next((b for b in snap["basis"] if int(b.get("id", 0) or 0) == entry_id), None)
            if basis is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            if basis.get("生效状态") == "已撤回归档":
                return basis, f"依据 {basis.get('依据编号')} 已处于撤回归档状态"
            operator = archive_flow.text(values, archive_flow.OPERATOR_KEYS, "管理员") or "管理员"
            basis["status"] = "已归档"
            basis["pending"] = False
            basis["abnormal"] = True
            basis["生效状态"] = "已撤回归档"
            basis["撤回人"] = operator
            basis["撤回时间"] = archive_flow.now_str()
            basis["归档原因"] = archive_flow.text(values, archive_flow.REASON_KEYS, "手动撤下旧材料")
            archive_flow.append_audit(
                snap["audit"],
                operation_type="撤回归档预测依据",
                operator=operator,
                scope=f"依据 {basis.get('依据编号')} V{basis.get('版本号')} 撤回归档",
                extra={"旧依据编号": basis.get("依据编号"), "预测ID": basis.get("预测ID")},
                abnormal=True,
            )
            return basis, f"依据 {basis.get('依据编号')} V{basis.get('版本号')} 已撤回归档，失去新办资格但历史留存"
