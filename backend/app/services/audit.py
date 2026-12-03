"""审计追踪领域服务：字段、状态和动作来自业务配置，骨架由基类复用。

在通用审计动作之外，承担“办结后从审计重开被更正归档的旧预测依据”：
动作「重开旧材料」返回原解释、复核撤回归档联与各复核单实际办结状态的核对包。
"""
from __future__ import annotations

from typing import Any

from app.services import archive_flow
from app.services.base import BaseModuleService


class AuditService(BaseModuleService):
    MODULE = "audit"
    ENTITY = "审计追踪"
    OPERATION_TERM = "确认审计"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "操作时间", "操作类型", "操作人员", "影响范围",
        "归档联编号", "归档联ID", "联号", "预测编号",
        "旧依据编号", "旧版本", "新依据编号", "新版本", "关联复核单",
        "登记编号", "负责人", "附注",
    ]
    REQUIRED_FIELDS = ["操作时间", "操作类型", "操作人员"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认审计": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        entry = super().get_entry(entry_id)
        if entry is not None and entry.get("归档联ID"):
            try:
                packet = archive_flow.build_reopen_packet(audit_id=entry_id)
                entry["重开材料核对"] = {
                    "联号": (packet.get("link") or {}).get("联号", ""),
                    "原解释": packet.get("original_explanation", ""),
                    "实际办结状态": packet.get("completion_check", {}).get("实际办结状态", ""),
                    "consistent": packet.get("consistent"),
                    "reviews": packet.get("completion_check", {}).get("reviews", []),
                }
            except archive_flow.FlowError:
                pass
        return entry

    def run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        action = (action or "").strip()
        values = dict(values or {})
        if action in archive_flow.REOPEN_ACTIONS:
            try:
                packet = archive_flow.reopen_from_audit_action(entry_id, values)
            except archive_flow.FlowError as exc:
                return None, str(exc)
            entry = self.get_entry(entry_id) or {}
            entry["重开材料核对"] = {
                "联号": (packet.get("link") or {}).get("联号", ""),
                "old_material": packet.get("old_material"),
                "original_explanation": packet.get("original_explanation", ""),
                "new_explanation": packet.get("new_explanation", ""),
                "completion_check": packet.get("completion_check", {}),
                "claim_consistency": packet.get("claim_consistency"),
                "consistent": packet.get("consistent"),
            }
            return entry, packet["message"]
        return super().run_action(entry_id, action, values)
