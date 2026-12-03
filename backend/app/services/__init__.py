"""领域服务注册表：通用资源路由按模块 key 分派到独立业务服务。"""
from __future__ import annotations

from app.services.base import BaseModuleService
from app.services.case import CaseService
from app.services.category import CategoryService
from app.services.annotation import AnnotationService
from app.services.model import ModelService
from app.services.prediction import PredictionService
from app.services.confidence import ConfidenceService
from app.services.review import ReviewService
from app.services.feedback import FeedbackService
from app.services.metric import MetricService
from app.services.entity import EntityService
from app.services.keyword import KeywordService
from app.services.batch import BatchService
from app.services.source import SourceService
from app.services.export import ExportService
from app.services.audit import AuditService
from app.services.threshold import ThresholdService
from app.services.retrain import RetrainService
from app.services.comparison import ComparisonService
from app.services.tag import TagService
from app.services.overdue import OverdueService
from app.services.basis import BasisService
from app.services.review_link import ReviewLinkService
from app.services.view_record import ViewRecordService

# 规范模块 key 对应一个服务实例；别名 key 指向同一领域服务，
# 方便复核撤回归档联流程被不同命名的调用方（含场景脚本）命中。
basis_service = BasisService()
review_link_service = ReviewLinkService()
view_record_service = ViewRecordService()

SERVICES: dict[str, BaseModuleService] = {
    "case": CaseService(),
    "category": CategoryService(),
    "annotation": AnnotationService(),
    "model": ModelService(),
    "prediction": PredictionService(),
    "confidence": ConfidenceService(),
    "review": ReviewService(),
    "feedback": FeedbackService(),
    "metric": MetricService(),
    "entity": EntityService(),
    "keyword": KeywordService(),
    "batch": BatchService(),
    "source": SourceService(),
    "export": ExportService(),
    "audit": AuditService(),
    "threshold": ThresholdService(),
    "retrain": RetrainService(),
    "comparison": ComparisonService(),
    "tag": TagService(),
    "overdue": OverdueService(),
    # 新增：预测依据版本 / 复核撤回归档联 / 查看记录
    "basis": basis_service,
    "prediction-basis": basis_service,
    "prediction_basis": basis_service,
    "prediction_basis_version": basis_service,
    "依据": basis_service,
    "预测依据": basis_service,
    "review_link": review_link_service,
    "review-link": review_link_service,
    "reviewlink": review_link_service,
    "review_archive": review_link_service,
    "review-archive": review_link_service,
    "archive_link": review_link_service,
    "archive-link": review_link_service,
    "withdraw_link": review_link_service,
    "复核撤回归档联": review_link_service,
    "撤回归档联": review_link_service,
    "view_record": view_record_service,
    "view-record": view_record_service,
    "viewlog": view_record_service,
    "view_log": view_record_service,
    "查看记录": view_record_service,
}


def service_for(module: str) -> BaseModuleService | None:
    return SERVICES.get(module)
