from __future__ import annotations

from datetime import date, datetime, time
from decimal import Decimal

from sqlalchemy import (
    JSON, Boolean, Column, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, Table, Text, Time,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.models.base import TimestampMixin, utcnow


class InvoiceStatus:
    PENDING = "PENDING"
    VERIFIED = "VERIFIED"
    RATE_MISSING = "RATE_MISSING"
    EXCEPTION = "EXCEPTION"
    SLIP_GENERATED = "SLIP_GENERATED"
    SLIP_PRINTED = "SLIP_PRINTED"
    DISPATCHED = "DISPATCHED"
    CANCELLED = "CANCELLED"

    ALL = [PENDING, VERIFIED, RATE_MISSING, EXCEPTION, SLIP_GENERATED, SLIP_PRINTED, DISPATCHED, CANCELLED]
    OPEN = [PENDING, VERIFIED, RATE_MISSING, EXCEPTION, SLIP_GENERATED, SLIP_PRINTED]
    PRE_SLIP = [PENDING, VERIFIED, RATE_MISSING, EXCEPTION]
    LABELS = {
        PENDING: "Pending", VERIFIED: "Verified", RATE_MISSING: "Rate Missing", EXCEPTION: "Exception",
        SLIP_GENERATED: "Slip Generated", SLIP_PRINTED: "Slip Printed", DISPATCHED: "Dispatched",
        CANCELLED: "Cancelled",
    }


class DeliveryStatus:
    DELIVERED = "DELIVERED"
    SHORT = "SHORT"        # fewer cases received than dispatched
    DAMAGED = "DAMAGED"
    REFUSED = "REFUSED"    # customer refused / returned
    ALL = [DELIVERED, SHORT, DAMAGED, REFUSED]
    PROBLEM = [SHORT, DAMAGED, REFUSED]
    LABELS = {DELIVERED: "Delivered", SHORT: "Delivered - short", DAMAGED: "Delivered - damaged",
              REFUSED: "Refused / returned"}


class ExceptionCode:
    RATE_MISSING = "RATE_MISSING"
    RATE_CONFLICT = "RATE_CONFLICT"
    BOXES_MISSING = "BOXES_MISSING"
    OVERRIDE_PENDING = "OVERRIDE_PENDING"
    AREA_MISMATCH = "AREA_MISMATCH"      # v1.7: the file's area is not one of the customer's delivery locations
    AREA_AMBIGUOUS = "AREA_AMBIGUOUS"    # v1.7: the customer has several delivery locations - the operator picks
    LABELS = {
        RATE_MISSING: "No valid freight rate",
        RATE_CONFLICT: "More than one rate matches - fix rate master",
        BOXES_MISSING: "Number of boxes not received",
        OVERRIDE_PENDING: "Manual override awaiting approval",
        AREA_MISMATCH: "Delivery area differs from the customer's locations",
        AREA_AMBIGUOUS: "Customer has several delivery locations - choose one",
    }


# v1.7.2 pilot: one invoice may carry stock of more than one company. Invoice.company stays the MAIN company (scope, numbering,
# freight and the company-wise reports); these are the OTHER companies named on the same invoice.
invoice_extra_companies = Table(
    "invoice_extra_companies", Base.metadata,
    Column("invoice_id", ForeignKey("invoices.id", ondelete="CASCADE"), primary_key=True),
    Column("company_id", ForeignKey("companies.id"), primary_key=True),
)


class Invoice(Base, TimestampMixin):
    """Normalized central invoice + its dispatch + transportation expense."""

    __tablename__ = "invoices"
    __table_args__ = (
        UniqueConstraint("company_id", "cfa_id", "fiscal_year", "invoice_no", name="uq_invoice_company_cfa_fy_no"),
        Index("ix_inv_status_date", "status", "invoice_date"),
        Index("ix_inv_company_cfa_date", "company_id", "cfa_id", "invoice_date"),
        Index("ix_inv_dispatch_date", "dispatch_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    source_erp_id: Mapped[int | None] = mapped_column(ForeignKey("erp_systems.id"))
    source_invoice_id: Mapped[str | None] = mapped_column(String(80))
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"))
    cfa_id: Mapped[int] = mapped_column(ForeignKey("cfas.id"))
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"), index=True)
    customer_code: Mapped[str | None] = mapped_column(String(60))  # code as received from the ERP
    location_id: Mapped[int] = mapped_column(ForeignKey("locations.id"), index=True)
    # v1.7: which of the customer's delivery locations this invoice goes to (NULL = the customer's single / default one)
    customer_location_id: Mapped[int | None] = mapped_column(ForeignKey("customer_delivery_locations.id"))
    invoice_no: Mapped[str] = mapped_column(String(50), index=True)
    invoice_date: Mapped[date] = mapped_column(Date)
    fiscal_year: Mapped[str] = mapped_column(String(7))
    sales_value: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)  # invoice amount (incl. GST)
    taxable_value: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))  # before GST, when the source gives it

    boxes: Mapped[int | None] = mapped_column(Integer)
    boxes_source: Mapped[str] = mapped_column(String(12), default="ERP")  # ERP / MANUAL / OVERRIDE
    freight_rate_id: Mapped[int | None] = mapped_column(ForeignKey("freight_rates.id"))
    rate_per_box: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    rate_level: Mapped[str | None] = mapped_column(String(20))
    freight_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    freight_basis: Mapped[str] = mapped_column(String(15), default="AUTO")  # AUTO / MANUAL_RATE / MANUAL_AMOUNT
    freight_calculated_at: Mapped[datetime | None] = mapped_column(DateTime)

    status: Mapped[str] = mapped_column(String(20), default=InvoiceStatus.PENDING, index=True)
    exception_code: Mapped[str | None] = mapped_column(String(30))
    exception_reason: Mapped[str | None] = mapped_column(String(255))

    # Dispatch details
    transporter_id: Mapped[int | None] = mapped_column(ForeignKey("transporters.id"), index=True)
    vehicle_no: Mapped[str | None] = mapped_column(String(20))
    lr_no: Mapped[str | None] = mapped_column(String(40), index=True)
    lr_date: Mapped[date | None] = mapped_column(Date)
    lr_updated_at: Mapped[datetime | None] = mapped_column(DateTime)
    lr_updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    dispatch_date: Mapped[date | None] = mapped_column(Date)
    dispatch_time: Mapped[time | None] = mapped_column(Time)
    remarks: Mapped[str | None] = mapped_column(Text)
    dispatch_no: Mapped[str | None] = mapped_column(String(40), index=True)
    # current gatepass (plain column: dispatch_slips already references invoices, avoid a FK cycle)
    dispatch_slip_id: Mapped[int | None] = mapped_column(Integer, index=True)
    dispatch_mode: Mapped[str | None] = mapped_column(String(15))
    outside_auto_id: Mapped[int | None] = mapped_column(ForeignKey("outside_autos.id"))
    extra_charge: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))  # share of pickup / auto charges

    # Capture (how the invoice reached CTDMS) and the GST e-invoice reference
    capture_mode: Mapped[str] = mapped_column(String(10), default="IMPORT")  # IMPORT / QR_SCAN / API / MANUAL
    irn: Mapped[str | None] = mapped_column(String(70), index=True)
    item_count: Mapped[int | None] = mapped_column(Integer)
    qr_signature: Mapped[str | None] = mapped_column(String(12))  # VERIFIED / UNVERIFIED / INVALID (QR scans only)
    # v1.6 Invoice Recognition Code: an ADDITIONAL internal reference (company + customer type + customer + depot +
    # numeric part). The ERP invoice number above is never changed.
    recognition_code: Mapped[str | None] = mapped_column(String(100), index=True)
    serial_no: Mapped[str | None] = mapped_column(String(30))
    recognition_note: Mapped[str | None] = mapped_column(String(255))  # why no code could be made
    marking_id: Mapped[int | None] = mapped_column(ForeignKey("invoice_markings.id"))
    eway_bill_no: Mapped[str | None] = mapped_column(String(20), index=True)
    eway_valid_until: Mapped[date | None] = mapped_column(Date)

    # Proof of delivery (the consignment reached the customer)
    delivery_status: Mapped[str | None] = mapped_column(String(12), index=True)  # DeliveryStatus
    delivered_on: Mapped[date | None] = mapped_column(Date)
    received_by: Mapped[str | None] = mapped_column(String(120))
    pod_note: Mapped[str | None] = mapped_column(Text)
    pod_file: Mapped[str | None] = mapped_column(String(255))
    pod_source: Mapped[str | None] = mapped_column(String(10))  # STAFF / CUSTOMER
    plain_labels: Mapped[bool | None] = mapped_column(Boolean)  # v1.9: None = Settings rule, True/False = chosen
    label_hindi: Mapped[bool | None] = mapped_column(Boolean)  # v1.11.1: None = depot Case Label Style, True = Hindi
    case_group_id: Mapped[int | None] = mapped_column(Integer, index=True)  # v1.9: clubbed with other invoices of the customer
    pod_at: Mapped[datetime | None] = mapped_column(DateTime)
    pod_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))

    verified_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime)
    slip_generated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    slip_generated_at: Mapped[datetime | None] = mapped_column(DateTime)
    first_printed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    first_printed_at: Mapped[datetime | None] = mapped_column(DateTime)
    print_count: Mapped[int] = mapped_column(Integer, default=0)
    completed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime)
    cancelled_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime)
    cancel_reason: Mapped[str | None] = mapped_column(Text)

    # Reconciliation (denormalised from transporter bill lines)
    actual_freight: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    transporter_bill_id: Mapped[int | None] = mapped_column(ForeignKey("transporter_bills.id"))

    # Import / sync
    import_batch_id: Mapped[int | None] = mapped_column(ForeignKey("import_batches.id"))
    imported_at: Mapped[datetime | None] = mapped_column(DateTime, default=utcnow)
    imported_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    erp_sync_status: Mapped[str] = mapped_column(String(15), default="NOT_SYNCED")
    erp_synced_at: Mapped[datetime | None] = mapped_column(DateTime)

    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    __mapper_args__ = {"version_id_col": version}

    source_erp = relationship("ERPSystem")
    company = relationship("Company")
    cfa = relationship("CFA")
    customer = relationship("Customer")
    location = relationship("Location")
    customer_location = relationship("CustomerDeliveryLocation")
    transporter = relationship("Transporter")
    freight_rate = relationship("FreightRate")
    verified_by = relationship("User", foreign_keys=[verified_by_id])
    slip_generated_by = relationship("User", foreign_keys=[slip_generated_by_id])
    first_printed_by = relationship("User", foreign_keys=[first_printed_by_id])
    completed_by = relationship("User", foreign_keys=[completed_by_id])
    cancelled_by = relationship("User", foreign_keys=[cancelled_by_id])
    imported_by = relationship("User", foreign_keys=[imported_by_id])
    import_batch = relationship("ImportBatch", foreign_keys=[import_batch_id])
    lr_updated_by = relationship("User", foreign_keys=[lr_updated_by_id])
    pod_by = relationship("User", foreign_keys=[pod_by_id])
    outside_auto = relationship("OutsideAuto")
    marking = relationship("InvoiceMarking")
    dispatch_slip = relationship("DispatchSlip", primaryjoin="foreign(Invoice.dispatch_slip_id) == DispatchSlip.id",
                                 viewonly=True)
    items: Mapped[list["InvoiceItem"]] = relationship(back_populates="invoice", cascade="all, delete-orphan",
                                                      order_by="InvoiceItem.line_no")
    extra_companies = relationship("Company", secondary=invoice_extra_companies, order_by="Company.code",
                                   lazy="selectin")

    @property
    def company_codes(self) -> str:
        """Every company on the invoice, main one first: 'COA' or 'COA + COB'."""
        return " + ".join([self.company.code, *[c.code for c in self.extra_companies if c.id != self.company_id]])

    @property
    def total_charge(self) -> Decimal | None:
        if self.freight_amount is None and self.extra_charge is None:
            return None
        return (self.freight_amount or Decimal("0")) + (self.extra_charge or Decimal("0"))

    @property
    def delivery_label(self) -> str | None:
        return DeliveryStatus.LABELS.get(self.delivery_status) if self.delivery_status else None

    @property
    def transit_days(self) -> int | None:
        if self.delivered_on and self.dispatch_date:
            return max((self.delivered_on - self.dispatch_date).days, 0)
        return None

    @property
    def central_id(self) -> str:
        return f"CI{self.id:08d}"

    @property
    def status_label(self) -> str:
        return InvoiceStatus.LABELS.get(self.status, self.status)

    @property
    def age_days(self) -> int:
        from app.services.utils import local_today
        return max((local_today() - self.invoice_date).days, 0) if self.invoice_date else 0

    @property
    def variance(self) -> Decimal | None:
        if self.actual_freight is None or self.freight_amount is None:
            return None
        return self.actual_freight - self.freight_amount


