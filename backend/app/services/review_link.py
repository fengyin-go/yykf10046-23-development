"""复核撤回归档联服务：每张联单记录一次“更正解释—旧依据归档—领用核对”。

联单由更正流程自动生成，也支持质检员执行「核对联单」标记核对完成；
列表/详情直接返回联单内的已领取依据与资格核对明细。
"""
from __future__ import annotations

from typing import Any

from app.services import archive_flow
from app.services.base import BaseModuleService


class ReviewLinkService(BaseModuleService):
    MODULE = "review_link"
    ENTITY = "复核撤回归档联"
    LIST_FIELDS = [
        "联号", "归档联编号", "link_no", "登记编号", "联单状态", "核对状态",
        "核对人", "核对时间", "预测ID", "预测编号", "案例编号",
        "旧依据编号", "旧版本", "旧解释摘要", "新依据编号", "新版本", "新解释摘要",
        "更正人", "更正时间", "归档时间", "处置结论", "负责人", "附注",
    ]
    REQUIRED_FIELDS = ["预测编号", "联号"]
    STATUS_ORDER = ["待核对", "已核对", "已归档"]
    ACTION_RULES = {
        "核对联单": "已核对",
        "核对归档联": "已核对",
        "核对": "已核对",
        "确认联单": "已核对",
        "归档联": "已归档",
        "撤回记录": "已归档",
    }
    NEGATIVE_ACTIONS = ["撤回记录"]

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        return super().get_entry(entry_id)

    def run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        action = (action or "").strip()
        values = dict(values or {})
        try:
            if action in archive_flow.CHECK_LINK_ACTIONS:
                result = archive_flow.check_link(entry_id, values)
                return result["link"], result["message"]
            return super().run_action(entry_id, action, values)
        except archive_flow.FlowError as exc:
            return None, str(exc)
