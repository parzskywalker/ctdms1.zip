"""All ORM models. Importing this package registers every table on Base.metadata."""
from app.models.base import TimestampMixin, utcnow  # noqa: F401
from app.models.security import (  # noqa: F401
    Role, User, UserPermission, UserScope, UserSession, user_cfas, user_companies,
)
from app.models.masters import (  # noqa: F401
    CFA, ChargeBasis, Company, Customer, CustomerType, CustomerTypeMaster, ERPCodeMapping, ERPFieldMapping, ERPSystem,
    CustomerDeliveryLocation, InvoiceMarking, LocalAutoRate, Location, OutsideAuto, PaymentMode, Transporter,
    company_cfas, customer_cfas, customer_companies, transporter_depots,
)
from app.models.freight import FreightRate, RateLevel, RateStatus, TransporterRate  # noqa: F401
from app.models.imports import BatchStatus, ImportBatch, ImportRow, ImportTemplate, RowStatus  # noqa: F401
from app.models.invoice import (  # noqa: F401
    CaseGroup, CaseScan, CaseStatus, DeliveryStatus, DispatchCase, DispatchException, DispatchExceptionKind, DispatchMode, DispatchSlip, DispatchSlipLine, ExceptionCode, Invoice, InvoiceItem, InvoiceOverride,
    InvoiceStatus, LabelPrintLog, Loading, LoadPlan, OverrideField, OverrideStatus, PickupMode, SlipPrintLog,
)
from app.models.recon import BillStatus, LineMatch, TransporterBill, TransporterBillLine  # noqa: F401
from app.models.notify import Notification, NotifyEvent, NotifyStatus  # noqa: F401
from app.models.system import (  # noqa: F401
    AuditLog, IntegrationRun, MasterUpload, ReportSubscription, Sequence, Setting, TrainingProgress,
)
from app.models.osai import OsaiAction, OsaiCase, OsaiConversation, OsaiFact, OsaiProposal  # noqa: F401,E402
from app.models.pawati import (  # noqa: F401,E402
    DispatchAllocation, GaragePawati, GaragePawatiLine, LRBook, LRNumber, PawatiPrintLog, PawatiStatus,
)