class OverrideField:
    BOXES = "BOXES"
    RATE = "RATE"
    FREIGHT = "FREIGHT"
    LABELS = {BOXES: "Number of boxes", RATE: "Freight rate / box", FREIGHT: "Transportation amount"}


class OverrideStatus:
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    APPLIED = "APPLIED"  # applied directly by an authorised user


class InvoiceOverride(Base):
    __tablename__ = "invoice_overrides"

    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"), index=True)
    field: Mapped[str] = mapped_column(String(12))
    old_value: Mapped[str | None] = mapped_column(String(40))
    new_value: Mapped[str] = mapped_column(String(40))
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(12), default=OverrideStatus.PENDING, index=True)
    requested_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    requested_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    decided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime)
    decision_remarks: Mapped[str | None] = mapped_column(Text)
    is_initial_entry: Mapped[bool] = mapped_column(Boolean, default=False)

    invoice = relationship("Invoice")
    requested_by = relationship("User", foreign_keys=[requested_by_id])
    decided_by = relationship("User", foreign_keys=[decided_by_id])


class InvoiceItem(Base):
    """SKU line of an invoice (from item-wise ERP exports) - what was dispatched, per company and SKU."""

    __tablename__ = "invoice_items"
    __table_args__ = (Index("ix_item_sku", "sku_code"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"), index=True)
    line_no: Mapped[int] = mapped_column(Integer, default=1)
    sku_code: Mapped[str | None] = mapped_column(String(60))
    sku_name: Mapped[str | None] = mapped_column(String(200))
    hsn: Mapped[str | None] = mapped_column(String(12))
    batch_no: Mapped[str | None] = mapped_column(String(40))
    qty: Mapped[Decimal | None] = mapped_column(Numeric(12, 3))
    free_qty: Mapped[Decimal | None] = mapped_column(Numeric(12, 3))
    value: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))

    invoice: Mapped["Invoice"] = relationship(back_populates="items")


