"""查看记录服务：复核人打开/核验所领依据时落库的查阅留痕。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService


class ViewRecordService(BaseModuleService):
    MODULE = "view_record"
    ENTITY = "查看记录"
    LIST_FIELDS = [
        "查看记录号", "登记编号", "复核ID", "复核单号", "复核编号", "领用编号",
        "预测编号", "依据ID", "依据编号", "依据版本",
        "查看人", "查看时间", "记录时间", "查看方式", "来源", "状态", "负责人", "附注",
    ]
    REQUIRED_FIELDS = ["复核ID", "查看人"]
    STATUS_ORDER = ["已记录", "已核对"]
    ACTION_RULES = {"核对查看记录": "已核对", "确认记录": "已核对"}
    NEGATIVE_ACTIONS = []
