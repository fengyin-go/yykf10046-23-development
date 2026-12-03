"""预测结果领域服务：低置信度自动标记需要人工复核，并承载预测依据版本更正流程。

动作分派：
* 领取依据 / 发起复核：从预测结果建立复核领用单，只绑定当前有效依据；
* 更正解释 / 发布新解释：发布新版本依据，旧版本撤回归档并生成复核撤回归档联；
* 确认预测 / 提交确认 / 撤回记录：沿用通用状态流转与置信度规则。
"""
from __future__ import annotations

from typing import Any

from app.services import archive_flow
from app.services.base import BaseModuleService
from app.store import store


class PredictionService(BaseModuleService):
    MODULE = "prediction"
    ENTITY = "预测结果"
    OPERATION_TERM = "确认预测"
    LIST_FIELDS = [
        "案例编号", "预测类别", "置信度", "模型版本",
        "预测依据", "解释内容", "当前解释", "依据说明",
        "当前依据编号", "当前依据版本", "最新归档联号",
        "登记编号", "负责人", "附注",
    ]
    REQUIRED_FIELDS = ["案例编号", "预测类别", "置信度"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认预测": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    # ------------------------------------------------------------------ 读模型
    def list_entries(
        self,
        *,
        filters: dict[str, str] | None = None,
        keyword: str | None = None,
        status: str | None = None,
        page: int = 1,
        size: int = 20,
    ) -> tuple[list[dict[str, Any]], int]:
        items, total = super().list_entries(
            filters=filters, keyword=keyword, status=status, page=page, size=size)
        return [archive_flow.enrich_prediction(row) for row in items], total

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        entry = super().get_entry(entry_id)
        return archive_flow.enrich_prediction(entry) if entry is not None else None

    def _check_confidence_threshold(self, confidence: float) -> bool:
        """检查置信度是否低于阈值，低于阈值需要人工复核。"""
        rules = store.rows("confidence")
        for rule in rules:
            if rule.get("status") == "已确认":
                threshold = float(rule.get("最低阈值", 50))
                if confidence < threshold:
                    return True
        return False

    # ------------------------------------------------------------------ 动作
    def run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        action = (action or "").strip()
        values = dict(values or {})
        try:
            if action in archive_flow.CLAIM_ACTIONS:
                pred, message = archive_flow.claim_from_prediction(entry_id, values)
                return archive_flow.enrich_prediction(pred), message
            if action in archive_flow.CORRECT_ACTIONS:
                result = archive_flow.correct_prediction(entry_id, values)
                return archive_flow.enrich_prediction(result["prediction"]), result["message"]
            return super().run_action(entry_id, action, values)
        except archive_flow.FlowError as exc:
            return None, str(exc)

    def _run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        if target == "已确认":
            try:
                conf = float(entry.get("置信度", 100))
            except (TypeError, ValueError):
                conf = 100.0
            if self._check_confidence_threshold(conf):
                entry["abnormal"] = True
        entry["status"] = target
        entry["pending"] = target not in ("已确认", self.STATUS_ORDER[-1])
        entry["abnormal"] = entry.get("abnormal", False) or action in self.NEGATIVE_ACTIONS
        return entry, f"{self.ENTITY}已{action}"