class DispatchMode:
    TRANSPORTER = "TRANSPORTER"    # booked with a transporter (we take the goods to them)
    DIRECT = "DIRECT"              # transporter picks up directly from our warehouse (direct-pickup extra applies)
    OUTSIDE_AUTO = "OUTSIDE_AUTO"  # local auto delivers straight to the customer (local)
    SELF = "SELF"                  # customer collects / own delivery - no freight
    ALL = [TRANSPORTER, DIRECT, OUTSIDE_AUTO, SELF]
    # v1.8.7: the two "Local auto" choices were confused (an outstation trip made as a local delivery got no LR)
    LABELS = {TRANSPORTER: "Transporter / garage (LR)", DIRECT: "Transporter - direct pickup",
              OUTSIDE_AUTO: "Local auto to the customer (no LR)", SELF: "Self pickup"}


class PickupMode:
    REGULAR = "REGULAR"            # our regular arrangement to the transporter's booking office
    OUTSIDE_AUTO = "OUTSIDE_AUTO"  # a local auto carries the goods to the transporter (auto charge added)
    LABELS = {REGULAR: "Regular", OUTSIDE_AUTO: "Local auto to the garage"}


class DispatchSlip(Base):
    """Dispatch slip / gatepass: one pickup (transporter, outside auto or self) carrying one or more invoices.

    The snapshot is what gets printed (incl. reprints) and never changes. LR numbers are not part of it: they arrive
    later from the transporter and are kept (audited) on the invoices.
    """

    __tablename__ = "dispatch_slips"

    id: Mapped[int] = mapped_column(primary_key=True)
    dispatch_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    invoice_id: Mapped[int | None] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"), index=True)
    cfa_id: Mapped[int | None] = mapped_column(ForeignKey("cfas.id"), index=True)
    dispatch_mode: Mapped[str] = mapped_column(String(15), default=DispatchMode.TRANSPORTER)
    pickup_mode: Mapped[str] = mapped_column(String(15), default=PickupMode.REGULAR)
    transporter_id: Mapped[int | None] = mapped_column(ForeignKey("transporters.id"), index=True)
    outside_auto_id: Mapped[int | None] = mapped_column(ForeignKey("outside_autos.id"))
    auto_method: Mapped[str | None] = mapped_column(String(10))       # v1.6 local auto: PER_TRIP / PER_CASE
    trip_charge: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))  # v1.6: the one amount for a per-trip auto
    vehicle_no: Mapped[str | None] = mapped_column(String(20))
    dispatch_date: Mapped[date | None] = mapped_column(Date, index=True)
    invoice_count: Mapped[int] = mapped_column(Integer, default=0)
    total_cases: Mapped[int] = mapped_column(Integer, default=0)
    freight_total: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=0)
    pickup_charge: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=0)
    auto_charge: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=0)
    total_charge: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=0)
    amount_paid: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=0)
    payment_status: Mapped[str] = mapped_column(String(10), default="TBB")  # TBB / PAID / PARTIAL / NIL
    remarks: Mapped[str | None] = mapped_column(Text)
    gate_out_at: Mapped[datetime | None] = mapped_column(DateTime)
    gate_out_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    generated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    generated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    print_count: Mapped[int] = mapped_column(Integer, default=0)
    is_void: Mapped[bool] = mapped_column(Boolean, default=False)
    voided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    voided_at: Mapped[datetime | None] = mapped_column(DateTime)
    void_reason: Mapped[str | None] = mapped_column(Text)
    # v1.7: invoices of different companies grouped on purpose (explicit choice, audited), and a transporter chosen
    # although it does not serve this depot (permission + reason, audited)
    cross_company: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    # v1.7 case control: LEGACY = count-and-confirm at the gate (every gatepass made before), REQUIRED = every case
    # carries its own barcode and is scanned before gate-out
    case_control: Mapped[str] = mapped_column(String(10), default="LEGACY", server_default="LEGACY")
    verified_cases: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    gate_exception_reason: Mapped[str | None] = mapped_column(Text)
    gate_exception_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    gate_exception_at: Mapped[datetime | None] = mapped_column(DateTime)
    eligibility_override_reason: Mapped[str | None] = mapped_column(Text)
    # v1.8: urgent single trip (labels after the gatepass, Depot Manager only); photo of the signed gatepass at the gate
    urgent_reason: Mapped[str | None] = mapped_column(Text)
    signature_photo: Mapped[str | None] = mapped_column(String(200))
    signature_photo_at: Mapped[datetime | None] = mapped_column(DateTime)
    signature_photo_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))

    invoice = relationship("Invoice", foreign_keys=[invoice_id])
    cfa = relationship("CFA")
    transporter = relationship("Transporter")
    outside_auto = relationship("OutsideAuto")
    generated_by = relationship("User", foreign_keys=[generated_by_id])
    voided_by = relationship("User", foreign_keys=[voided_by_id])
    gate_out_by = relationship("User", foreign_keys=[gate_out_by_id])
    lines: Mapped[list["DispatchSlipLine"]] = relationship(back_populates="slip", cascade="all, delete-orphan",
                                                           order_by="DispatchSlipLine.id")
    cases: Mapped[list["DispatchCase"]] = relationship(back_populates="slip", order_by="DispatchCase.id")

    @property
    def mode_label(self) -> str:
        label = DispatchMode.LABELS.get(self.dispatch_mode, self.dispatch_mode)
        if self.pickup_mode == PickupMode.OUTSIDE_AUTO and self.dispatch_mode == DispatchMode.TRANSPORTER:
            label += " (via local auto)"
        if self.auto_method and self.outside_auto_id:
            label += " - per trip" if self.auto_method == "PER_TRIP" else " - per box"
        return label

    @property
    def balance(self) -> Decimal:
        return (self.total_charge or Decimal("0")) - (self.amount_paid or Decimal("0"))

    @property
    def state(self) -> str:
        if self.is_void:
            return "VOID"
        if self.gate_out_at:
            return "DISPATCHED"
        return "SLIP_PRINTED" if self.print_count else "SLIP_GENERATED"


