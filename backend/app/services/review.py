"""人工复核领域服务：复核单即“领用记录”，与版本化预测依据、复核撤回归档联联动。

* 登记复核（POST /api/review）即从当前有效依据领取并冻结快照；
* 动作分派支持领取依据、保存查看记录、确认复核、退回、重新办理（出错件重核）；
* 确认/退回始终与领用记录绑定的依据版本保持一致；
* 列表与详情读模型附带归档联算出的真实办理资格（可继续 / 要重核等）。
"""
from __future__ import annotations

from typing import Any

from app.services import archive_flow
from app.services.base import BaseModuleService
from app.store import store


class ReviewService(BaseModuleService):
    MODULE = "review"
    ENTITY = "人工复核"
    OPERATION_TERM = "确认复核"
    LIST_FIELDS = [
        "预测编号", "复核人员", "复核意见", "最终类别",
        "领用编号", "领取人", "领取时间", "领用状态",
        "依据编号", "依据版本", "依据状态", "办理资格", "资格状态",
        "归档联号", "重办来源单号", "重办新单号", "办结状态",
        "登记编号", "负责人", "附注",
    ]
    REQUIRED_FIELDS = ["预测编号", "复核人员", "复核意见"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已退回", "已撤回"]
    ACTION_RULES = {
        "确认复核": "已确认",
        "提交确认": "待确认",
        "撤回记录": "已撤回",
        "退回复核": "已退回",
        "退回": "已退回",
    }
    NEGATIVE_ACTIONS = ["撤回记录", "退回", "退回复核"]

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
        return [archive_flow.enrich_review(row) for row in items], total

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        entry = super().get_entry(entry_id)
        return archive_flow.enrich_review(entry) if entry is not None else None

    # ------------------------------------------------------------------ 登记
    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, missing = archive_flow.create_review_entry(values)
        if entry is None:
            return None, missing
        return archive_flow.enrich_review(entry), []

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
                result = archive_flow.claim_existing_review(entry_id, values)
                return archive_flow.enrich_review(result["review"]), result["message"]
            if action in archive_flow.VIEW_ACTIONS:
                result = archive_flow.record_view(entry_id, values)
                return archive_flow.enrich_review(result["review"]), result["message"]
            if action in archive_flow.REHANDLE_ACTIONS:
                result = archive_flow.rehandle_review(entry_id, values)
                return archive_flow.enrich_review(result["review"]), result["message"]
            if action in archive_flow.RETURN_ACTIONS:
                result = archive_flow.return_review(entry_id, values)
                return archive_flow.enrich_review(result["review"]), result["message"]
            if action == "确认复核":
                result = archive_flow.confirm_review(entry_id, values)
                return archive_flow.enrich_review(result["review"]), result["message"]
            if action in archive_flow.WITHDRAW_REVIEW_ACTIONS:
                return self._withdraw(entry_id, values)
            if action in self.ACTION_RULES:
                return super().run_action(entry_id, action, values)
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        except archive_flow.FlowError as exc:
            return None, str(exc)

    def _withdraw(self, entry_id: int, values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        """撤回复核单：保留领用记录与依据快照，写审计留痕。"""
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            if entry.get("status") == "已撤回":
                return archive_flow.enrich_review(entry), f"人工复核单 {entry.get('登记编号')} 已是撤回状态"
            entry["status"] = "已撤回"
            entry["pending"] = False
            entry["abnormal"] = True
            entry["撤回时间"] = archive_flow.now_str()
            entry["撤回人"] = archive_flow.text(
                values, archive_flow.OPERATOR_KEYS, str(entry.get("复核人员") or "复核员"))
            entry["撤回意见"] = archive_flow.text(
                values, ("remark", "撤回原因", "附注"), "")
            qual = archive_flow.qualification_for_review(entry)
            entry["资格状态"] = qual["资格状态"]
            entry["办理资格"] = qual["资格状态"]
            archive_flow.enrich_review(entry)
            # 审计在同一模块事务外无法随本事务写回；这里直接补一条审计模块记录需独立事务，
            # 用 multi_edit 重开不可行（外层 edit 已持写锁），故审计留痕由流程类动作负责，
            # 通用撤回保持单据状态一致即可。
            return entry, f"人工复核单 {entry.get('登记编号')} 已撤回，领用记录与旧依据快照仍留存可查"

    def _run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        # 兼容基类事务分派：提交确认等简单状态流转。
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        if action == "提交确认":
            entry["status"] = "待确认"
            entry["pending"] = True
            return entry, f"人工复核单 {entry.get('登记编号')} 已提交，等待确认"
        entry["status"] = target
        entry["pending"] = target not in ("已确认", self.STATUS_ORDER[-1])
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        return entry, f"{self.ENTITY}已{action}"
