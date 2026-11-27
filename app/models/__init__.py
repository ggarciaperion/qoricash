"""
Modelos de la aplicación QoriCash Trading V2
"""
from app.models.user import User
from app.models.client import Client
from app.models.operation import Operation
from app.models.audit_log import AuditLog
from app.models.trader_goal import TraderGoal
from app.models.trader_daily_profit import TraderDailyProfit
from app.models.bank_balance import BankBalance
from app.models.bank_balance_history import BankBalanceHistory
from app.models.invoice import Invoice
from app.models.exchange_rate import ExchangeRate
from app.models.complaint import Complaint
from app.models.competitor_rate import (
    Competitor, CompetitorRateHistory,
    CompetitorRateCurrent, CompetitorRateChangeEvent
)
from app.models.sanctions import SanctionsEntry
from app.models.accounting_account import AccountingAccount
from app.models.accounting_period import AccountingPeriod
from app.models.journal_entry import JournalEntry
from app.models.journal_entry_line import JournalEntryLine
from app.models.expense_record import ExpenseRecord
from app.models.fixed_asset import FixedAsset
from app.models.journal_sequence import JournalSequence
from app.models.system_config import SystemConfig
from app.models.accounting_match import AccountingMatch
from app.models.accounting_batch import AccountingBatch
from app.models.compliance import (
    RiskLevel, ClientRiskProfile, ComplianceRule, ComplianceAlert,
    RestrictiveListCheck, TransactionMonitoring, ComplianceDocument, ComplianceAudit,
)
from app.models.market import (
    MarketSnapshot, MarketSignal, MarketNews, MacroIndicator, EconomicEvent, DailyAnalysis,
)
from app.models.reward_code import RewardCode
from app.models.datatec_rate import DatatecRate
from app.models.notification import Notification
from app.models.comercial_envio import ComercialEnvio
from app.models.bank_movement import BankMovement
from app.models.daily_closure import DailyClosure
from app.models.audit_report import AuditReport
from app.models.internal_transfer import InternalTransfer
from app.models.wa_campana_prospecto import WaCampanaProspecto
from app.models.wa_prospecto_base import WaProspectoBase
from app.models.wa_tarea import WaTarea
from app.models.content_proposal import ContentProposal
from app.models.creative_project import CreativeProject
__all__ = [
    'User', 'Client', 'Operation', 'AuditLog', 'TraderGoal', 'TraderDailyProfit',
    'BankBalance', 'BankBalanceHistory', 'Invoice', 'ExchangeRate', 'Complaint',
    'Competitor', 'CompetitorRateHistory', 'CompetitorRateCurrent', 'CompetitorRateChangeEvent',
    'SanctionsEntry',
    # Módulo contable
    'AccountingAccount', 'AccountingPeriod',
    'JournalEntry', 'JournalEntryLine', 'ExpenseRecord', 'FixedAsset', 'JournalSequence',
    'SystemConfig',
    # Módulo amarres
    'AccountingMatch', 'AccountingBatch',
    # Compliance
    'RiskLevel', 'ClientRiskProfile', 'ComplianceRule', 'ComplianceAlert',
    'RestrictiveListCheck', 'TransactionMonitoring', 'ComplianceDocument', 'ComplianceAudit',
    # Market
    'MarketSnapshot', 'MarketSignal', 'MarketNews', 'MacroIndicator', 'EconomicEvent', 'DailyAnalysis',
    # Referidos
    'RewardCode',
    # DATATEC
    'DatatecRate',
    # Notificaciones
    'Notification',
    # Comercial
    'ComercialEnvio',
    # Tesorería
    'BankMovement', 'DailyClosure', 'InternalTransfer',
    # Auditoría IA
    'AuditReport',
    # WA Campañas Prospectos
    'WaCampanaProspecto',
    'WaProspectoBase',
    'WaTarea',
    # Estudio Creativo
    'ContentProposal',
    'CreativeProject',
]