class DispatchSlipLine(Base):
    """One invoice on a gatepass, with the case count, rate and charge frozen when the gatepass was generated."""

    __tablename__ = "dispatch_slip_lines"

    id: Mapped[int] = mapped_column(primary_key=True)
    slip_id: Mapped[int] = mapped_column(ForeignKey("dispatch_slips.id", ondelete="CASCADE"), index=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"), index=True)
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("customers.id"))
    location_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id"))
    cases: Mapped[int] = mapped_column(Integer, default=0)
    rate_per_case: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    freight: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=0)
    extra_charge: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=0)
    # v1.7: how the freight was found (rate row, rule, quantity, amount) and the consignment (customer + area) number
    rate_id: Mapped[int | None] = mapped_column(ForeignKey("transporter_rates.id"))
    calc_note: Mapped[dict | None] = mapped_column(JSON)
    consignment_no: Mapped[int | None] = mapped_column(Integer)

    slip: Mapped[DispatchSlip] = relationship(back_populates="lines")
    invoice = relationship("Invoice")
    customer = relationship("Customer")
    location = relationship("Location")


class SlipPrintLog(Base):
    __tablename__ = "slip_print_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    slip_id: Mapped[int] = mapped_column(ForeignKey("dispatch_slips.id", ondelete="CASCADE"), index=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"), index=True)
    dispatch_no: Mapped[str] = mapped_column(String(40))
    print_no: Mapped[int] = mapped_column(Integer)  # 1 = first print
    is_reprint: Mapped[bool] = mapped_column(Boolean, default=False)
    output: Mapped[str] = mapped_column(String(12))  # PRINT_A4 / PRINT_A5 / PDF_A4 / PDF_A5
    reason: Mapped[str | None] = mapped_column(Text)
    printed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    printed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    ip: Mapped[str | None] = mapped_column(String(64))

    slip = relationship("DispatchSlip")
    invoice = relationship("Invoice")
    printed_by = relationship("User")


class CaseStatus:
    LABEL_PENDING = "LABEL_PENDING"
    LABELLED = "LABELLED"
    SCANNED = "SCANNED"
    DISPATCHED = "DISPATCHED"
    MISSING = "MISSING"
    VOID = "VOID"
    LABELS = {LABEL_PENDING: "Label not printed", LABELLED: "Labelled", SCANNED: "Scanned at gate",
              DISPATCHED: "Dispatched", MISSING: "Missing", VOID: "Void"}


class DispatchCase(Base):
    """One physical carton of a gatepass (v1.7). `case_code` is digits only (9-digit number + check digit) so any
    keyboard-wedge scanner types it correctly; the invoice, company and customer are stored here and printed as text."""

    __tablename__ = "dispatch_cases"
    __table_args__ = (UniqueConstraint("case_code", name="uq_dispatch_case_code"),
                      UniqueConstraint("slip_id", "invoice_id", "seq_in_invoice", name="uq_dispatch_case_seq"),
                      Index("ix_dispatch_cases_slip_status", "slip_id", "status"))

    id: Mapped[int] = mapped_column(primary_key=True)
    case_code: Mapped[str] = mapped_column(String(12))
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id"), index=True)
    slip_id: Mapped[int | None] = mapped_column(ForeignKey("dispatch_slips.id"))  # v1.8: empty until a gatepass is made
    line_id: Mapped[int | None] = mapped_column(ForeignKey("dispatch_slip_lines.id"))
    label_first: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")  # v1.8: labelled before planning
    group_id: Mapped[int | None] = mapped_column(Integer, index=True)  # v1.9: the carton holds several invoices (CaseGroup)
    allocation_id: Mapped[int | None] = mapped_column(Integer)  # set when a receiving transporter is allocated (Phase 6)
    seq_in_invoice: Mapped[int] = mapped_column(Integer)
    seq_in_consignment: Mapped[int] = mapped_column(Integer)
    consignment_total: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(14), default=CaseStatus.LABEL_PENDING)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    voided_at: Mapped[datetime | None] = mapped_column(DateTime)
    # v1.9 step 2: scanned into a vehicle while loading; left_loading_id = the loading it was taken off (waiting to load)
    loading_id: Mapped[int | None] = mapped_column(ForeignKey("loadings.id"), index=True)
    loaded_at: Mapped[datetime | None] = mapped_column(DateTime)
    left_loading_id: Mapped[int | None] = mapped_column(Integer)

    invoice = relationship("Invoice")
    slip = relationship("DispatchSlip", back_populates="cases")


class CaseGroup(Base):
    """v1.9: several invoices of ONE customer packed in the same cartons. The cartons are DispatchCase rows whose
    invoice_id is the lead (first) invoice; the other invoices ride along with 0 cartons so freight is charged once."""

    __tablename__ = "case_groups"

    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"), index=True)
    lead_invoice_id: Mapped[int] = mapped_column(Integer)
    cartons: Mapped[int] = mapped_column(Integer)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    voided_at: Mapped[datetime | None] = mapped_column(DateTime)  # un-clubbed


class CaseScan(Base):
    __tablename__ = "case_scans"
    __table_args__ = (Index("ix_case_scans_slip_at", "slip_id", "scanned_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    slip_id: Mapped[int | None] = mapped_column(ForeignKey("dispatch_slips.id"))
    case_id: Mapped[int | None] = mapped_column(ForeignKey("dispatch_cases.id"))
    scanned_code: Mapped[str] = mapped_column(String(60))
    result: Mapped[str] = mapped_column(String(20))
    scanned_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    scanned_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    station: Mapped[str | None] = mapped_column(String(40))


class LabelPrintLog(Base):
    __tablename__ = "label_print_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    slip_id: Mapped[int | None] = mapped_column(ForeignKey("dispatch_slips.id"), index=True)
    invoice_id: Mapped[int | None] = mapped_column(ForeignKey("invoices.id"))  # v1.8: labels printed before a gatepass
    batch_no: Mapped[int] = mapped_column(Integer)
    case_id: Mapped[int] = mapped_column(ForeignKey("dispatch_cases.id"))
    is_reprint: Mapped[bool] = mapped_column(Boolean, default=False)
    reason: Mapped[str | None] = mapped_column(Text)
    output: Mapped[str | None] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(8), default="PRINTED")  # PRINTED / FAILED
    printed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    printed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    case = relationship("DispatchCase")
    printed_by = relationship("User")


class DispatchExceptionKind:
    BOX_COUNT = "BOX_COUNT"          # cartons labelled differ from the invoice
    URGENT_TRIP = "URGENT_TRIP"      # gatepass before labels (Depot Manager)
    ELIGIBILITY = "ELIGIBILITY"      # transporter that does not serve the depot
    GATE = "GATE"                    # gone out with cartons not scanned
    LOAD_SHORT = "LOAD_SHORT"        # v1.9: invoice let go with fewer cartons than labelled
    LABELS = {LOAD_SHORT: "Short load (cartons left behind)",
              BOX_COUNT: "Carton count differs from invoice", URGENT_TRIP: "Urgent single trip",
              ELIGIBILITY: "Transporter not normally allowed", GATE: "Gate exception"}


class DispatchException(Base):
    """v1.8 exceptions log: decided on the spot by the Depot Manager, listed on the gatepass, signed by hand there and
    photographed by the guard before dispatch."""

    __tablename__ = "dispatch_exceptions"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(20))
    invoice_id: Mapped[int | None] = mapped_column(ForeignKey("invoices.id"), index=True)
    slip_id: Mapped[int | None] = mapped_column(ForeignKey("dispatch_slips.id"), index=True)
    reason: Mapped[str] = mapped_column(Text)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    invoice = relationship("Invoice")
    slip = relationship("DispatchSlip")
    user = relationship("User")

    @property
    def label(self) -> str:
        return DispatchExceptionKind.LABELS.get(self.kind, self.kind)


class Loading(Base):
    """v1.9 step 2: one vehicle being loaded. Cartons are scanned into it; its invoices then become one gatepass."""

    __tablename__ = "loadings"

    OPEN, MADE, CANCELLED = "OPEN", "MADE", "CANCELLED"

    id: Mapped[int] = mapped_column(primary_key=True)
    cfa_id: Mapped[int] = mapped_column(ForeignKey("cfas.id"), index=True)
    vehicle_no: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(12), default="OPEN", index=True)
    slip_id: Mapped[int | None] = mapped_column(ForeignKey("dispatch_slips.id"))
    short_ids: Mapped[list | None] = mapped_column(JSON, default=list)  # invoices the Depot Manager lets go short
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    cfa = relationship("CFA")
    created_by = relationship("User", foreign_keys=[created_by_id])
    slip = relationship("DispatchSlip")

    @property
    def number(self) -> str:
        return f"L-{self.id:04d}"


class LoadPlan(Base):
    """v1.8.4 vehicle plan: the Depot Manager picks the invoices and the vehicle; a Dispatch Operator then makes and
    prints the gatepass from it (the gatepass is authorised by the planner). OPEN plans hold their invoices."""

    __tablename__ = "load_plans"

    OPEN, MADE, CANCELLED = "OPEN", "MADE", "CANCELLED"

    id: Mapped[int] = mapped_column(primary_key=True)
    cfa_id: Mapped[int] = mapped_column(ForeignKey("cfas.id"), index=True)
    status: Mapped[str] = mapped_column(String(12), default="OPEN", index=True)
    invoice_ids: Mapped[list] = mapped_column(JSON, default=list)
    fields: Mapped[dict] = mapped_column(JSON, default=dict)  # the planner's gatepass form (vehicle, charges, remarks)
    planned_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    planned_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    slip_id: Mapped[int | None] = mapped_column(ForeignKey("dispatch_slips.id"))
    done_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    done_at: Mapped[datetime | None] = mapped_column(DateTime)
    cancel_reason: Mapped[str | None] = mapped_column(Text)

    cfa = relationship("CFA")
    planned_by = relationship("User", foreign_keys=[planned_by_id])
    done_by = relationship("User", foreign_keys=[done_by_id])
    slip = relationship("DispatchSlip")
